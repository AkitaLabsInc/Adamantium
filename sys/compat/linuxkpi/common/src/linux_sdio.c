/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/param.h>
#include <sys/bus.h>
#include <sys/kernel.h>
#include <sys/malloc.h>
#include <sys/module.h>
#include <sys/systm.h>
#include <machine/atomic.h>

#include <dev/sdio/sdio_subr.h>

#define LINUXKPI_SDIO_NOMAP
#include <linux/compat.h>
#include <linux/mmc/sdio_func.h>

/* One Linux card and shared function table per native SDIO bus. */
struct lkpi_sdio_card {
	struct list_head link;
	struct linuxkpi_mmc_card card;
	struct linuxkpi_mmc_host host;
	struct linuxkpi_sdio_func funcs[7];
	unsigned int attached;
	u_int irq_enabled;
};

struct lkpi_sdio_softc {
	struct linuxkpi_sdio_func *func;
};

static LIST_HEAD(lkpi_sdio_cards);
static u_int lkpi_sdio_live_cards;
static unsigned int lkpi_sdio_drivers;

static void
lkpi_sdio_enable_irq(struct linuxkpi_mmc_host *host, int enable)
{
	struct lkpi_sdio_card *card;

	card = container_of(host, struct lkpi_sdio_card, host);
	atomic_store_rel_int(&card->irq_enabled, enable != 0);
}

static const struct linuxkpi_mmc_host_ops lkpi_sdio_host_ops = {
	.enable_sdio_irq = lkpi_sdio_enable_irq,
};

static void
lkpi_sdio_card_release(struct device *dev)
{
	struct linuxkpi_mmc_card *card;
	struct lkpi_sdio_card *sc;

	card = container_of(dev, struct linuxkpi_mmc_card, dev);
	sc = container_of(card, struct lkpi_sdio_card, card);
	lkpi_devres_release_free_list(dev);
	spin_lock_destroy(&dev->devres_lock);
	free(sc, M_DEVBUF);
	atomic_subtract_int(&lkpi_sdio_live_cards, 1);
}

static void
lkpi_sdio_func_release(struct device *dev)
{
	struct linuxkpi_sdio_func *func;

	func = container_of(dev, struct linuxkpi_sdio_func, dev);
	lkpi_devres_release_free_list(dev);
	spin_lock_destroy(&dev->devres_lock);
	put_device(&func->card->dev);
}

static int
lkpi_sdio_dev_init(struct device *dev, device_t bsddev, struct device *parent,
    void (*release)(struct device *), const char *name)
{
	dev->bsddev = bsddev;
	dev->parent = parent;
	dev->release = release;
	dev->irq = LINUX_IRQ_INVALID;
	spin_lock_init(&dev->devres_lock);
	INIT_LIST_HEAD(&dev->devres_head);
	INIT_LIST_HEAD(&dev->irqents);
	return (-kobject_init_and_add(&dev->kobj, &linux_dev_ktype, &parent->kobj,
	    "%s", name));
}

static void
lkpi_sdio_drop_card(struct lkpi_sdio_card *sc)
{
	struct linuxkpi_sdio_func *func;

	/* All function objects retain a reference to their containing card. */
	for (unsigned int i = 0; i < nitems(sc->card.sdio_func); i++) {
		func = sc->card.sdio_func[i];
		if (func == NULL)
			continue;
		if (func->irq_handler != NULL)
			linuxkpi_sdio_release_irq(func);
		lkpi_devres_release_free_list(&func->dev);
		dev_set_drvdata(&func->dev, NULL);
		sc->card.sdio_func[i] = NULL;
		put_device(&func->dev);
	}
	put_device(&sc->card.dev);
}

