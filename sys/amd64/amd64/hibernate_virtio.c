/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Minimal modern VirtIO block transport for software hibernation. All
 * mutable state (including the split ring, request header and bounce buffer)
 * resides in the reserved workspace. This avoids the normal busdma and
 * virtqueue state that the image must preserve.
 */
#include <sys/param.h>
#include <sys/bus.h>
#include <sys/systm.h>

#include <machine/atomic.h>
#include <machine/bus.h>
#include <machine/cpu.h>
#include <machine/vmparam.h>
#include <x86/clock.h>
#include <x86/x86_var.h>
#include <machine/cpufunc.h>
#include <machine/hibernate_virtio.h>

#include <vm/vm.h>
#include <vm/pmap.h>

#include <geom/geom_hibernate.h>
#include <dev/virtio/virtio_config.h>
#include <dev/virtio/virtio_ring.h>
#include <dev/virtio/block/virtio_blk.h>
#include <dev/virtio/pci/virtio_pci_modern_var.h>

#define HIB_VQ_SIZE	8
#define HIB_VQ_MAX_IO	(64 * 1024)
#define HIB_VQ_TIMEOUT	5
#define HIB_VQ_NO_VECTOR	0xffff

struct hibernate_virtio {
	struct hibernate_image_io io;
	struct g_hibernate_virtio transport;
	uint64_t physical;
	uint64_t partition_offset;
	uint64_t timeout;
	bus_size_t notify_offset;
	uint32_t max_io;
	uint16_t avail_index, used_index;
	bool started, failed;
	struct vring_desc desc[HIB_VQ_SIZE] __aligned(16);
	struct {
		uint16_t flags, idx, ring[HIB_VQ_SIZE];
	} avail __aligned(2);
	struct {
		uint16_t flags, idx;
		struct vring_used_elem ring[HIB_VQ_SIZE];
	} used __aligned(4);
	struct virtio_blk_outhdr header __aligned(16);
	uint8_t status;
	uint8_t data[HIB_VQ_MAX_IO] __aligned(PAGE_SIZE);
};

static uint8_t
status_read(struct hibernate_virtio *s)
{
	return (bus_read_1(&s->transport.common, VIRTIO_PCI_COMMON_STATUS));
}

static void
status_write(struct hibernate_virtio *s, uint8_t status)
{
	bus_write_1(&s->transport.common, VIRTIO_PCI_COMMON_STATUS, status);
}

static uint64_t
physical(struct hibernate_virtio *s, const void *p)
{
	return (s->physical + ((uintptr_t)p - (uintptr_t)s));
}

static void
common_write_address(struct hibernate_virtio *s, bus_size_t reg, uint64_t addr)
{
	bus_write_4(&s->transport.common, reg, (uint32_t)addr);
	bus_write_4(&s->transport.common, reg + 4, (uint32_t)(addr >> 32));
}

static uint64_t
read_features(struct hibernate_virtio *s)
{
	uint32_t lo, hi;

	bus_write_4(&s->transport.common, VIRTIO_PCI_COMMON_DFSELECT, 0);
	lo = bus_read_4(&s->transport.common, VIRTIO_PCI_COMMON_DF);
	bus_write_4(&s->transport.common, VIRTIO_PCI_COMMON_DFSELECT, 1);
	hi = bus_read_4(&s->transport.common, VIRTIO_PCI_COMMON_DF);
	return (lo | (uint64_t)hi << 32);
}

static int
reset(struct hibernate_virtio *s)
{
	uint64_t start = rdtsc_ordered();

	status_write(s, VIRTIO_CONFIG_STATUS_RESET);
	while (status_read(s) != VIRTIO_CONFIG_STATUS_RESET) {
		if (rdtsc_ordered() - start >= s->timeout)
			return (ETIMEDOUT);
		cpu_spinwait();
	}
	atomic_thread_fence_seq_cst();
	return (0);
}

