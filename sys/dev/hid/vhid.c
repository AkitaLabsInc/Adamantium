/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Virtual HID bus transport for authenticated userspace connections.
 */
#include <sys/param.h>
#include <sys/bus.h>
#include <sys/conf.h>
#include <sys/condvar.h>
#include <sys/kernel.h>
#include <sys/lock.h>
#include <sys/malloc.h>
#include <sys/module.h>
#include <sys/mutex.h>
#include <sys/priv.h>
#include <sys/refcount.h>
#include <sys/sx.h>
#include <sys/systm.h>
#include <sys/uio.h>

#include <dev/evdev/input.h>
#include <dev/hid/hid.h>
#include <dev/hid/vhid.h>

#include "bus_if.h"
#include "device_if.h"
#include "hid_if.h"

static MALLOC_DEFINE(M_VHID, "vhid", "Virtual HID transport");

struct vhid_softc {
	struct sx io_lock;
	struct mtx intr_lock;
	struct cv intr_cv;
	u_int refs;
	device_t dev;
	struct hid_device_info info;
	uint8_t descriptor[VHID_MAX_DESCRIPTOR];
	uint16_t input_size[256];
	hid_intr_t *intr;
	void *intr_ctx;
	u_int in_flight;
	bool active, numbered;
};

static struct cdev *vhid_cdev;
static u_int vhid_opens;

/* Validate the untrusted Report Map before the HID parser or a HID
 * collection driver sees it. Bound expanded fields and track report IDs
 * and global push/pop state in the same units as HID reports. */
static int
vhid_validate(struct vhid_softc *sc, const struct vhid_create *create)
{
	struct globals {
		uint32_t size, count, id;
	} global = {0}, stack[4];
	uint16_t bits[3][256] = {{0}};
	const uint8_t *desc = create->descriptor;
	size_t len = create->descriptor_length, pos = 0;
	unsigned int depth = 0, pushes = 0, ids = 0, collections = 0;
	bool numbered = false, input = false;
	uint32_t value, total;
	uint8_t tag, type, size, prefix;

	if (len == 0 || len > VHID_MAX_DESCRIPTOR ||
	    memchr(create->name, '\0', sizeof(create->name)) == NULL ||
	    memchr(create->serial, '\0', sizeof(create->serial)) == NULL)
		return (EINVAL);
	while (pos < len) {
		prefix = desc[pos++];
		if (prefix == 0xfe)
			return (EINVAL);
		size = prefix & 3;
		if (size == 3)
			size = 4;
		if (size > len - pos)
			return (EINVAL);
		type = (prefix >> 2) & 3;
		tag = prefix >> 4;
		value = 0;
		for (unsigned int i = 0; i < size; i++)
			value |= (uint32_t)desc[pos++] << (i * 8);
		if (type == 1) {
			switch (tag) {
			case 7: /* Report Size */
				global.size = value;
				break;
			case 8: /* Report ID */
				if (size != 1 || value == 0)
					return (EINVAL);
				global.id = value;
				numbered = true;
				break;
			case 9: /* Report Count */
				global.count = value;
				break;
			case 10: /* Push */
				if (size != 0 || pushes == nitems(stack) - 1)
					return (EINVAL);
				stack[pushes++] = global;
				break;
			case 11: /* Pop */
				if (size != 0 || pushes == 0)
					return (EINVAL);
				global = stack[--pushes];
				break;
			}
			continue;
		}
		if (type == 2) /* Local item. */
			continue;
		if (type != 0)
			return (EINVAL);
		if (tag == 10) { /* Collection */
			if (size != 1 || depth >= 16 || (depth == 0 && ++collections > 32))
				return (EINVAL);
			depth++;
			continue;
		}
		if (tag == 12) { /* End Collection */
			if (size != 0 || depth == 0)
				return (EINVAL);
			depth--;
			continue;
		}
		if (tag != 8 && tag != 9 && tag != 11)
			return (EINVAL);
		if (depth == 0 || size == 0 || global.size == 0 || global.count == 0 ||
		    global.size > 32 || global.count > (VHID_MAX_REPORT - 1) * 8)
			return (EINVAL);
		type = tag == 8 ? 0 : tag == 9 ? 1 : 2;
		total = bits[type][global.id] + global.size * global.count;
		if (total > (VHID_MAX_REPORT - 1) * 8)
			return (EMSGSIZE);
		bits[type][global.id] = total;
	}
	if (depth != 0 || pushes != 0 || collections == 0)
		return (EINVAL);
	memset(sc->input_size, 0, sizeof(sc->input_size));
	for (unsigned int id = 0; id < 256; id++) {
		if (bits[0][id] == 0 && bits[1][id] == 0 && bits[2][id] == 0)
			continue;
		/* The kernel HID parser reserves one of its 16 IDs for ID zero. */
		if (++ids > 15 || (numbered && id == 0))
			return (EINVAL);
		for (unsigned int kind = 0; kind < 3; kind++) {
			if (bits[kind][id] == 0)
				continue;
			total = howmany(bits[kind][id], 8) + (id != 0);
			if (hid_report_size(desc, len, (enum hid_kind)kind, id) != total)
				return (EINVAL);
			if (kind == 0) {
				sc->input_size[id] = total;
				input = true;
			}
		}
	}
	if (!input)
		return (EINVAL);
	sc->numbered = numbered;
	return (0);
}

