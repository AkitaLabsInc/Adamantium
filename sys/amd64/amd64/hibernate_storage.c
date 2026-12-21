/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Claim a dedicated GPT hibernation provider for the software S4 path.
 * A GEOM exclusive consumer protects the partition from conflicting write
 * access and partition-table changes while it is registered.
 */
#include <sys/param.h>
#include <sys/conf.h>
#include <sys/bus.h>
#include <sys/endian.h>
#include <sys/efi.h>
#include <sys/kernel.h>
#include <sys/malloc.h>
#include <sys/priv.h>
#include <sys/sx.h>
#include <sys/sysctl.h>
#include <sys/systm.h>

#include <geom/geom.h>
#include <geom/geom_hibernate.h>
#include <machine/cpufunc.h>
#include <machine/md_var.h>
#include <machine/hibernate_virtio.h>
#include <machine/hibernate_nvme.h>
#include <machine/hibernate_dma.h>
#include <machine/hibernate_pci.h>
#include <machine/hibernate_image.h>
#include <machine/hibernate_storage.h>
#include <vm/vm.h>
#include <vm/vm_param.h>
#include <vm/vm_dumpset.h>
#include <vm/pmap.h>
#include <vm/vm_page.h>

#include "device_if.h"
#include "opt_efirt.h"
#include "opt_pci.h"

#if defined(DEV_PCI) && defined(EFIRT)
#include <sys/rman.h>
#include <dev/pci/pcireg.h>
#include <dev/pci/pcivar.h>
#endif

struct hibernate_storage {
	struct g_consumer *consumer;
	struct g_hibernate_disk disk;
	uint8_t partition_id[16];
	bool polled_failed;
	bool probing;
	bool orphaned;
};

static struct hibernate_storage *storage;
static bool storage_dma_available;
static struct hibernate_transaction *transaction;
static struct sx storage_sx;
SX_SYSINIT(hibernate_storage, &storage_sx, "hibernation storage");
SYSCTL_NODE(_hw, OID_AUTO, hibernate, CTLFLAG_RD | CTLFLAG_MPSAFE, NULL,
    "Software hibernation");

static int hibernate_enable;
SYSCTL_INT(_hw_hibernate, OID_AUTO, enable, CTLFLAG_RDTUN,
    &hibernate_enable, 0, "Enable the experimental EFI software S4 path at boot");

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
	if (s->disk.device != NULL)
		device_unbusy(s->disk.device);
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

	if (transaction != NULL)
		return (EBUSY);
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
	/* Resolve the stable GPT identity and optional raw polled transport
	 * only after acquiring the partition's exclusive write lease. */
	g_topology_unlock();
	len = sizeof(s->partition_id);
	error = g_io_getattr("PART::uuid", cp, &len, s->partition_id);
	if (error == 0 && len != sizeof(s->partition_id))
		error = EIO;
	if (error == 0) {
		len = sizeof(s->disk);
		if (g_io_getattr("GEOM::hibernate", cp, &len, &s->disk) != 0 ||
		    len != sizeof(s->disk) || s->disk.device == NULL ||
		    memcmp(s->partition_id, s->disk.partition_id, sizeof(s->partition_id)) != 0) {
			if (s->disk.device != NULL)
				device_unbusy(s->disk.device);
			memset(&s->disk, 0, sizeof(s->disk));
		}
	}
	g_topology_lock();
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

static int
sysctl_hibernate_storage_uuid(SYSCTL_HANDLER_ARGS)
{
	char uuid[37] = {0};
	const uint8_t *id;

	g_topology_lock();
	if (storage != NULL) {
		id = storage->partition_id;
		snprintf(uuid, sizeof(uuid),
		    "%08x-%04x-%04x-%02x%02x-%02x%02x%02x%02x%02x%02x",
		    le32dec(id), le16dec(id + 4), le16dec(id + 6), id[8], id[9],
		    id[10], id[11], id[12], id[13], id[14], id[15]);
	}
	g_topology_unlock();
	return (sysctl_handle_string(oidp, uuid, sizeof(uuid), req));
}
SYSCTL_PROC(_hw_hibernate, OID_AUTO, storage_uuid, CTLTYPE_STRING | CTLFLAG_RD |
    CTLFLAG_MPSAFE, NULL, 0, sysctl_hibernate_storage_uuid, "A",
    "GPT unique identifier of the claimed hibernation partition");

