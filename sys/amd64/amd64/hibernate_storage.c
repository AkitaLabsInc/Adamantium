/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Claim a dedicated GPT hibernation provider for the software S4 path.
 * A GEOM exclusive consumer protects the partition from conflicting write
 * access and partition-table changes while it is registered.
 */
#include <sys/param.h>
#include <sys/conf.h>
#include <sys/kernel.h>
#include <sys/malloc.h>
#include <sys/priv.h>
#include <sys/sx.h>
#include <sys/sysctl.h>
#include <sys/systm.h>

#include <geom/geom.h>
#include <machine/hibernate_image.h>
#include <vm/vm.h>
#include <vm/vm_param.h>
#include <vm/vm_dumpset.h>

struct hibernate_storage {
	struct g_consumer *consumer;
	bool probing;
	bool orphaned;
};

static struct hibernate_storage *storage;
static struct sx storage_sx;
SX_SYSINIT(hibernate_storage, &storage_sx, "hibernation storage");
SYSCTL_NODE(_hw, OID_AUTO, hibernate, CTLFLAG_RD | CTLFLAG_MPSAFE, NULL,
    "Software hibernation");

static uint64_t
storage_required_bytes(void)
{
	uint64_t bytes = HIBERNATE_IMAGE_OFFSET + 128 * 1024;

	for (unsigned int i = 0; i < PHYS_AVAIL_COUNT && dump_avail[i + 1] != 0; i += 2)
		bytes += dump_avail[i + 1] - dump_avail[i];
	return (bytes);
}

static void
storage_destroy(struct hibernate_storage *s)
{
	struct g_consumer *cp = s->consumer;
	struct g_geom *gp = cp->geom;

	g_topology_assert();
	s->probing = true;
	if (storage == s)
		storage = NULL;
	if (cp->provider != NULL) {
		if (cp->acr != 0 || cp->acw != 0 || cp->ace != 0)
			g_access(cp, -cp->acr, -cp->acw, -cp->ace);
		g_detach(cp);
	}
	g_destroy_consumer(cp);
	g_destroy_geom(gp);
	g_free(s);
}

static void
storage_orphan(struct g_consumer *cp)
{
	struct hibernate_storage *s = cp->geom->softc;

	g_topology_assert();
	s->orphaned = true;
	/* The registering thread owns the consumer until its attribute I/O completes. */
	if (!s->probing)
		storage_destroy(s);
}

static struct g_class hibernate_storage_class = {
	.name = "HIBERNATE",
	.version = G_VERSION,
	.orphan = storage_orphan,
	.spoiled = storage_orphan,
};

DECLARE_GEOM_CLASS(hibernate_storage_class, g_hibernate_storage);

/* Called with storage_sx held, with no physical writes to the provider. */
static int
storage_register(const char *name)
{
	struct hibernate_storage *s;
	struct g_provider *pp;
	struct g_geom *gp;
	struct g_consumer *cp;
	char type[32] = {0}, scheme[16] = {0};
	int error, len;

	g_topology_lock();
	if (storage != NULL && strcmp(name, storage->consumer->provider->name) == 0) {
		g_topology_unlock();
		return (0);
	}
	if (name[0] == '\0') {
		if (storage != NULL)
			storage_destroy(storage);
		g_topology_unlock();
		return (0);
	}
	pp = g_provider_by_name(name);
	if (pp == NULL) {
		g_topology_unlock();
		return (ENOENT);
	}
	if (pp->mediasize <= 0 || (uint64_t)pp->mediasize < storage_required_bytes() ||
	    pp->sectorsize < 512 || pp->sectorsize > HIBERNATE_IMAGE_PAGE_SIZE ||
	    !powerof2(pp->sectorsize)) {
		g_topology_unlock();
		return (ENOSPC);
	}
	s = g_malloc(sizeof(*s), M_WAITOK | M_ZERO);
	gp = g_new_geomf(&hibernate_storage_class, "hibernate.%s", name);
	gp->softc = s;
	cp = g_new_consumer(gp);
	s->consumer = cp;
	s->probing = true;
	error = g_attach(cp, pp);
	if (error == 0)
		error = g_access(cp, 1, 0, 0);
	if (error != 0)
		goto fail;
	g_topology_unlock();
	len = sizeof(type);
	error = g_io_getattr("PART::type", cp, &len, type);
	if (error == 0) {
		len = sizeof(scheme);
		error = g_io_getattr("PART::scheme", cp, &len, scheme);
	}
	if (error == 0 && (strncmp(type, "freebsd-hibernate", sizeof(type)) != 0 ||
	    strncmp(scheme, "GPT", sizeof(scheme)) != 0))
		error = EINVAL;
	g_topology_lock();
	if (error == 0 && !s->orphaned)
		error = g_access(cp, 0, 1, 1);
	if (error == 0 && s->orphaned)
		error = ENXIO;
	if (error != 0)
		goto fail;
	s->probing = false;
	/* Keep the old claim until its replacement has been fully validated. */
	if (storage != NULL)
		storage_destroy(storage);
	storage = s;
	g_topology_unlock();
	return (0);
fail:
	storage_destroy(s);
	g_topology_unlock();
	return (error);
}

static int
sysctl_hibernate_storage(SYSCTL_HANDLER_ARGS)
{
	char name[SPECNAMELEN + 1] = {0};
	const char *provider;
	int error;

	sx_xlock(&storage_sx);
	g_topology_lock();
	if (storage != NULL)
		strlcpy(name, storage->consumer->provider->name, sizeof(name));
	g_topology_unlock();
	error = sysctl_handle_string(oidp, name, sizeof(name), req);
	if (error == 0 && req->newptr != NULL) {
		error = priv_check(req->td, PRIV_GEOM);
		if (error == 0) {
			provider = strncmp(name, "/dev/", 5) == 0 ? name + 5 : name;
			error = storage_register(provider);
		}
	}
	sx_xunlock(&storage_sx);
	return (error);
}
SYSCTL_PROC(_hw_hibernate, OID_AUTO, storage, CTLTYPE_STRING | CTLFLAG_RW | CTLFLAG_MPSAFE,
    NULL, 0, sysctl_hibernate_storage, "A", "Exclusively claimed GPT hibernation provider");

static int
sysctl_hibernate_required_bytes(SYSCTL_HANDLER_ARGS)
{
	uint64_t bytes = storage_required_bytes();

	return (sysctl_handle_64(oidp, &bytes, 0, req));
}
SYSCTL_PROC(_hw_hibernate, OID_AUTO, required_bytes, CTLTYPE_U64 | CTLFLAG_RD | CTLFLAG_MPSAFE,
    NULL, 0, sysctl_hibernate_required_bytes, "QU", "Conservative full-image storage capacity");