static int
lkpi_sdio_get_card(device_t parent, struct lkpi_sdio_card **result)
{
	struct lkpi_sdio_card *sc;
	struct linuxkpi_sdio_func *func;
	struct sdio_func *native;
	device_t *children;
	char name[16];
	int count, error;

	bus_topo_assert();
	list_for_each_entry(sc, &lkpi_sdio_cards, link) {
		if (sc->card.dev.bsddev == parent) {
			*result = sc;
			return (0);
		}
	}
	error = device_get_children(parent, &children, &count);
	if (error != 0)
		return (error);
	sc = malloc(sizeof(*sc), M_DEVBUF, M_WAITOK | M_ZERO);
	atomic_add_int(&lkpi_sdio_live_cards, 1);
	sc->host.ops = &lkpi_sdio_host_ops;
	sc->host.max_req_size = MIN(maxphys, 511 * 512);
	sc->host.max_blk_size = 2048;
	sc->host.max_blk_count = 511;
	sc->card.host = &sc->host;
	sc->irq_enabled = 1;
	error = lkpi_sdio_dev_init(&sc->card.dev, parent, &linux_root_device,
	    lkpi_sdio_card_release, device_get_nameunit(parent));
	if (error != 0)
		goto fail;
	for (int i = 0; i < count; i++) {
		native = device_get_ivars(children[i]);
		if (native == NULL || native->fn == 0 ||
		    native->fn > nitems(sc->funcs))
			continue;
		if (sc->card.sdio_func[native->fn - 1] != NULL) {
			error = EINVAL;
			goto fail;
		}
		func = &sc->funcs[native->fn - 1];
		func->card = &sc->card;
		func->native = native;
		func->num = native->fn;
		func->vendor = native->vendor;
		func->device = native->device;
		func->class = native->class;
		func->max_blksize = native->max_blksize;
		func->cur_blksize = native->cur_blksize;
		func->enable_timeout = native->timeout;
		get_device(&sc->card.dev);
		sc->card.sdio_func[func->num - 1] = func;
		snprintf(name, sizeof(name), "fn%u", func->num);
		error = lkpi_sdio_dev_init(&func->dev, children[i], &sc->card.dev,
		    lkpi_sdio_func_release, name);
		if (error != 0)
			goto fail;
		sc->card.sdio_funcs++;
	}
	free(children, M_TEMP);
	list_add(&sc->link, &lkpi_sdio_cards);
	*result = sc;
	return (0);
fail:
	free(children, M_TEMP);
	lkpi_sdio_drop_card(sc);
	return (error);
}

static void
lkpi_sdio_put_card(struct lkpi_sdio_card *sc)
{
	bus_topo_assert();
	if (sc->attached == 0) {
		list_del(&sc->link);
		lkpi_sdio_drop_card(sc);
	}
}

static const struct sdio_device_id *
lkpi_sdio_match(struct linuxkpi_sdio_driver *driver, struct sdio_func *func)
{
	const struct sdio_device_id *id;

	if (func == NULL || func->fn == 0 || func->fn > 7 ||
	    driver->id_table == NULL)
		return (NULL);
	for (id = driver->id_table; id->class || id->vendor || id->device ||
	    id->driver_data; id++) {
		if ((id->class == 0xff || id->class == func->class) &&
		    (id->vendor == SDIO_ANY_ID || id->vendor == func->vendor) &&
		    (id->device == SDIO_ANY_ID || id->device == func->device))
			return (id);
	}
	return (NULL);
}

static struct linuxkpi_sdio_driver *
lkpi_sdio_driver(device_t dev)
{
	return (container_of(device_get_driver(dev),
	    struct linuxkpi_sdio_driver, bsddriver));
}

static int
lkpi_sdio_probe(device_t dev)
{
	struct linuxkpi_sdio_driver *driver = lkpi_sdio_driver(dev);

	if (lkpi_sdio_match(driver, device_get_ivars(dev)) == NULL)
		return (ENXIO);
	device_set_desc(dev, driver->name);
	return (BUS_PROBE_DEFAULT);
}

static void
lkpi_sdio_unbind(struct linuxkpi_sdio_func *func)
{
	if (func->irq_handler != NULL)
		linuxkpi_sdio_release_irq(func);
	lkpi_devres_release_free_list(&func->dev);
	dev_set_drvdata(&func->dev, NULL);
	func->dev.driver = NULL;
}