struct storage_writer {
	enum g_hibernate_disk_type type;
	union {
		struct hibernate_virtio *virtio;
		struct hibernate_nvme *nvme;
	};
};

static bool
storage_writer_available(const struct hibernate_storage *s)
{
	return (storage_dma_available && s != NULL && !s->orphaned && !s->polled_failed &&
	    s->disk.device != NULL && s->disk.pci != NULL &&
	    (s->disk.type == G_HIBERNATE_DISK_VIRTIO_PCI ||
	    s->disk.type == G_HIBERNATE_DISK_NVME_PCI));
}

void
hibernate_storage_set_dma_available(bool available)
{
	storage_dma_available = available;
}

static int
sysctl_hibernate_storage_transport(SYSCTL_HANDLER_ARGS)
{
	const char *name = "none";

	g_topology_lock();
	if (storage != NULL && !storage->orphaned) {
		switch (storage->disk.type) {
		case G_HIBERNATE_DISK_VIRTIO_PCI:
			name = "virtio-pci";
			break;
		case G_HIBERNATE_DISK_NVME_PCI:
			name = "nvme-pci";
			break;
		default:
			break;
		}
	}
	g_topology_unlock();
	return (sysctl_handle_string(oidp, __DECONST(char *, name), 0, req));
}
SYSCTL_PROC(_hw_hibernate, OID_AUTO, storage_transport, CTLTYPE_STRING | CTLFLAG_RD |
    CTLFLAG_MPSAFE, NULL, 0, sysctl_hibernate_storage_transport, "A",
    "Storage transport identified for the claimed hibernation partition");

static size_t
storage_writer_size(const struct g_hibernate_disk *disk)
{
	return (disk->type == G_HIBERNATE_DISK_NVME_PCI ?
	    hibernate_nvme_workspace_size() : hibernate_virtio_workspace_size());
}

static int
storage_writer_prepare(struct storage_writer *writer, uint64_t paddr,
    size_t bytes, const struct g_hibernate_disk *disk)
{
	writer->type = disk->type;
	if (writer->type == G_HIBERNATE_DISK_NVME_PCI)
		return (hibernate_nvme_prepare(&writer->nvme, paddr, bytes, disk));
	return (hibernate_virtio_prepare(&writer->virtio, paddr, bytes, disk));
}

static int
storage_writer_start(struct storage_writer *writer)
{
	return (writer->type == G_HIBERNATE_DISK_NVME_PCI ?
	    hibernate_nvme_start(writer->nvme) : hibernate_virtio_start(writer->virtio));
}

static const struct hibernate_image_io *
storage_writer_io(struct storage_writer *writer)
{
	return (writer->type == G_HIBERNATE_DISK_NVME_PCI ?
	    hibernate_nvme_io(writer->nvme) : hibernate_virtio_io(writer->virtio));
}

static int
storage_writer_stop(struct storage_writer *writer)
{
	return (writer->type == G_HIBERNATE_DISK_NVME_PCI ?
	    hibernate_nvme_stop(writer->nvme) : hibernate_virtio_stop(writer->virtio));
}

static int
sysctl_hibernate_polled_writer(SYSCTL_HANDLER_ARGS)
{
	int available;

	g_topology_lock();
	available = storage_writer_available(storage);
	g_topology_unlock();
	return (sysctl_handle_int(oidp, &available, 0, req));
}
SYSCTL_PROC(_hw_hibernate, OID_AUTO, polled_writer, CTLTYPE_INT | CTLFLAG_RD |
    CTLFLAG_MPSAFE, NULL, 0, sysctl_hibernate_polled_writer, "I",
    "Reserved-memory polled storage transport available");

#define HIBERNATE_TEST_BYTES (128 * 1024)

/* Synthetic RAM keeps the diagnostic independent of live kernel memory. */
static int
test_memory_read(void *arg __unused, uint64_t addr, void *buffer, size_t len)
{
	uint8_t *p = buffer;

	for (size_t i = 0; i < len; i++)
		p[i] = (uint8_t)((addr + i) ^ ((addr + i) >> 12));
	return (0);
}