static int
request(struct hibernate_virtio *s, uint32_t type, uint64_t offset,
    uint32_t length)
{
	uint64_t start;
	struct vring_used_elem *used;
	uint32_t status_desc, expected;

	if (!s->started || s->failed)
		return (EIO);
	if (status_read(s) != (VIRTIO_CONFIG_STATUS_ACK | VIRTIO_CONFIG_STATUS_DRIVER |
	    VIRTIO_CONFIG_S_FEATURES_OK | VIRTIO_CONFIG_STATUS_DRIVER_OK))
		goto fail;
	s->header = (struct virtio_blk_outhdr){
	    .type = type, .sector = offset / 512 };
	s->status = 0xff;
	s->desc[0] = (struct vring_desc){
	    .addr = physical(s, &s->header), .len = sizeof(s->header),
	    .flags = VRING_DESC_F_NEXT, .next = 1 };
	status_desc = length == 0 ? 1 : 2;
	if (length != 0) {
		s->desc[1] = (struct vring_desc){
		    .addr = physical(s, s->data), .len = length,
		    .flags = VRING_DESC_F_NEXT |
		    (type == VIRTIO_BLK_T_IN ? VRING_DESC_F_WRITE : 0), .next = 2 };
	}
	s->desc[status_desc] = (struct vring_desc){
	    .addr = physical(s, &s->status), .len = 1, .flags = VRING_DESC_F_WRITE };
	s->avail.ring[s->avail_index % HIB_VQ_SIZE] = 0;
	atomic_store_rel_16(&s->avail.idx, ++s->avail_index);
	atomic_thread_fence_seq_cst();
	bus_write_2(&s->transport.notify, s->notify_offset, 0);
	start = rdtsc_ordered();
	while (atomic_load_acq_16(&s->used.idx) == s->used_index) {
		if (rdtsc_ordered() - start >= s->timeout) {
			s->failed = true;
			return (ETIMEDOUT);
		}
		cpu_spinwait();
	}
	if (s->used.idx != (uint16_t)(s->used_index + 1))
		goto fail;
	used = &s->used.ring[s->used_index++ % HIB_VQ_SIZE];
	expected = 1 + (type == VIRTIO_BLK_T_IN ? length : 0);
	if (used->id != 0 || used->len != expected || s->status != VIRTIO_BLK_S_OK)
		goto fail;
	return (0);
fail:
	s->failed = true;
	return (EIO);
}

static int
transfer(struct hibernate_virtio *s, uint32_t type, uint64_t offset,
    void *buffer, size_t length)
{
	uint8_t *p = buffer;
	uint32_t n;
	int error;

	if (!s->started || s->failed)
		return (EIO);
	if (offset > s->io.size || length > s->io.size - offset ||
	    offset % s->io.block_size != 0 || length % s->io.block_size != 0 ||
	    (buffer == NULL && length != 0))
		return (EINVAL);
	while (length != 0) {
		n = MIN(length, s->max_io);
		if (type == VIRTIO_BLK_T_OUT)
			memcpy(s->data, p, n);
		error = request(s, type, s->partition_offset + offset, n);
		if (error != 0)
			return (error);
		if (type == VIRTIO_BLK_T_IN)
			memcpy(p, s->data, n);
		offset += n;
		p += n;
		length -= n;
	}
	return (0);
}

static int
io_read(void *arg, uint64_t offset, void *buffer, size_t length)
{
	struct hibernate_virtio *s = arg;
	uint8_t *out = buffer;
	uint32_t block = s->io.block_size, within, n;
	int error;

	if (!s->started || s->failed)
		return (EIO);
	if (offset > s->io.size || length > s->io.size - offset ||
	    (buffer == NULL && length != 0))
		return (EINVAL);
	/* Image verification reads individual ELF headers and the commit
	 * record. Translate those byte ranges without exposing partial
	 * sectors or allocating a second DMA buffer. */
	while (length != 0) {
		within = offset % block;
		if (within == 0 && length >= block) {
			n = MIN(rounddown(length, block), s->max_io);
			error = transfer(s, VIRTIO_BLK_T_IN, offset, out, n);
		} else {
			n = MIN(length, block - within);
			error = request(s, VIRTIO_BLK_T_IN,
			    s->partition_offset + offset - within, block);
			if (error == 0)
				memcpy(out, s->data + within, n);
		}
		if (error != 0)
			return (error);
		offset += n;
		out += n;
		length -= n;
	}
	return (0);
}