static int
lkpi_sdio_attach(device_t dev)
{
	struct lkpi_sdio_softc *softc = device_get_softc(dev);
	struct linuxkpi_sdio_driver *driver = lkpi_sdio_driver(dev);
	struct sdio_func *native = device_get_ivars(dev);
	struct linuxkpi_sdio_func *func;
	const struct sdio_device_id *id;
	struct lkpi_sdio_card *sc;
	int error;

	if ((id = lkpi_sdio_match(driver, native)) == NULL)
		return (ENXIO);
	linux_set_current(curthread);
	error = lkpi_sdio_get_card(device_get_parent(dev), &sc);
	if (error != 0)
		return (error);
	func = sc->card.sdio_func[native->fn - 1];
	if (func == NULL || func->native != native || func->dev.driver != NULL) {
		lkpi_sdio_put_card(sc);
		return (ENXIO);
	}
	func->dev.driver = &driver->drv;
	error = driver->probe(func, id);
	if (error != 0) {
		lkpi_sdio_unbind(func);
		lkpi_sdio_put_card(sc);
		return (error < 0 ? -error : error);
	}
	softc->func = func;
	sc->attached++;
	return (0);
}

static int
lkpi_sdio_detach(device_t dev)
{
	struct lkpi_sdio_softc *softc = device_get_softc(dev);
	struct linuxkpi_sdio_driver *driver = lkpi_sdio_driver(dev);
	struct linuxkpi_sdio_func *func = softc->func;
	struct lkpi_sdio_card *sc;

	linux_set_current(curthread);
	sc = container_of(func->card, struct lkpi_sdio_card, card);
	if (driver->remove != NULL)
		driver->remove(func);
	lkpi_sdio_unbind(func);
	softc->func = NULL;
	KASSERT(sc->attached > 0, ("SDIO card attachment underflow"));
	sc->attached--;
	lkpi_sdio_put_card(sc);
	return (0);
}

static int
lkpi_sdio_shutdown(device_t dev)
{
	struct lkpi_sdio_softc *sc = device_get_softc(dev);
	struct linuxkpi_sdio_driver *driver = lkpi_sdio_driver(dev);

	linux_set_current(curthread);
	if (driver->shutdown != NULL)
		driver->shutdown(sc->func);
	else if (driver->drv.shutdown != NULL)
		driver->drv.shutdown(&sc->func->dev);
	return (0);
}

static int
lkpi_sdio_suspend(device_t dev)
{
	struct lkpi_sdio_softc *sc = device_get_softc(dev);
	const struct dev_pm_ops *pm = sc->func->dev.driver->pm;

	linux_set_current(curthread);
	return (pm != NULL && pm->suspend != NULL ?
	    -pm->suspend(&sc->func->dev) : EOPNOTSUPP);
}

static int
lkpi_sdio_resume(device_t dev)
{
	struct lkpi_sdio_softc *sc = device_get_softc(dev);
	const struct dev_pm_ops *pm = sc->func->dev.driver->pm;

	linux_set_current(curthread);
	return (pm != NULL && pm->resume != NULL ?
	    -pm->resume(&sc->func->dev) : EOPNOTSUPP);
}

static device_method_t lkpi_sdio_methods[] = {
	DEVMETHOD(device_probe, lkpi_sdio_probe),
	DEVMETHOD(device_attach, lkpi_sdio_attach),
	DEVMETHOD(device_detach, lkpi_sdio_detach),
	DEVMETHOD(device_shutdown, lkpi_sdio_shutdown),
	DEVMETHOD(device_suspend, lkpi_sdio_suspend),
	DEVMETHOD(device_resume, lkpi_sdio_resume),
	DEVMETHOD_END
};

int
linuxkpi_sdio_register_driver(struct linuxkpi_sdio_driver *driver)
{
	devclass_t dc;
	int error;

	if (driver->name == NULL || driver->probe == NULL ||
	    driver->id_table == NULL)
		return (-EINVAL);
	linux_set_current(curthread);
	bus_topo_lock();
	if (driver->bsddriver.refs != 0) {
		error = EBUSY;
		goto out;
	}
	dc = devclass_create("sdiob");
	if (dc == NULL) {
		error = ENXIO;
		goto out;
	}
	driver->drv.name = driver->name;
	driver->bsddriver.name = driver->name;
	driver->bsddriver.methods = lkpi_sdio_methods;
	driver->bsddriver.size = sizeof(struct lkpi_sdio_softc);
	error = devclass_add_driver(dc, &driver->bsddriver, BUS_PASS_DEFAULT, NULL);
	if (error == 0)
		lkpi_sdio_drivers++;
out:
	bus_topo_unlock();
	return (-error);
}