static void
vhid_release(struct vhid_softc *sc)
{
	if (!refcount_release(&sc->refs))
		return;
	cv_destroy(&sc->intr_cv);
	mtx_destroy(&sc->intr_lock);
	sx_destroy(&sc->io_lock);
	free(sc, M_VHID);
}

static int
vhid_probe(device_t dev)
{
	if (device_get_softc(dev) == NULL)
		return (ENXIO);
	device_set_desc(dev, "Userspace virtual HID transport");
	return (BUS_PROBE_SPECIFIC);
}

static int
vhid_attach(device_t dev)
{
	struct vhid_softc *sc = device_get_softc(dev);
	device_t child;
	int error;

	child = device_add_child(dev, "hidbus", DEVICE_UNIT_ANY);
	if (child == NULL)
		return (ENOMEM);
	device_set_ivars(child, &sc->info);
	error = device_probe_and_attach(child);
	if (error != 0) {
		device_delete_child(dev, child);
		return (error);
	}
	refcount_acquire(&sc->refs);
	return (0);
}

static int
vhid_detach(device_t dev)
{
	struct vhid_softc *sc = device_get_softc(dev);
	int error;

	error = bus_generic_detach(dev);
	if (error != 0)
		return (error);
	sc->dev = NULL;
	device_set_softc(dev, NULL);
	vhid_release(sc);
	return (0);
}

static void
vhid_intr_setup(device_t dev, device_t child __unused, hid_intr_t intr,
    void *context, struct hid_rdesc_info *rdesc)
{
	struct vhid_softc *sc = device_get_softc(dev);

	/* A userspace link cannot provide interrupt polling during a panic. */
	if (intr == NULL)
		return;
	mtx_lock(&sc->intr_lock);
	sc->intr = intr;
	sc->intr_ctx = context;
	mtx_unlock(&sc->intr_lock);
	rdesc->rdsize = rdesc->isize;
	rdesc->wrsize = rdesc->grsize = rdesc->srsize = 0;
}

static void
vhid_intr_unsetup(device_t dev, device_t child __unused)
{
	struct vhid_softc *sc = device_get_softc(dev);

	mtx_lock(&sc->intr_lock);
	sc->active = false;
	sc->intr = NULL;
	while (sc->in_flight != 0)
		cv_wait(&sc->intr_cv, &sc->intr_lock);
	sc->intr_ctx = NULL;
	mtx_unlock(&sc->intr_lock);
}

static int
vhid_intr_start(device_t dev, device_t child __unused)
{
	struct vhid_softc *sc = device_get_softc(dev);

	mtx_lock(&sc->intr_lock);
	sc->active = true;
	mtx_unlock(&sc->intr_lock);
	return (0);
}