static int
io_write(void *arg, uint64_t offset, const void *buffer, size_t length)
{
	return (transfer(arg, VIRTIO_BLK_T_OUT, offset, __DECONST(void *, buffer), length));
}

static int
io_flush(void *arg)
{
	return (request(arg, VIRTIO_BLK_T_FLUSH, 0, 0));
}

size_t
hibernate_virtio_workspace_size(void)
{
	return (round_page(sizeof(struct hibernate_virtio)));
}

int
hibernate_virtio_prepare(struct hibernate_virtio **result, uint64_t paddr,
    size_t bytes, const struct g_hibernate_disk *disk)
{
	struct hibernate_virtio *s;
	size_t required = hibernate_virtio_workspace_size();

	if (result == NULL || disk == NULL || disk->type != G_HIBERNATE_DISK_VIRTIO_PCI ||
	    paddr == 0 || paddr % PAGE_SIZE != 0 || bytes < required ||
	    paddr >= (UINT64_C(1) << 32) || required > (UINT64_C(1) << 32) - paddr ||
	    tsc_freq == 0 || tsc_freq > UINT64_MAX / HIB_VQ_TIMEOUT ||
	    disk->sector_size < 512 || disk->sector_size > PAGE_SIZE ||
	    !powerof2(disk->sector_size) || disk->length == 0 ||
	    disk->offset % disk->sector_size != 0 || disk->length % disk->sector_size != 0 ||
	    disk->offset > UINT64_MAX - disk->length)
		return (EINVAL);
	s = (void *)PHYS_TO_DMAP(paddr);
	memset(s, 0, sizeof(*s));
	s->physical = paddr;
	s->partition_offset = disk->offset;
	s->timeout = tsc_freq * HIB_VQ_TIMEOUT;
	s->transport = disk->virtio;
	s->io = (struct hibernate_image_io){
	    .arg = s, .size = disk->length, .block_size = disk->sector_size,
	    .read = io_read, .write = io_write, .flush = io_flush };
	*result = s;
	return (0);
}