static int
test_memory_verify(void *arg __unused, uint64_t addr, const void *buffer, size_t len)
{
	const uint8_t *p = buffer;

	for (size_t i = 0; i < len; i++)
		if (p[i] != (uint8_t)((addr + i) ^ ((addr + i) >> 12)))
			return (EIO);
	return (0);
}

static int
storage_test_image(const struct hibernate_image_io *io, struct hibernate_image *image,
    void *scratch)
{
	struct hibernate_image_io test_io = *io;
	struct hibernate_restore_span spans[2];
	int error;

	test_io.size = HIBERNATE_TEST_BYTES;
	image->hardware_signature = 1234;
	image->pcb = (struct hibernate_pcb){ .cr0 = 0x80000001, .cr3 = 0x100000,
	    .cr4 = 0x20, .rip = UINT64_C(0xffffffff80201000),
	    .rsp = UINT64_C(0xfffff80000100000), .r12 = UINT64_C(0xfffff80000101000) };
	image->nsegments = 2;
	image->segments[0] = (struct hibernate_image_segment){ 0x100000, 4 * PAGE_SIZE, 0 };
	image->segments[1] = (struct hibernate_image_segment){ 0x200000, PAGE_SIZE, 0 };
	image->nchunks = 1;
	image->chunks[0] = (struct hibernate_chunk_desc){ 0x300000, 4 };
	error = hibernate_image_write(&test_io, image, test_memory_read, NULL, scratch, PAGE_SIZE);
	if (error == 0)
		error = hibernate_image_verify(&test_io, image, scratch, PAGE_SIZE);
	if (error != 0)
		return (error);
	if (image->nsegments != nitems(spans) || image->hardware_signature != 1234 ||
	    image->pcb.cr3 != 0x100000)
		return (EIO);
	for (size_t i = 0; i < nitems(spans); i++) {
		const struct hibernate_image_segment *seg = &image->segments[i];

		spans[i] = (struct hibernate_restore_span){ seg->paddr, seg->paddr,
		    seg->length, seg->offset };
	}
	error = hibernate_image_load(&test_io, image, spans, nitems(spans),
	    test_memory_verify, NULL, scratch, PAGE_SIZE);
	if (error == 0)
		error = hibernate_image_consume(&test_io, image, scratch, PAGE_SIZE);
	if (error == 0 && hibernate_image_verify(&test_io, image, scratch, PAGE_SIZE) != EINVAL)
		error = EIO;
	return (error);
}

/*
 * Exercise the real disk transport on an explicitly claimed partition.
 * Save and restore every modified byte. The image test requires an empty
 * commit block and uses a bounded synthetic image with no EFI resume request.
 */