int
linuxkpi_sdio_unregister_driver(struct linuxkpi_sdio_driver *driver)
{
	devclass_t dc;
	int error;

	linux_set_current(curthread);
	bus_topo_lock();
	dc = devclass_find("sdiob");
	if (dc == NULL || driver->bsddriver.refs == 0)
		error = ENOENT;
	else {
		error = devclass_delete_driver(dc, &driver->bsddriver);
		if (error == 0)
			lkpi_sdio_drivers--;
	}
	bus_topo_unlock();
	return (-error);
}

int
linuxkpi_sdio_driver_event(module_t mod __unused, int event, void *arg)
{
	struct linuxkpi_sdio_driver *driver = arg;

	switch (event) {
	case MOD_LOAD:
		return (-linuxkpi_sdio_register_driver(driver));
	case MOD_UNLOAD:
		return (-linuxkpi_sdio_unregister_driver(driver));
	case MOD_QUIESCE:
	case MOD_SHUTDOWN:
		return (0);
	default:
		return (EOPNOTSUPP);
	}
}

void
linuxkpi_sdio_claim_host(struct linuxkpi_sdio_func *func)
{
	sdio_claim_host(func->native);
}

void
linuxkpi_sdio_release_host(struct linuxkpi_sdio_func *func)
{
	sdio_release_host(func->native);
}

int
linuxkpi_sdio_enable_func(struct linuxkpi_sdio_func *func)
{
	struct sdio_func *native = func->native;
	unsigned int timeout;
	int error;

	sdio_claim_host(native);
	timeout = native->timeout;
	native->timeout = MAX(1U, func->enable_timeout);
	error = sdio_enable_func(native);
	native->timeout = timeout;
	sdio_release_host(native);
	return (-error);
}

int
linuxkpi_sdio_disable_func(struct linuxkpi_sdio_func *func)
{
	return (-sdio_disable_func(func->native));
}

int
linuxkpi_sdio_set_block_size(struct linuxkpi_sdio_func *func, unsigned int size)
{
	struct sdio_func *native = func->native;
	int error;

	if (size == 0)
		size = MIN(func->max_blksize, 512);
	if (size == 0 || size > func->max_blksize || size >
	    func->card->host->max_blk_size)
		return (-EINVAL);
	sdio_claim_host(native);
	error = sdio_set_block_size(native, size);
	func->cur_blksize = native->cur_blksize;
	sdio_release_host(native);
	return (-error);
}

static void
lkpi_sdio_interrupt(struct sdio_func *native __unused, void *arg)
{
	struct linuxkpi_sdio_func *func = arg;
	struct lkpi_sdio_card *sc;

	sc = container_of(func->card, struct lkpi_sdio_card, card);
	if (atomic_load_acq_int(&sc->irq_enabled) && func->irq_handler != NULL) {
		linux_set_current(curthread);
		func->irq_handler(func);
	}
}

int
linuxkpi_sdio_claim_irq(struct linuxkpi_sdio_func *func,
    linuxkpi_sdio_irq_handler_t *handler)
{
	int error;

	if (handler == NULL)
		return (-EINVAL);
	sdio_claim_host(func->native);
	if (func->irq_handler != NULL)
		error = EBUSY;
	else {
		func->irq_handler = handler;
		error = sdio_claim_irq(func->native, lkpi_sdio_interrupt, func);
		if (error != 0)
			func->irq_handler = NULL;
	}
	sdio_release_host(func->native);
	return (-error);
}

int
linuxkpi_sdio_release_irq(struct linuxkpi_sdio_func *func)
{
	int error;

	sdio_claim_host(func->native);
	if (func->irq_handler == NULL)
		error = ENOENT;
	else {
		error = sdio_release_irq(func->native);
		func->irq_handler = NULL;
	}
	sdio_release_host(func->native);
	return (-error);
}

uint8_t
linuxkpi_sdio_readb(struct linuxkpi_sdio_func *func, unsigned int addr, int *err)
{
	uint8_t value;
	int error;

	value = sdio_read_1(func->native, addr, &error);
	if (err != NULL)
		*err = -error;
	return (value);
}

uint16_t
linuxkpi_sdio_readw(struct linuxkpi_sdio_func *func, unsigned int addr, int *err)
{
	uint16_t value;
	int error;

	value = sdio_read_2(func->native, addr, &error);
	if (err != NULL)
		*err = -error;
	return (value);
}