int
hibernate_virtio_start(struct hibernate_virtio *s)
{
	struct resource_map *common = &s->transport.common;
	struct resource_map *config = &s->transport.config;
	uint64_t features, capacity, notify;
	uint32_t max_io, block_size;
	uint8_t generation, status;
	int error;

	/* The normal block driver has already reset the device. */
	if (status_read(s) != 0)
		return (EBUSY);
	status = VIRTIO_CONFIG_STATUS_ACK | VIRTIO_CONFIG_STATUS_DRIVER;
	status_write(s, status);
	features = read_features(s);
	if ((features & (VIRTIO_F_VERSION_1 | VIRTIO_BLK_F_FLUSH)) !=
	    (VIRTIO_F_VERSION_1 | VIRTIO_BLK_F_FLUSH) ||
	    (features & (VIRTIO_F_IOMMU_PLATFORM | VIRTIO_BLK_F_RO)) != 0) {
		error = EOPNOTSUPP;
		goto fail;
	}
	features &= VIRTIO_F_VERSION_1 | VIRTIO_BLK_F_FLUSH | VIRTIO_BLK_F_SIZE_MAX |
	    VIRTIO_BLK_F_SEG_MAX | VIRTIO_BLK_F_BLK_SIZE;
	bus_write_4(common, VIRTIO_PCI_COMMON_GFSELECT, 0);
	bus_write_4(common, VIRTIO_PCI_COMMON_GF, (uint32_t)features);
	bus_write_4(common, VIRTIO_PCI_COMMON_GFSELECT, 1);
	bus_write_4(common, VIRTIO_PCI_COMMON_GF, (uint32_t)(features >> 32));
	status |= VIRTIO_CONFIG_S_FEATURES_OK;
	status_write(s, status);
	if (status_read(s) != status) {
		error = EOPNOTSUPP;
		goto fail;
	}

	/* Read a consistent capacity and optional transfer constraints. */
	generation = bus_read_1(common, VIRTIO_PCI_COMMON_CFGGENERATION);
	capacity = bus_read_4(config, 0) | (uint64_t)bus_read_4(config, 4) << 32;
	max_io = HIB_VQ_MAX_IO;
	block_size = 512;
	if ((features & VIRTIO_BLK_F_SIZE_MAX) != 0) {
		if (config->r_size < 12) {
			error = EIO;
			goto fail;
		}
		uint32_t size_max = bus_read_4(config, 8);
		if (size_max != 0)
			max_io = MIN(max_io, size_max);
	}
	if ((features & VIRTIO_BLK_F_SEG_MAX) != 0 &&
	    (config->r_size < 16 || bus_read_4(config, 12) == 0)) {
		error = EOPNOTSUPP;
		goto fail;
	}
	if ((features & VIRTIO_BLK_F_BLK_SIZE) != 0) {
		if (config->r_size < 24) {
			error = EIO;
			goto fail;
		}
		block_size = bus_read_4(config, 20);
	}
	if (generation != bus_read_1(common, VIRTIO_PCI_COMMON_CFGGENERATION) ||
	    capacity < (s->partition_offset + s->io.size) / 512 ||
	    block_size != s->io.block_size || max_io < block_size) {
		error = EIO;
		goto fail;
	}
	s->max_io = rounddown(max_io, block_size);
	bus_write_2(common, VIRTIO_PCI_COMMON_MSIX, HIB_VQ_NO_VECTOR);
	bus_write_2(common, VIRTIO_PCI_COMMON_Q_SELECT, 0);
	if (bus_read_2(common, VIRTIO_PCI_COMMON_Q_SIZE) < HIB_VQ_SIZE ||
	    bus_read_2(common, VIRTIO_PCI_COMMON_Q_ENABLE) != 0 ||
	    bus_read_2(common, VIRTIO_PCI_COMMON_NUMQ) == 0) {
		error = EOPNOTSUPP;
		goto fail;
	}
	notify = (uint64_t)bus_read_2(common, VIRTIO_PCI_COMMON_Q_NOFF) *
	    s->transport.notify_multiplier;
	if (notify > s->transport.notify.r_size ||
	    s->transport.notify.r_size - notify < 2 || notify % 2 != 0) {
		error = EIO;
		goto fail;
	}
	s->notify_offset = notify;
	s->avail.flags = VRING_AVAIL_F_NO_INTERRUPT;
	bus_write_2(common, VIRTIO_PCI_COMMON_Q_SIZE, HIB_VQ_SIZE);
	bus_write_2(common, VIRTIO_PCI_COMMON_Q_MSIX, HIB_VQ_NO_VECTOR);
	common_write_address(s, VIRTIO_PCI_COMMON_Q_DESCLO, physical(s, s->desc));
	common_write_address(s, VIRTIO_PCI_COMMON_Q_AVAILLO, physical(s, &s->avail));
	common_write_address(s, VIRTIO_PCI_COMMON_Q_USEDLO, physical(s, &s->used));
	atomic_thread_fence_seq_cst();
	bus_write_2(common, VIRTIO_PCI_COMMON_Q_ENABLE, 1);
	status |= VIRTIO_CONFIG_STATUS_DRIVER_OK;
	status_write(s, status);
	if (status_read(s) != status) {
		error = EIO;
		goto fail;
	}
	s->started = true;
	return (0);
fail:
	s->failed = true;
	return (error);
}

const struct hibernate_image_io *
hibernate_virtio_io(struct hibernate_virtio *s)
{
	return (&s->io);
}

int
hibernate_virtio_stop(struct hibernate_virtio *s)
{
	s->started = false;
	return (reset(s));
}