static int
storage_polled_test(struct hibernate_storage *s, bool image_test)
{
	struct storage_writer writer;
	struct hibernate_image *image;
	const struct hibernate_image_io *io;
	device_t pci;
	vm_page_t pages;
	uint64_t paddr, offset;
	size_t workspace, npages, block, region, length;
	uint8_t *original, *pattern, *actual;
	int error, restore_error, stop_error, resume_error;
	bool saved = false, modified = false;

	workspace = storage_writer_size(&s->disk);
	region = image_test ? HIBERNATE_TEST_BYTES : PAGE_SIZE;
	offset = image_test ? 0 : HIBERNATE_IMAGE_OFFSET - PAGE_SIZE;
	npages = atop(workspace + 2 * region) + 1;
	if (image_test)
		npages += atop(round_page(sizeof(*image)));
	pages = vm_page_alloc_noobj_contig(VM_ALLOC_NOWAIT | VM_ALLOC_ZERO |
	    VM_ALLOC_NODUMP, npages, 1024 * 1024, UINT64_C(1) << 32,
	    PAGE_SIZE, 0, VM_MEMATTR_DEFAULT);
	if (pages == NULL)
		return (ENOMEM);
	paddr = VM_PAGE_TO_PHYS(pages);
	original = (uint8_t *)PHYS_TO_DMAP(paddr) + workspace;
	actual = original + region;
	pattern = actual + region;
	image = image_test ? (void *)(pattern + PAGE_SIZE) : NULL;
	if (image != NULL)
		memset(image, 0, sizeof(*image));
	error = storage_writer_prepare(&writer, paddr, workspace, &s->disk);
	if (error != 0)
		goto release;
	io = storage_writer_io(&writer);
	block = io->block_size;
	length = image_test ? region : block;
	for (size_t i = 0; i < block; i++)
		pattern[i] = (uint8_t)(i * 71 + 0x5a);

	/* Serialize with driver suspend/resume and device removal. */
	bus_topo_lock();
	pci = s->disk.pci;
	if (!hibernate_pci_dma_ready(pci)) {
		error = EBUSY;
		goto unlock;
	}
	error = DEVICE_SUSPEND(s->disk.device);
	if (error != 0)
		goto unlock;
	error = hibernate_pci_dma_fence(pci);
	if (error == 0)
		error = hibernate_pci_dma_enable(pci);
	if (error != 0)
		goto resume;
	error = storage_writer_start(&writer);
	if (error == 0)
		error = io->flush(io->arg);
	if (error == 0) {
		error = io->read(io->arg, offset, original, length);
		saved = error == 0;
	}
	if (error == 0 && image_test) {
		for (size_t i = 0; i < block; i++) {
			if (original[i] != 0) {
				error = EBUSY;
				break;
			}
		}
	}
	if (error == 0) {
		modified = true;
		if (image_test)
			error = storage_test_image(io, image, pattern);
		else {
			error = io->write(io->arg, offset, pattern, block);
			if (error == 0)
				error = io->flush(io->arg);
			if (error == 0)
				error = io->read(io->arg, offset, actual, block);
			if (error == 0 && memcmp(pattern, actual, block) != 0)
				error = EIO;
		}
	}

	if (saved && modified) {
		/* Restart the isolated queue after any failed transfer, so a
		 * transient error cannot prevent restoration of the test sector. */
		if (error != 0) {
			stop_error = storage_writer_stop(&writer);
			if (stop_error != 0)
				goto retain;
			restore_error = storage_writer_prepare(&writer, paddr, workspace, &s->disk);
			if (restore_error == 0) {
				restore_error = storage_writer_start(&writer);
				io = storage_writer_io(&writer);
			}
		} else {
			restore_error = 0;
		}
		if (restore_error == 0)
			restore_error = io->write(io->arg, offset, original, length);
		if (restore_error == 0)
			restore_error = io->flush(io->arg);
		if (restore_error == 0)
			restore_error = io->read(io->arg, offset, actual, length);
		if (restore_error == 0 && memcmp(original, actual, length) != 0)
			restore_error = EIO;
		if (error == 0)
			error = restore_error;
	}
	stop_error = storage_writer_stop(&writer);
	if (stop_error != 0)
		goto retain;
	stop_error = hibernate_pci_dma_fence(pci);
	if (stop_error != 0)
		goto retain;
resume:
	resume_error = hibernate_pci_dma_enable(pci);
	if (resume_error == 0)
		resume_error = DEVICE_RESUME(s->disk.device);
	if (resume_error != 0) {
		g_topology_lock();
		s->polled_failed = true;
		g_topology_unlock();
		if (error == 0)
			error = resume_error;
	}
unlock:
	bus_topo_unlock();
release:
	for (size_t i = 0; i < npages; i++)
		vm_page_free(pages + i);
	return (error);
retain:
	/*
	 * A device that failed to acknowledge reset may still DMA into
	 * the reserved pages. Keep them wired until reboot and fail the test.
	 */
	g_topology_lock();
	s->polled_failed = true;
	g_topology_unlock();
	(void)hibernate_pci_dma_fence(pci);
	device_printf(s->disk.device, "hibernation polled queue or DMA fence failed; workspace retained\n");
	bus_topo_unlock();
	return (stop_error);
}