uint32_t
linuxkpi_sdio_readl(struct linuxkpi_sdio_func *func, unsigned int addr, int *err)
{
	uint32_t value;
	int error;

	value = sdio_read_4(func->native, addr, &error);
	if (err != NULL)
		*err = -error;
	return (value);
}

void
linuxkpi_sdio_writeb(struct linuxkpi_sdio_func *func, uint8_t val,
    unsigned int addr, int *err)
{
	int error;

	sdio_write_1(func->native, addr, val, &error);
	if (err != NULL)
		*err = -error;
}

void
linuxkpi_sdio_writew(struct linuxkpi_sdio_func *func, uint16_t val,
    unsigned int addr, int *err)
{
	int error;

	sdio_write_2(func->native, addr, val, &error);
	if (err != NULL)
		*err = -error;
}

void
linuxkpi_sdio_writel(struct linuxkpi_sdio_func *func, uint32_t val,
    unsigned int addr, int *err)
{
	int error;

	sdio_write_4(func->native, addr, val, &error);
	if (err != NULL)
		*err = -error;
}

uint8_t
linuxkpi_sdio_f0_readb(struct linuxkpi_sdio_func *func, unsigned int addr,
    int *err)
{
	uint8_t value;
	int error;

	value = sdio_f0_read_1(func->native, addr, &error);
	if (err != NULL)
		*err = -error;
	return (value);
}

void
linuxkpi_sdio_f0_writeb(struct linuxkpi_sdio_func *func, uint8_t value,
    unsigned int addr, int *err)
{
	int error = EINVAL;

	/* Linux restricts writes through function zero to vendor registers. */
	if (addr >= 0xf0 && addr <= 0xff)
		sdio_f0_write_1(func->native, addr, value, &error);
	if (err != NULL)
		*err = -error;
}

int
linuxkpi_sdio_memcpy_fromio(struct linuxkpi_sdio_func *func, void *buf,
    unsigned int addr, int count)
{
	return (count < 0 ? -EINVAL :
	    -sdio_read_multi(func->native, addr, buf, count, true));
}

int
linuxkpi_sdio_memcpy_toio(struct linuxkpi_sdio_func *func, unsigned int addr,
    const void *buf, int count)
{
	return (count < 0 ? -EINVAL :
	    -sdio_write_multi(func->native, addr, buf, count, true));
}

int
linuxkpi_sdio_readsb(struct linuxkpi_sdio_func *func, void *buf,
    unsigned int addr, int count)
{
	return (count < 0 ? -EINVAL :
	    -sdio_read_multi(func->native, addr, buf, count, false));
}

int
linuxkpi_sdio_writesb(struct linuxkpi_sdio_func *func, unsigned int addr,
    const void *buf, int count)
{
	return (count < 0 ? -EINVAL :
	    -sdio_write_multi(func->native, addr, buf, count, false));
}

unsigned int
linuxkpi_sdio_align_size(struct linuxkpi_sdio_func *func, unsigned int size)
{
	if (size > UINT_MAX - 3)
		return (size);
	return (roundup2(size, 4) <= func->card->host->max_req_size ?
	    roundup2(size, 4) : size);
}

static int
lkpi_sdio_modevent(module_t mod __unused, int event, void *arg __unused)
{
	int error;

	switch (event) {
	case MOD_LOAD:
	case MOD_SHUTDOWN:
		return (0);
	case MOD_QUIESCE:
	case MOD_UNLOAD:
		bus_topo_lock();
		error = lkpi_sdio_drivers != 0 ||
		    atomic_load_acq_int(&lkpi_sdio_live_cards) != 0 ? EBUSY : 0;
		bus_topo_unlock();
		return (error);
	default:
		return (EOPNOTSUPP);
	}
}

static moduledata_t lkpi_sdio_module = {
	"linuxkpi_sdio", lkpi_sdio_modevent, NULL
};
DECLARE_MODULE(linuxkpi_sdio, lkpi_sdio_module, SI_SUB_DRIVERS, SI_ORDER_MIDDLE);
MODULE_VERSION(linuxkpi_sdio, 1);
MODULE_DEPEND(linuxkpi_sdio, linuxkpi, 1, 1, 1);
MODULE_DEPEND(linuxkpi_sdio, sdiob, 1, 1, 1);