static int
vhid_intr_stop(device_t dev, device_t child __unused)
{
	struct vhid_softc *sc = device_get_softc(dev);

	mtx_lock(&sc->intr_lock);
	sc->active = false;
	mtx_unlock(&sc->intr_lock);
	return (0);
}

static int
vhid_get_rdesc(device_t dev, device_t child __unused, void *data, hid_size_t len)
{
	struct vhid_softc *sc = device_get_softc(dev);

	if (len != sc->info.rdescsize)
		return (EINVAL);
	memcpy(data, sc->descriptor, len);
	return (0);
}

static int
vhid_set_protocol(device_t dev __unused, device_t child __unused, uint16_t protocol)
{
	return (protocol == 1 ? 0 : EOPNOTSUPP);
}

static void
vhid_dtor(void *arg)
{
	struct vhid_softc *sc = arg;
	device_t dev;

	sx_xlock(&sc->io_lock);
	bus_topo_lock();
	dev = sc->dev;
	if (dev != NULL) {
		device_unbusy(dev);
		if (device_delete_child(device_get_parent(dev), dev) != 0)
			device_printf(dev, "virtual HID detach deferred\n");
	}
	bus_topo_unlock();
	sx_xunlock(&sc->io_lock);
	atomic_subtract_int(&vhid_opens, 1);
	vhid_release(sc);
}

static int
vhid_open(struct cdev *dev __unused, int flags __unused, int fmt __unused,
    struct thread *td)
{
	struct vhid_softc *sc;
	int error;

	error = priv_check(td, PRIV_DRIVER);
	if (error != 0)
		return (error);
	sc = malloc(sizeof(*sc), M_VHID, M_WAITOK | M_ZERO);
	sx_init(&sc->io_lock, "vhid io");
	mtx_init(&sc->intr_lock, "vhid intr", NULL, MTX_DEF);
	cv_init(&sc->intr_cv, "vhid drain");
	refcount_init(&sc->refs, 1);
	atomic_add_int(&vhid_opens, 1);
	error = devfs_set_cdevpriv(sc, vhid_dtor);
	if (error != 0)
		vhid_dtor(sc);
	return (error);
}

static int
vhid_create(struct vhid_softc *sc, const struct vhid_create *create)
{
	devclass_t dc;
	device_t nexus, dev;
	int error;

	if (sc->dev != NULL)
		return (EBUSY);
	error = vhid_validate(sc, create);
	if (error != 0)
		return (error);
	strlcpy(sc->info.name, create->name, sizeof(sc->info.name));
	strlcpy(sc->info.serial, create->serial, sizeof(sc->info.serial));
	sc->info.idBus = BUS_BLUETOOTH;
	sc->info.idVendor = create->vendor;
	sc->info.idProduct = create->product;
	sc->info.idVersion = create->version;
	sc->info.rdescsize = create->descriptor_length;
	memcpy(sc->descriptor, create->descriptor, create->descriptor_length);
	bus_topo_lock();
	dc = devclass_find("nexus");
	nexus = dc == NULL ? NULL : devclass_get_device(dc, 0);
	dev = nexus == NULL ? NULL : BUS_ADD_CHILD(nexus, 0, "vhid", DEVICE_UNIT_ANY);
	if (dev == NULL) {
		error = ENXIO;
		goto out;
	}
	device_set_softc(dev, sc);
	error = device_probe_and_attach(dev);
	if (error == 0) {
		sc->dev = dev;
		device_busy(dev);
	} else {
		device_set_softc(dev, NULL);
		device_delete_child(nexus, dev);
	}
out:
	bus_topo_unlock();
	return (error);
}

static int
vhid_ioctl(struct cdev *dev __unused, u_long cmd, caddr_t data,
    int flags __unused, struct thread *td __unused)
{
	struct vhid_softc *sc;
	struct vhid_input_size *size;
	int error;

	error = devfs_get_cdevpriv((void **)&sc);
	if (error != 0)
		return (error);
	sx_xlock(&sc->io_lock);
	switch (cmd) {
	case VHID_CREATE:
		error = vhid_create(sc, (const void *)data);
		break;
	case VHID_GET_INPUT_SIZE:
		size = (void *)data;
		if (sc->dev == NULL || size->report_id > UINT8_MAX ||
		    sc->input_size[size->report_id] == 0) {
			error = ENOENT;
			break;
		}
		size->size = sc->input_size[size->report_id] - (size->report_id != 0);
		break;
	default:
		error = ENOTTY;
		break;
	}
	sx_xunlock(&sc->io_lock);
	return (error);
}