static int
sysctl_hibernate_polled_test(SYSCTL_HANDLER_ARGS)
{
	struct hibernate_storage *s;
	int test = 0, error;

	error = sysctl_handle_int(oidp, &test, 0, req);
	if (error != 0 || req->newptr == NULL)
		return (error);
	if (test != 1 && test != 2)
		return (EINVAL);
	error = priv_check(req->td, PRIV_GEOM);
	if (error != 0)
		return (error);
	sx_xlock(&storage_sx);
	g_topology_lock();
	s = storage;
	if (transaction != NULL || !storage_writer_available(s)) {
		g_topology_unlock();
		sx_xunlock(&storage_sx);
		return (EOPNOTSUPP);
	}
	/* An orphan notification cannot free this descriptor mid-operation. */
	s->probing = true;
	g_topology_unlock();
	error = storage_polled_test(s, test == 2);
	g_topology_lock();
	s->probing = false;
	if (s->orphaned) {
		storage_destroy(s);
		if (error == 0)
			error = ENXIO;
	}
	g_topology_unlock();
	sx_xunlock(&storage_sx);
	return (error);
}
SYSCTL_PROC(_hw_hibernate, OID_AUTO, polled_test, CTLTYPE_INT | CTLFLAG_RW |
    CTLFLAG_MPSAFE, NULL, 0, sysctl_hibernate_polled_test, "I",
    "Write 1 to test a reserved sector or 2 to write, verify and restore a synthetic image");

bool
hibernate_storage_supported(void)
{
#if defined(DEV_PCI) && defined(EFIRT)
	/* The cold restoration path currently has a validated virtual chipset
	 * and storage transport. IOMMU-backed and physical DMA are still under
	 * development. The ACPI caller also checks the remapping tables. */
	return (hibernate_enable != 0 && vm_guest == VM_GUEST_KVM && efi_boot);
#else
	return (false);
#endif
}

#if defined(DEV_PCI) && defined(EFIRT)

#define HIBERNATE_SPARE_BYTES (128 * 1024 * 1024)
#define HIBERNATE_SCRATCH_BYTES (128 * 1024)
#define HIBERNATE_STACK_BYTES (16 * PAGE_SIZE)
#define HIBERNATE_EFI_ATTRIBUTES 7 /* NV | BOOTSERVICE | RUNTIME */

static MALLOC_DEFINE(M_HIBERNATE, "hibernate", "Software hibernation transaction");

static efi_guid_t hibernate_guid = { 0xcfee69ad, 0xa0de, 0x47a9,
	{ 0x93, 0xa8, 0xf6, 0x31, 0x06, 0xf8, 0xae, 0x99 } };
static efi_guid_t global_guid = { 0x8be4df61, 0x93ca, 0x11d2,
	{ 0xaa, 0x0d, 0x00, 0xe0, 0x98, 0x03, 0x2b, 0x8c } };
static uint16_t resume_name[] = u"HibernateResume";
static uint16_t secure_name[] = u"SecureBoot";

struct hibernate_transaction {
	struct hibernate_storage *storage;
	struct hibernate_image plan;
	struct hibernate_image *image;
	struct storage_writer writer;
	uint64_t workspace_pa;
	void *scratch;
	void *stack;
	device_t pci;
	bool armed;
	bool writer_active;
	bool capture_attempted;
};

static int
storage_arm(struct hibernate_transaction *tx)
{
	struct hibernate_resume_request request = {
	    .version = HIBERNATE_RESUME_TOPOLOGY_VERSION };
	uint32_t attributes;
	size_t size;
	uint8_t secure;
	int error;

	error = efi_rt_ok();
	if (error != 0)
		return (error);
	size = sizeof(secure);
	error = efi_var_get(secure_name, &global_guid, &attributes, &size, &secure);
	if (error != ENOENT && (error != 0 || size != sizeof(secure) || secure != 0))
		return (EAUTH);
	size = sizeof(request);
	error = efi_var_get(resume_name, &hibernate_guid, &attributes, &size, &request);
	if (error != ENOENT)
		return (error == 0 || error == EOVERFLOW ? EBUSY : error);
	memset(&request, 0, sizeof(request));
	request.version = HIBERNATE_RESUME_TOPOLOGY_VERSION;
	memcpy(request.partition_id, tx->storage->partition_id, sizeof(request.partition_id));
	arc4rand(request.transaction, HIBERNATE_PCI_NONCE_SIZE, 0);
	bus_topo_lock();
	error = hibernate_dma_fingerprint(request.transaction,
	    request.transaction + HIBERNATE_PCI_NONCE_SIZE);
	bus_topo_unlock();
	if (error != 0)
		return (error);
	memcpy(tx->image->transaction, request.transaction, sizeof(request.transaction));
	/* A request without a matching durable transaction commit is harmless. */
	tx->armed = true;
	return (efi_var_set(resume_name, &hibernate_guid, HIBERNATE_EFI_ATTRIBUTES,
	    sizeof(request), &request));
}

static int
storage_disarm(struct hibernate_transaction *tx)
{
	int error;

	if (!tx->armed)
		return (0);
	error = efi_var_set(resume_name, &hibernate_guid, 0, 0, NULL);
	if (error != 0 && error != ENOENT)
		return (error);
	tx->armed = false;
	return (0);
}

static void __dead2
storage_halt(const char *reason)
{
	printf("Hibernation: %s; system halted\n", reason);
	intr_disable();
	for (;;)
		ia32_pause();
}

static int
storage_reserve(struct hibernate_transaction *tx, uint64_t signature)
{
	size_t writer_size, image_size, need;
	uint8_t *base;
	int error;

	error = hibernate_image_reserve(&tx->plan, HIBERNATE_SPARE_BYTES, signature);
	if (error != 0)
		return (error);
	writer_size = storage_writer_size(&tx->storage->disk);
	image_size = round_page(sizeof(*tx->image));
	need = writer_size + image_size + HIBERNATE_SCRATCH_BYTES + HIBERNATE_STACK_BYTES;
	for (uint32_t i = 0; i < tx->plan.nchunks; i++) {
		const struct hibernate_chunk_desc *chunk = &tx->plan.chunks[i];

		if (chunk->page_count < atop(need))
			continue;
		tx->workspace_pa = chunk->phys_addr;
		base = (void *)PHYS_TO_DMAP(tx->workspace_pa);
		tx->image = (void *)(base + writer_size);
		*tx->image = tx->plan;
		tx->scratch = base + writer_size + image_size;
		tx->stack = (uint8_t *)tx->scratch + HIBERNATE_SCRATCH_BYTES;
		return (storage_writer_prepare(&tx->writer, tx->workspace_pa,
		    writer_size, &tx->storage->disk));
	}
	return (ENOMEM);
}

int
hibernate_storage_begin(uint64_t signature)
{
	struct hibernate_transaction *tx;
	struct hibernate_storage *s;
	uint8_t *commit;
	int error;

	if (!hibernate_storage_supported())
		return (EOPNOTSUPP);
	sx_xlock(&storage_sx);
	g_topology_lock();
	s = storage;
	if (transaction != NULL || !storage_writer_available(s)) {
		g_topology_unlock();
		sx_xunlock(&storage_sx);
		return (ENXIO);
	}
	s->probing = true;
	g_topology_unlock();
	tx = malloc(sizeof(*tx), M_HIBERNATE, M_WAITOK | M_ZERO);
	tx->storage = s;
	tx->pci = s->disk.pci;
	transaction = tx;
	/* Protect an existing image and any unrecognized data on the partition. */
	commit = g_read_data(s->consumer, 0, s->disk.sector_size, &error);
	if (commit != NULL) {
		for (size_t i = 0; i < s->disk.sector_size; i++) {
			if (commit[i] != 0) {
				error = EBUSY;
				break;
			}
		}
		g_free(commit);
	}
	if (error == 0)
		error = storage_reserve(tx, signature);
	if (error == 0)
		error = storage_arm(tx);
	sx_xunlock(&storage_sx);
	if (error != 0)
		(void)hibernate_storage_finish(false);
	return (error);
}

int
hibernate_storage_prepare(void)
{
	struct hibernate_transaction *tx = transaction;
	uint8_t fingerprint[HIBERNATE_PCI_FINGERPRINT_SIZE];
	int error;

	bus_topo_assert();
	if (tx == NULL || tx->storage->orphaned)
		return (ENXIO);
	if (!tx->capture_attempted) {
		error = hibernate_dma_fingerprint(tx->image->transaction, fingerprint);
		if (error != 0 || memcmp(fingerprint,
		    tx->image->transaction + HIBERNATE_PCI_NONCE_SIZE,
		    sizeof(fingerprint)) != 0)
			return (ENXIO);
	}
	/* PCI suspend may have put the transport in D3. Keep its normal
	 * driver suspended and restore only the registers needed for polled I/O. */
	error = pci_set_powerstate(tx->pci, PCI_POWERSTATE_D0);
	if (error == 0)
		error = pci_enable_io(tx->pci, SYS_RES_MEMORY);
	if (error == 0)
		error = hibernate_pci_dma_enable(tx->pci);
	if (error != 0)
		return (error);
	tx->writer_active = true;
	error = storage_writer_start(&tx->writer);
	if (error == 0) {
		const struct hibernate_image_io *io = storage_writer_io(&tx->writer);

		error = io->flush(io->arg);
	}
	return (error);
}