static int
vhid_write(struct cdev *dev __unused, struct uio *uio, int flags __unused)
{
	struct vhid_softc *sc;
	hid_intr_t *intr;
	void *context;
	uint8_t report[VHID_MAX_REPORT], id;
	size_t len;
	int error;

	error = devfs_get_cdevpriv((void **)&sc);
	if (error != 0)
		return (error);
	len = uio->uio_resid;
	if (len == 0 || len > sizeof(report))
		return (EMSGSIZE);
	sx_xlock(&sc->io_lock);
	if (sc->dev == NULL) {
		error = ENXIO;
		goto out;
	}
	error = uiomove(report, len, uio);
	if (error != 0)
		goto out;
	id = sc->numbered ? report[0] : 0;
	if (sc->input_size[id] != len) {
		error = EINVAL;
		goto out;
	}
	mtx_lock(&sc->intr_lock);
	intr = sc->active ? sc->intr : NULL;
	context = sc->intr_ctx;
	if (intr != NULL)
		sc->in_flight++;
	mtx_unlock(&sc->intr_lock);
	if (intr != NULL) {
		intr(context, report, len);
		mtx_lock(&sc->intr_lock);
		if (--sc->in_flight == 0)
			cv_broadcast(&sc->intr_cv);
		mtx_unlock(&sc->intr_lock);
	}
out:
	sx_xunlock(&sc->io_lock);
	return (error);
}

static struct cdevsw vhid_cdevsw = {
	.d_version = D_VERSION,
	.d_open = vhid_open,
	.d_ioctl = vhid_ioctl,
	.d_write = vhid_write,
	.d_name = "vhid",
};

static int
vhid_modevent(module_t mod __unused, int type, void *arg __unused)
{
	switch (type) {
	case MOD_LOAD:
		vhid_cdev = make_dev(&vhid_cdevsw, 0, UID_ROOT, GID_WHEEL, 0600, "vhid");
		return (0);
	case MOD_QUIESCE:
		return (atomic_load_acq_int(&vhid_opens) != 0 ? EBUSY : 0);
	case MOD_UNLOAD:
		if (atomic_load_acq_int(&vhid_opens) != 0)
			return (EBUSY);
		destroy_dev(vhid_cdev);
		return (0);
	case MOD_SHUTDOWN:
		return (0);
	default:
		return (EOPNOTSUPP);
	}
}

static device_method_t vhid_methods[] = {
	DEVMETHOD(device_probe, vhid_probe),
	DEVMETHOD(device_attach, vhid_attach),
	DEVMETHOD(device_detach, vhid_detach),
	DEVMETHOD(device_suspend, bus_generic_suspend),
	DEVMETHOD(device_resume, bus_generic_resume),
	DEVMETHOD(hid_intr_setup, vhid_intr_setup),
	DEVMETHOD(hid_intr_unsetup, vhid_intr_unsetup),
	DEVMETHOD(hid_intr_start, vhid_intr_start),
	DEVMETHOD(hid_intr_stop, vhid_intr_stop),
	DEVMETHOD(hid_get_rdesc, vhid_get_rdesc),
	DEVMETHOD(hid_set_protocol, vhid_set_protocol),
	DEVMETHOD_END
};

static driver_t vhid_driver = {
	.name = "vhid",
	.methods = vhid_methods,
};

DRIVER_MODULE(vhid, nexus, vhid_driver, vhid_modevent, NULL);
MODULE_DEPEND(vhid, hid, 1, 1, 1);
MODULE_DEPEND(vhid, hidbus, 1, 1, 1);
MODULE_VERSION(vhid, 1);