static int
storage_stop_writer(struct hibernate_transaction *tx)
{
	int error;

	error = storage_writer_stop(&tx->writer);
	if (hibernate_pci_dma_fence(tx->pci) != 0)
		storage_halt("polled DMA could not be fenced");
	tx->writer_active = false;
	if (error != 0)
		tx->storage->polled_failed = true;
	return (error);
}

int
hibernate_storage_capture(struct susppcb *saved)
{
	struct hibernate_transaction *tx = transaction;
	int error, stop_error;

	if (tx == NULL || !tx->writer_active)
		return (ENXIO);
	tx->capture_attempted = true;
	error = hibernate_image_capture_saved(storage_writer_io(&tx->writer),
	    tx->image, saved, tx->scratch, HIBERNATE_SCRATCH_BYTES,
	    tx->stack, HIBERNATE_STACK_BYTES);
	stop_error = storage_stop_writer(tx);
	return (error != 0 ? error : stop_error);
}

/* Revoke any partially or fully written commit after a failed poweroff. */
static int
storage_clear_commit(struct hibernate_transaction *tx)
{
	const struct hibernate_image_io *io;
	int error, stop_error;

	if (tx->storage->polled_failed || tx->storage->orphaned)
		return (EIO);
	error = storage_writer_prepare(&tx->writer, tx->workspace_pa,
	    storage_writer_size(&tx->storage->disk), &tx->storage->disk);
	if (error == 0)
		error = hibernate_storage_prepare();
	if (error == 0) {
		io = storage_writer_io(&tx->writer);
		memset(tx->scratch, 0, io->block_size);
		error = io->write(io->arg, 0, tx->scratch, io->block_size);
		if (error == 0)
			error = io->flush(io->arg);
		if (error == 0)
			error = io->read(io->arg, 0, tx->scratch, io->block_size);
		if (error == 0) {
			for (size_t i = 0; i < io->block_size; i++) {
				if (((uint8_t *)tx->scratch)[i] != 0) {
					error = EIO;
					break;
				}
			}
		}
	}
	if (tx->writer_active) {
		stop_error = storage_stop_writer(tx);
		if (error == 0)
			error = stop_error;
	}
	return (error);
}

int
hibernate_storage_finish(bool restored)
{
	struct hibernate_transaction *tx = transaction;
	struct hibernate_storage *s;
	int error = 0, clear_error = 0, disarm_error;

	if (tx == NULL)
		return (0);
	s = tx->storage;
	/* The restored spare pages contain EFI loader data. Only touch the
	 * captured descriptor and journal on that path. */
	if (!restored) {
		if (tx->writer_active)
			error = storage_stop_writer(tx);
		if (tx->capture_attempted)
			clear_error = storage_clear_commit(tx);
		disarm_error = storage_disarm(tx);
		if (disarm_error != 0 && clear_error != 0) {
			/* Never thaw a system whose committed image may still be armed. */
			storage_halt("resume request and image commit could not be revoked");
		}
		if (error == 0)
			error = clear_error != 0 ? clear_error : disarm_error;
	}
	if (restored || !s->polled_failed)
		hibernate_image_release(&tx->plan);
	sx_xlock(&storage_sx);
	g_topology_lock();
	transaction = NULL;
	s->probing = false;
	if (s->orphaned) {
		storage_destroy(s);
		if (error == 0)
			error = ENXIO;
	}
	g_topology_unlock();
	sx_xunlock(&storage_sx);
	free(tx, M_HIBERNATE);
	return (error);
}

#else
int
hibernate_storage_begin(uint64_t signature __unused)
{
	return (EOPNOTSUPP);
}

int
hibernate_storage_prepare(void)
{
	return (EOPNOTSUPP);
}

int
hibernate_storage_capture(struct susppcb *saved __unused)
{
	return (EOPNOTSUPP);
}

int
hibernate_storage_finish(bool restored __unused)
{
	return (0);
}
#endif
