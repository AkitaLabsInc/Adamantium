/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Modern VirtIO GPU, 2D resource transfers and a local shared scanout.
 */

#include <sys/param.h>
#include <sys/mman.h>
#include <sys/queue.h>
#include <sys/uio.h>

#include <dev/virtio/gpu/virtio_gpu.h>
#include <dev/virtio/pci/virtio_pci_modern_var.h>
#include <dev/virtio/virtio_ids.h>
#include <dev/vmm/vmm_mem.h>

#include <err.h>
#include <errno.h>
#include <libutil.h>
#include <pthread.h>
#include <pthread_np.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sysexits.h>
#include <time.h>
#include <vmmapi.h>

#include "bhyverun.h"
#include "config.h"
#include "config_schema.h"
#include "display_mem.h"
#include "gpu_renderer.h"
#include "iov.h"
#include "pci_emul.h"
#include "pci_virtio_gpu.h"
#include "virtio.h"
#include "vmframe.h"

#if BYTE_ORDER != LITTLE_ENDIAN
#error "VirtIO GPU shared scanout requires a little-endian host"
#endif

#define GPU_CONTROLQ		0
#define GPU_CURSORQ		1
#define GPU_NQUEUES		2
#define GPU_CONTROL_RING	256
#define GPU_CURSOR_RING		64
#define GPU_BATCH		16
#define GPU_MAX_IOVS		512
#define GPU_MAX_RESOURCES	256
#define GPU_MAX_RESOURCE_DIM	16384
#define GPU_MAX_BACKING_ENTRIES	262144
#define GPU_RESOURCE_DEFAULT	(256 * 1024 * 1024UL)
#define GPU_RESOURCE_MIN	(16 * 1024 * 1024UL)
#define GPU_RESOURCE_MAX	(1024 * 1024 * 1024UL)
#define GPU_SCANOUT_DEFAULT	(64 * 1024 * 1024UL)
#define GPU_CURSOR_DIM		64
#define GPU_HOST_VISIBLE_BAR	4
#define GPU_HOST_VISIBLE_DEFAULT (4ULL * 1024 * 1024 * 1024)
#define GPU_HOST_VISIBLE_MIN	(64 * 1024 * 1024UL)
#define NS_PER_SECOND		UINT64_C(1000000000)
#define GPU_FENCE_POLL_NS	UINT64_C(250000)
#define GPU_RENDER_WATCH_NS	UINT64_C(20000000)

static const struct config_option gpu_config_options[] = {
	{ "size", CONFIG_OPTION_STRING },
	{ "resource_memory", CONFIG_OPTION_STRING },
	{ "viewer", CONFIG_OPTION_BOOL },
	{ "damage", CONFIG_OPTION_BOOL },
	{ "width", CONFIG_OPTION_INTEGER },
	{ "height", CONFIG_OPTION_INTEGER },
	{ "fps", CONFIG_OPTION_INTEGER },
	{ "renderer", CONFIG_OPTION_STRING },
	{ "rendernode", CONFIG_OPTION_STRING },
	{ "host_visible", CONFIG_OPTION_STRING },
};
static const struct config_option_set gpu_config_option_set = {
	.prefix = "pci.B.S.F.",
	.options = gpu_config_options,
	.count = nitems(gpu_config_options),
};
CONFIG_OPTION_SET(gpu_config_option_set);

static struct {
	size_t region_size;
	size_t resource_size;
	size_t image_size;
	size_t host_visible;
	uint32_t width;
	uint32_t height;
	unsigned int fps;
	bool viewer;
	bool damage;
	bool virgl;
	const char *rendernode;
	int stagefd;
	void *stage;
	void *region;
	uint8_t *pool;
} gpu_options;

struct gpu_allocation {
	size_t offset;
	size_t size;
	TAILQ_ENTRY(gpu_allocation) link;
};
TAILQ_HEAD(gpu_allocations, gpu_allocation);

struct gpu_resource {
	uint32_t id;
	uint32_t width;
	uint32_t height;
	uint32_t format;
	struct gpu_allocation pixels;
	struct gpu_allocation backing;
	unsigned int nr_entries;
	size_t backing_size;
};

struct gpu_iov_cursor {
	const struct iovec *iov;
	size_t count;
	size_t index;
	size_t offset;
};

struct gpu_pending_fence {
	uint64_t token;
	uint16_t idx;
	uint32_t used;
};

struct pci_gpu_softc {
	struct virtio_softc vs;
	struct gpu_renderer *renderer;
	struct vqueue_info queues[GPU_NQUEUES];
	pthread_mutex_t mtx;
	pthread_cond_t cv;
	unsigned int pending;
	struct gpu_pending_fence fences[GPU_RENDER_MAX_PENDING];
	unsigned int nfences;
	struct gpu_allocations allocations;
	struct gpu_resource resources[GPU_MAX_RESOURCES];
	struct gpu_resource *scanout;
	struct virtio_gpu_rect visible;
	uint8_t *image;
	uint32_t image_width;
	uint32_t image_height;
	struct vmframe_writer writer;
	/* Each alternating slot can be missing different committed pixels. */
	struct virtio_gpu_rect damage[2];
	uint64_t next_frame;
	uint64_t frame_interval;
	bool dirty;
	bool cursor_visible;
	uint32_t cursor_x;
	uint32_t cursor_y;
	uint32_t hot_x;
	uint32_t hot_y;
	uint8_t cursor[GPU_CURSOR_DIM * GPU_CURSOR_DIM * 4];
};

static size_t
parse_size(const nvlist_t *nvl, const char *name, size_t fallback,
    size_t minimum, size_t maximum)
{
	const char *value = get_config_value_node(nvl, name);
	uint64_t size;

	if (value == NULL)
		return (fallback);
	if (expand_number(value, &size) != 0 || size < minimum || size > maximum ||
	    (size & 4095) != 0)
		errx(EX_USAGE, "virtio-gpu: invalid %s", name);
	return (size);
}

static unsigned int
parse_number(const nvlist_t *nvl, const char *name, unsigned int fallback,
    unsigned int maximum)
{
	const char *value = get_config_value_node(nvl, name), *error;
	long long number;

	if (value == NULL)
		return (fallback);
	number = strtonum(value, 1, maximum, &error);
	if (error != NULL)
		errx(EX_USAGE, "virtio-gpu: invalid %s", name);
	return (number);
}

/* All scanout and resource storage is included in host memory admission. */
size_t
pci_virtio_gpu_configure(void)
{
	char path[sizeof("pci.XXX.XX.X")];
	const char *device, *renderer;
	nvlist_t *nvl;
	int bus, slot, func;

	memset(&gpu_options, 0, sizeof(gpu_options));
	for (bus = 0; bus <= PCI_BUSMAX; bus++) {
		snprintf(path, sizeof(path), "pci.%d", bus);
		if (find_config_node(path) == NULL)
			continue;
		for (slot = 0; slot <= PCI_SLOTMAX; slot++) {
			for (func = 0; func <= PCI_FUNCMAX; func++) {
				snprintf(path, sizeof(path), "pci.%d.%d.%d", bus, slot, func);
				nvl = find_config_node(path);
				if (nvl == NULL)
					continue;
				device = get_config_value_node(nvl, "device");
				if (device == NULL || strcmp(device, "virtio-gpu") != 0)
					continue;
				if (gpu_options.region_size != 0)
					errx(EX_USAGE, "Only one virtio-gpu device is supported");
				gpu_options.region_size = parse_size(nvl, "size",
				    GPU_SCANOUT_DEFAULT, VMFRAME_MIN_SIZE, VMFRAME_MAX_SIZE);
				if (!powerof2(gpu_options.region_size))
					errx(EX_USAGE, "virtio-gpu: size must be a power of two");
				gpu_options.width = parse_number(nvl, "width", 1920,
				    VMFRAME_MAX_WIDTH);
				gpu_options.height = parse_number(nvl, "height", 1080,
				    VMFRAME_MAX_HEIGHT);
				gpu_options.fps = parse_number(nvl, "fps", 120, 240);
				gpu_options.viewer = get_config_bool_node_default(nvl,
				    "viewer", false);
				gpu_options.damage = get_config_bool_node_default(nvl,
				    "damage", false);
				renderer = get_config_value_node(nvl, "renderer");
				if (renderer != NULL) {
					if (strcmp(renderer, "venus") == 0) {
						gpu_options.virgl = true;
						gpu_options.host_visible = parse_size(nvl, "host_visible",
						    GPU_HOST_VISIBLE_DEFAULT, GPU_HOST_VISIBLE_MIN, GPU_RENDER_MAX_MEMORY);
						if (!powerof2(gpu_options.host_visible))
							errx(EX_USAGE, "virtio-gpu: host_visible must be a power of two");
					} else if (strcmp(renderer, "virgl") == 0)
						gpu_options.virgl = true;
					else if (strcmp(renderer, "2d") != 0)
						errx(EX_USAGE, "virtio-gpu: renderer must be 2d, virgl or venus");
				}
				if (gpu_options.host_visible == 0 && get_config_value_node(nvl, "host_visible") != NULL)
					errx(EX_USAGE, "virtio-gpu: host_visible requires renderer=venus");
				gpu_options.resource_size = parse_size(nvl, "resource_memory",
				    gpu_options.host_visible != 0 ? 2ULL * 1024 * 1024 * 1024 : GPU_RESOURCE_DEFAULT,
				    GPU_RESOURCE_MIN, gpu_options.host_visible != 0 ? GPU_RENDER_MAX_MEMORY : GPU_RESOURCE_MAX);
				gpu_options.rendernode = get_config_value_node(nvl, "rendernode");
				if (gpu_options.rendernode == NULL)
					gpu_options.rendernode = "/dev/dri/renderD128";
				if (gpu_options.virgl && gpu_options.rendernode[0] != '/')
					errx(EX_USAGE, "virtio-gpu: rendernode must be an absolute path");
				gpu_options.image_size = MIN(gpu_options.region_size / 2,
				    VMFRAME_MAX_WIDTH * VMFRAME_MAX_HEIGHT * 4UL);
				if (vmframe_capacity(gpu_options.region_size, gpu_options.width,
				    gpu_options.height) == 0 || gpu_options.resource_size <
				    (size_t)gpu_options.width * gpu_options.height * 4)
					errx(EX_USAGE, "virtio-gpu: preferred mode exceeds memory capacity");
			}
		}
	}
	return (gpu_options.region_size + gpu_options.resource_size +
	    (gpu_options.virgl ? GPU_RENDER_STAGE_SIZE : gpu_options.image_size));
}

int
pci_virtio_gpu_reserve(struct vmctx *ctx)
{
	size_t size;

	if (gpu_options.region_size == 0)
		return (0);
	gpu_options.region = vm_create_devmem(ctx, VM_GPU_SCANOUT, "gpu",
	    gpu_options.region_size);
	if (gpu_options.region == MAP_FAILED)
		return (-1);
	memset(gpu_options.region, 0, gpu_options.region_size);
	if (gpu_options.virgl) {
		if (gpu_renderer_reserve(&gpu_options.stagefd, &gpu_options.stage) != 0)
			return (-1);
		if (gpu_options.viewer)
			return (display_mem_viewer_access(ctx, "gpu"));
		return (0);
	}
	/* MAP_SHARED avoids a second resource pool after monitor-mode fork. */
	size = gpu_options.resource_size + gpu_options.image_size;
	gpu_options.pool = mmap(NULL, size, PROT_READ | PROT_WRITE,
	    MAP_ANON | MAP_SHARED | MAP_NOCORE, -1, 0);
	if (gpu_options.pool == MAP_FAILED)
		return (-1);
	memset(gpu_options.pool, 0, size);
	if (gpu_options.viewer)
		return (display_mem_viewer_access(ctx, "gpu"));
	return (0);
}

/*
 * Pixels and backing-vector metadata share a bounded, preallocated pool.
 * First-fit allocation keeps the list ordered by address and allows adjacent
 * holes to merge without allocating allocator metadata in the command path.
 */
static void *
gpu_alloc(struct pci_gpu_softc *sc, struct gpu_allocation *alloc, size_t size)
{
	struct gpu_allocation *it;
	size_t offset = 0;

	size = roundup2(size, 16);
	TAILQ_FOREACH(it, &sc->allocations, link) {
		if (size <= it->offset - offset)
			break;
		offset = it->offset + it->size;
	}
	if (size == 0 || size > gpu_options.resource_size - offset)
		return (NULL);
	alloc->size = size;
	alloc->offset = offset;
	if (it != NULL)
		TAILQ_INSERT_BEFORE(it, alloc, link);
	else
		TAILQ_INSERT_TAIL(&sc->allocations, alloc, link);
	return (gpu_options.pool + offset);
}

static void
gpu_free(struct pci_gpu_softc *sc, struct gpu_allocation *alloc)
{
	if (alloc->size != 0) {
		TAILQ_REMOVE(&sc->allocations, alloc, link);
		alloc->size = 0;
	}
}

static struct gpu_resource *
gpu_find(struct pci_gpu_softc *sc, uint32_t id)
{
	unsigned int i;

	if (id == 0)
		return (NULL);
	for (i = 0; i < nitems(sc->resources); i++) {
		if (sc->resources[i].id == id)
			return (&sc->resources[i]);
	}
	return (NULL);
}

/* Return RGB byte offsets, and an alpha offset of -1 for opaque formats. */
static bool
gpu_format(uint32_t format, int *r, int *g, int *b, int *a)
{
	switch (format) {
	case VIRTIO_GPU_FORMAT_B8G8R8A8_UNORM:
	case VIRTIO_GPU_FORMAT_B8G8R8X8_UNORM:
		*b = 0; *g = 1; *r = 2;
		*a = format == VIRTIO_GPU_FORMAT_B8G8R8A8_UNORM ? 3 : -1;
		break;
	case VIRTIO_GPU_FORMAT_R8G8B8A8_UNORM:
	case VIRTIO_GPU_FORMAT_R8G8B8X8_UNORM:
		*r = 0; *g = 1; *b = 2;
		*a = format == VIRTIO_GPU_FORMAT_R8G8B8A8_UNORM ? 3 : -1;
		break;
	case VIRTIO_GPU_FORMAT_A8R8G8B8_UNORM:
	case VIRTIO_GPU_FORMAT_X8R8G8B8_UNORM:
		*r = 1; *g = 2; *b = 3;
		*a = format == VIRTIO_GPU_FORMAT_A8R8G8B8_UNORM ? 0 : -1;
		break;
	case VIRTIO_GPU_FORMAT_A8B8G8R8_UNORM:
	case VIRTIO_GPU_FORMAT_X8B8G8R8_UNORM:
		*b = 1; *g = 2; *r = 3;
		*a = format == VIRTIO_GPU_FORMAT_A8B8G8R8_UNORM ? 0 : -1;
		break;
	default:
		return (false);
	}
	return (true);
}

static uint32_t
gpu_create(struct pci_gpu_softc *sc, const struct virtio_gpu_resource_create_2d *cmd)
{
	struct gpu_resource *res = NULL;
	void *pixels;
	size_t size;
	unsigned int i;
	int r, g, b, a;

	if (cmd->resource_id == 0 || gpu_find(sc, cmd->resource_id) != NULL)
		return (VIRTIO_GPU_RESP_ERR_INVALID_RESOURCE_ID);
	if (cmd->width == 0 || cmd->width > GPU_MAX_RESOURCE_DIM ||
	    cmd->height == 0 || cmd->height > GPU_MAX_RESOURCE_DIM ||
	    !gpu_format(cmd->format, &r, &g, &b, &a))
		return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	for (i = 0; i < nitems(sc->resources); i++) {
		if (sc->resources[i].id == 0) {
			res = &sc->resources[i];
			break;
		}
	}
	if (res == NULL)
		return (VIRTIO_GPU_RESP_ERR_OUT_OF_MEMORY);
	size = (size_t)cmd->width * cmd->height * 4;
	pixels = gpu_alloc(sc, &res->pixels, size);
	if (pixels == NULL)
		return (VIRTIO_GPU_RESP_ERR_OUT_OF_MEMORY);
	memset(pixels, 0, size);
	res->id = cmd->resource_id;
	res->width = cmd->width;
	res->height = cmd->height;
	res->format = cmd->format;
	return (VIRTIO_GPU_RESP_OK_NODATA);
}

/* Read or skip bytes from discontiguous descriptors in one forward pass. */
static bool
gpu_iov_read(struct gpu_iov_cursor *cursor, void *out, size_t bytes)
{
	const struct iovec *iov;
	size_t length;

	while (bytes != 0 && cursor->index < cursor->count) {
		iov = &cursor->iov[cursor->index];
		length = MIN(bytes, iov->iov_len - cursor->offset);
		if (out != NULL && length != 0) {
			memcpy(out, (const uint8_t *)iov->iov_base + cursor->offset,
			    length);
			out = (uint8_t *)out + length;
		}
		bytes -= length;
		cursor->offset += length;
		if (cursor->offset == iov->iov_len) {
			cursor->index++;
			cursor->offset = 0;
		}
	}
	return (bytes == 0);
}

static uint32_t
gpu_attach(struct pci_gpu_softc *sc, const struct virtio_gpu_resource_attach_backing *cmd,
    const struct iovec *iov, size_t count)
{
	struct gpu_iov_cursor cursor = { .iov = iov, .count = count };
	struct virtio_gpu_mem_entry entry;
	struct gpu_resource *res;
	struct iovec *backing;
	size_t bytes = 0;
	unsigned int i;

	res = gpu_find(sc, cmd->resource_id);
	if (res == NULL)
		return (VIRTIO_GPU_RESP_ERR_INVALID_RESOURCE_ID);
	if (res->nr_entries != 0 || cmd->nr_entries == 0 ||
	    cmd->nr_entries > GPU_MAX_BACKING_ENTRIES ||
	    !check_iov_len(iov, count, sizeof(*cmd) +
	    (size_t)cmd->nr_entries * sizeof(entry)))
		return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	backing = gpu_alloc(sc, &res->backing,
	    (size_t)cmd->nr_entries * sizeof(*backing));
	if (backing == NULL)
		return (VIRTIO_GPU_RESP_ERR_OUT_OF_MEMORY);
	(void)gpu_iov_read(&cursor, NULL, sizeof(*cmd));
	for (i = 0; i < cmd->nr_entries; i++) {
		if (!gpu_iov_read(&cursor, &entry, sizeof(entry)) || entry.length == 0 ||
		    entry.length > SIZE_MAX - bytes)
			goto invalid;
		backing[i].iov_base = paddr_guest2host(sc->vs.vs_pi->pi_vmctx,
		    entry.addr, entry.length);
		if (backing[i].iov_base == NULL)
			goto invalid;
		backing[i].iov_len = entry.length;
		bytes += entry.length;
	}
	if (bytes < (size_t)res->width * res->height * 4)
		goto invalid;
	res->backing_size = bytes;
	res->nr_entries = cmd->nr_entries;
	return (VIRTIO_GPU_RESP_OK_NODATA);
invalid:
	gpu_free(sc, &res->backing);
	return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
}

static void
gpu_detach(struct pci_gpu_softc *sc, struct gpu_resource *res)
{
	gpu_free(sc, &res->backing);
	res->nr_entries = 0;
	res->backing_size = 0;
}

static bool
gpu_rect_valid(const struct gpu_resource *res, const struct virtio_gpu_rect *r)
{
	return (r->width != 0 && r->height != 0 && r->x <= res->width &&
	    r->width <= res->width - r->x && r->y <= res->height &&
	    r->height <= res->height - r->y);
}

static uint32_t
gpu_transfer(struct pci_gpu_softc *sc, const struct virtio_gpu_transfer_to_host_2d *cmd)
{
	struct gpu_iov_cursor cursor = {0};
	struct gpu_resource *res;
	const struct virtio_gpu_rect *r = &cmd->r;
	uint8_t *dst;
	size_t stride, row, extent;
	uint32_t y;

	res = gpu_find(sc, cmd->resource_id);
	if (res == NULL)
		return (VIRTIO_GPU_RESP_ERR_INVALID_RESOURCE_ID);
	if (res->nr_entries == 0 || !gpu_rect_valid(res, r))
		return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	stride = (size_t)res->width * 4;
	row = (size_t)r->width * 4;
	extent = (size_t)(r->height - 1) * stride + row;
	if (cmd->offset > res->backing_size || extent > res->backing_size - cmd->offset)
		return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	cursor.iov = (const struct iovec *)(gpu_options.pool + res->backing.offset);
	cursor.count = res->nr_entries;
	if (!gpu_iov_read(&cursor, NULL, cmd->offset))
		return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	dst = gpu_options.pool + res->pixels.offset + r->y * stride + r->x * 4UL;
	if (row == stride) {
		if (!gpu_iov_read(&cursor, dst, extent))
			return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	} else {
		for (y = 0; y < r->height; y++) {
			if (!gpu_iov_read(&cursor, dst + y * stride, row) ||
			    (y + 1 < r->height && !gpu_iov_read(&cursor, NULL, stride - row)))
				return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
		}
	}
	return (VIRTIO_GPU_RESP_OK_NODATA);
}

/* All coordinates here are clipped to the current scanout, relative to it. */
static void
gpu_damage(struct virtio_gpu_rect *d, uint32_t x, uint32_t y,
    uint32_t width, uint32_t height)
{
	uint32_t right, bottom;

	right = x + width;
	bottom = y + height;
	if (d->width != 0) {
		right = MAX(right, d->x + d->width);
		bottom = MAX(bottom, d->y + d->height);
		x = MIN(x, d->x);
		y = MIN(y, d->y);
	}
	d->x = x;
	d->y = y;
	d->width = right - x;
	d->height = bottom - y;
}

/* Copy only the committed rectangle, keeping unflushed pixels off screen. */
static void
gpu_scanout_copy(struct pci_gpu_softc *sc, const struct virtio_gpu_rect *r)
{
	const struct gpu_resource *res = sc->scanout;
	const uint8_t *source, *src;
	uint8_t *target, *dst;
	size_t src_stride = (size_t)res->width * 4;
	size_t dst_stride = (size_t)sc->image_width * 4;
	uint32_t x, y;
	int red, green, blue, alpha;

	if (!gpu_format(res->format, &red, &green, &blue, &alpha))
		return;
	source = gpu_options.pool + res->pixels.offset + r->y * src_stride + r->x * 4UL;
	target = sc->image + (r->y - sc->visible.y) * dst_stride +
	    (r->x - sc->visible.x) * 4UL;
	for (y = 0; y < r->height; y++) {
		src = source + y * src_stride;
		dst = target + y * dst_stride;
		if (blue == 0 && green == 1 && red == 2) {
			for (x = 0; x < r->width; x++)
				((uint32_t *)dst)[x] = ((const uint32_t *)src)[x] | 0xff000000U;
		} else {
			for (x = 0; x < r->width; x++) {
				dst[x * 4] = src[x * 4 + blue];
				dst[x * 4 + 1] = src[x * 4 + green];
				dst[x * 4 + 2] = src[x * 4 + red];
				dst[x * 4 + 3] = 255;
			}
		}
	}
	if (gpu_options.damage) {
		for (size_t i = 0; i < nitems(sc->damage); i++)
			gpu_damage(&sc->damage[i], r->x - sc->visible.x,
			    r->y - sc->visible.y, r->width, r->height);
	}
	sc->dirty = true;
}

static void
gpu_disable_scanout(struct pci_gpu_softc *sc)
{
	sc->scanout = NULL;
	sc->image_width = sc->image_height = 0;
	sc->dirty = false;
	vmframe_writer_clear(&sc->writer);
}

static uint32_t
gpu_set_scanout(struct pci_gpu_softc *sc, const struct virtio_gpu_set_scanout *cmd)
{
	struct gpu_resource *res;

	if (cmd->scanout_id != 0)
		return (VIRTIO_GPU_RESP_ERR_INVALID_SCANOUT_ID);
	if (cmd->resource_id == 0) {
		gpu_disable_scanout(sc);
		return (VIRTIO_GPU_RESP_OK_NODATA);
	}
	res = gpu_find(sc, cmd->resource_id);
	if (res == NULL)
		return (VIRTIO_GPU_RESP_ERR_INVALID_RESOURCE_ID);
	if (!gpu_rect_valid(res, &cmd->r) || vmframe_capacity(gpu_options.region_size,
	    cmd->r.width, cmd->r.height) == 0)
		return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	sc->scanout = res;
	sc->visible = cmd->r;
	sc->image_width = cmd->r.width;
	sc->image_height = cmd->r.height;
	/* Both slots need new baselines, including on a smaller mode. */
	memset(sc->damage, 0, sizeof(sc->damage));
	gpu_scanout_copy(sc, &sc->visible);
	return (VIRTIO_GPU_RESP_OK_NODATA);
}

static uint32_t
gpu_flush(struct pci_gpu_softc *sc, const struct virtio_gpu_resource_flush *cmd)
{
	struct gpu_resource *res;
	struct virtio_gpu_rect r;
	uint32_t right, bottom;

	res = gpu_find(sc, cmd->resource_id);
	if (res == NULL)
		return (VIRTIO_GPU_RESP_ERR_INVALID_RESOURCE_ID);
	if (!gpu_rect_valid(res, &cmd->r))
		return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	if (sc->scanout == res) {
		r.x = MAX(cmd->r.x, sc->visible.x);
		r.y = MAX(cmd->r.y, sc->visible.y);
		right = MIN(cmd->r.x + cmd->r.width, sc->visible.x + sc->visible.width);
		bottom = MIN(cmd->r.y + cmd->r.height, sc->visible.y + sc->visible.height);
		if (r.x < right && r.y < bottom) {
			r.width = right - r.x;
			r.height = bottom - r.y;
			gpu_scanout_copy(sc, &r);
		}
	}
	return (VIRTIO_GPU_RESP_OK_NODATA);
}

static void
gpu_unref(struct pci_gpu_softc *sc, struct gpu_resource *res)
{
	if (sc->scanout == res)
		gpu_disable_scanout(sc);
	gpu_detach(sc, res);
	gpu_free(sc, &res->pixels);
	res->id = 0;
}

static uint32_t
gpu_cursor(struct pci_gpu_softc *sc, const struct virtio_gpu_update_cursor *cmd)
{
	struct gpu_resource *res;
	const uint8_t *pixels;
	unsigned int i;
	int r, g, b, a;

	if (cmd->pos.scanout_id != 0)
		return (VIRTIO_GPU_RESP_ERR_INVALID_SCANOUT_ID);
	if (cmd->hdr.type == VIRTIO_GPU_CMD_UPDATE_CURSOR) {
		if (cmd->resource_id == 0)
			sc->cursor_visible = false;
		else {
			res = gpu_find(sc, cmd->resource_id);
			if (res == NULL)
				return (VIRTIO_GPU_RESP_ERR_INVALID_RESOURCE_ID);
			if (res->width != GPU_CURSOR_DIM || res->height != GPU_CURSOR_DIM ||
			    cmd->hot_x >= GPU_CURSOR_DIM || cmd->hot_y >= GPU_CURSOR_DIM ||
			    !gpu_format(res->format, &r, &g, &b, &a))
				return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
			pixels = gpu_options.pool + res->pixels.offset;
			for (i = 0; i < sizeof(sc->cursor); i += 4) {
				sc->cursor[i] = pixels[i + b];
				sc->cursor[i + 1] = pixels[i + g];
				sc->cursor[i + 2] = pixels[i + r];
				sc->cursor[i + 3] = a < 0 ? 255 : pixels[i + a];
			}
			sc->hot_x = cmd->hot_x;
			sc->hot_y = cmd->hot_y;
			sc->cursor_visible = true;
		}
	}
	sc->cursor_x = cmd->pos.x;
	sc->cursor_y = cmd->pos.y;
	if (sc->scanout != NULL)
		sc->dirty = true;
	return (VIRTIO_GPU_RESP_OK_NODATA);
}

/* Compose the premultiplied-alpha cursor into the outgoing slot only. */
static void
gpu_draw_cursor(struct pci_gpu_softc *sc, uint8_t *target)
{
	const uint8_t *src;
	uint8_t *dst;
	int64_t left = (int64_t)(int32_t)sc->cursor_x - sc->hot_x;
	int64_t top = (int64_t)(int32_t)sc->cursor_y - sc->hot_y;
	int64_t x, y;
	int64_t right, bottom;
	unsigned int channel, inverse;

	right = MIN((int64_t)sc->image_width, left + GPU_CURSOR_DIM);
	bottom = MIN((int64_t)sc->image_height, top + GPU_CURSOR_DIM);
	if (right <= MAX(0, left) || bottom <= MAX(0, top))
		return;
	/* Restore this cursor from the clean image next time we use this
	 * slot, even if it moves, becomes transparent or disappears. */
	if (gpu_options.damage) {
		x = MAX(0, left);
		y = MAX(0, top);
		gpu_damage(&sc->damage[sc->writer.sequence & 1], x, y,
		    right - x, bottom - y);
	}
	for (y = MAX(0, top); y < bottom; y++) {
		for (x = MAX(0, left); x < right; x++) {
			src = sc->cursor + ((y - top) * GPU_CURSOR_DIM + x - left) * 4;
			dst = target + (y * sc->image_width + x) * 4;
			if (src[3] == 0)
				continue;
			inverse = 255 - src[3];
			for (channel = 0; channel < 3; channel++)
				dst[channel] = MIN(255, src[channel] +
				    (dst[channel] * inverse + 127) / 255);
			dst[3] = 255;
		}
	}
}

static uint64_t
gpu_now(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ((uint64_t)ts.tv_sec * NS_PER_SECOND + ts.tv_nsec);
}

static void
gpu_present(struct pci_gpu_softc *sc, uint64_t now)
{
	struct virtio_gpu_rect *d;
	size_t offset, stride;
	uint8_t *target;

	target = vmframe_writer_begin(&sc->writer, sc->image_width, sc->image_height, now);
	if (target != NULL) {
		stride = (size_t)sc->image_width * 4;
		d = &sc->damage[sc->writer.sequence & 1];
		if (!gpu_options.damage) {
			memcpy(target, sc->image, stride * sc->image_height);
		} else if (d->width != 0) {
			offset = d->y * stride + d->x * 4;
			if (d->width == sc->image_width)
				memcpy(target + offset, sc->image + offset, stride * d->height);
			else {
				for (uint32_t row = 0; row < d->height; row++) {
					memcpy(target + offset, sc->image + offset, d->width * 4);
					offset += stride;
				}
			}
			d->width = 0;
		}
		if (sc->scanout != NULL && sc->cursor_visible)
			gpu_draw_cursor(sc, target);
		vmframe_writer_end(&sc->writer);
	}
	sc->dirty = false;
	sc->next_frame = now + sc->frame_interval;
}

union gpu_request {
	struct virtio_gpu_ctrl_hdr hdr;
	struct virtio_gpu_resource_create_2d create;
	struct virtio_gpu_resource_unref unref;
	struct virtio_gpu_resource_attach_backing attach;
	struct virtio_gpu_resource_detach_backing detach;
	struct virtio_gpu_transfer_to_host_2d transfer;
	struct virtio_gpu_set_scanout scanout;
	struct virtio_gpu_resource_flush flush;
	struct virtio_gpu_update_cursor cursor;
};

static uint32_t
gpu_control(struct pci_gpu_softc *sc, const union gpu_request *request,
    const struct iovec *iov, size_t count, size_t bytes,
    struct virtio_gpu_resp_display_info *response, size_t *response_size,
    size_t writable)
{
	struct gpu_resource *res;

	switch (request->hdr.type) {
	case VIRTIO_GPU_CMD_GET_DISPLAY_INFO:
		if (writable < sizeof(*response))
			break;
		response->pmodes[0].r.width = gpu_options.width;
		response->pmodes[0].r.height = gpu_options.height;
		response->pmodes[0].enabled = 1;
		*response_size = sizeof(*response);
		return (VIRTIO_GPU_RESP_OK_DISPLAY_INFO);
	case VIRTIO_GPU_CMD_RESOURCE_CREATE_2D:
		if (bytes >= sizeof(request->create))
			return (gpu_create(sc, &request->create));
		break;
	case VIRTIO_GPU_CMD_RESOURCE_UNREF:
		if (bytes < sizeof(request->unref))
			break;
		res = gpu_find(sc, request->unref.resource_id);
		if (res == NULL)
			return (VIRTIO_GPU_RESP_ERR_INVALID_RESOURCE_ID);
		gpu_unref(sc, res);
		return (VIRTIO_GPU_RESP_OK_NODATA);
	case VIRTIO_GPU_CMD_RESOURCE_ATTACH_BACKING:
		if (bytes >= sizeof(request->attach))
			return (gpu_attach(sc, &request->attach, iov, count));
		break;
	case VIRTIO_GPU_CMD_RESOURCE_DETACH_BACKING:
		if (bytes < sizeof(request->detach))
			break;
		res = gpu_find(sc, request->detach.resource_id);
		if (res == NULL)
			return (VIRTIO_GPU_RESP_ERR_INVALID_RESOURCE_ID);
		gpu_detach(sc, res);
		return (VIRTIO_GPU_RESP_OK_NODATA);
	case VIRTIO_GPU_CMD_TRANSFER_TO_HOST_2D:
		if (bytes >= sizeof(request->transfer))
			return (gpu_transfer(sc, &request->transfer));
		break;
	case VIRTIO_GPU_CMD_SET_SCANOUT:
		if (bytes >= sizeof(request->scanout))
			return (gpu_set_scanout(sc, &request->scanout));
		break;
	case VIRTIO_GPU_CMD_RESOURCE_FLUSH:
		if (bytes >= sizeof(request->flush))
			return (gpu_flush(sc, &request->flush));
		break;
	default:
		break;
	}
	return (VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
}

static size_t
gpu_request(struct pci_gpu_softc *sc, bool cursor_queue, const struct iovec *iov,
    const struct vi_req *req, uint64_t *token)
{
	struct gpu_iov_cursor cursor = { .iov = iov, .count = req->readable };
	struct virtio_gpu_resp_display_info response = {0};
	union gpu_request request = {0};
	size_t bytes, writable, response_size = sizeof(response.hdr);

	*token = 0;
	bytes = count_iov(iov, req->readable);
	writable = count_iov(iov + req->readable, req->writable);
	if (bytes < sizeof(request.hdr) ||
	    (!cursor_queue && writable < response_size) ||
	    (writable != 0 && writable < response_size)) {
		vi_needs_reset(&sc->vs);
		return (0);
	}
	(void)gpu_iov_read(&cursor, &request, MIN(bytes, sizeof(request)));
	response.hdr.type = VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER;
	if (sc->renderer != NULL) {
		bool negotiated = (sc->vs.vs_negotiated_caps &
		    (UINT64_C(1) << VIRTIO_GPU_F_VIRGL)) != 0;
		unsigned int features = 0;
		if (negotiated && (sc->vs.vs_negotiated_caps &
		    (UINT64_C(1) << VIRTIO_GPU_F_CONTEXT_INIT)) != 0)
			features = GPU_RENDER_CONTEXT_INIT;
		if (negotiated && (sc->vs.vs_negotiated_caps &
		    (UINT64_C(1) << VIRTIO_GPU_F_RESOURCE_BLOB)) != 0)
			features |= GPU_RENDER_BLOB;
		if (negotiated || (request.hdr.ctx_id == 0 && (cursor_queue ||
		    request.hdr.type < VIRTIO_GPU_CMD_GET_CAPSET_INFO))) {
			if (gpu_renderer_command(sc->renderer, cursor_queue ? GPU_CURSORQ :
			    GPU_CONTROLQ, features, iov, req->readable, req->writable,
			    &response_size, token) != 0) {
				vi_needs_reset(&sc->vs);
				return (0);
			}
			return (response_size);
		}
	} else if ((request.hdr.flags & ~VIRTIO_GPU_FLAG_FENCE) == 0 && request.hdr.ctx_id == 0) {
		if (cursor_queue) {
			if (bytes >= sizeof(request.cursor) &&
			    (request.hdr.type == VIRTIO_GPU_CMD_UPDATE_CURSOR ||
			    request.hdr.type == VIRTIO_GPU_CMD_MOVE_CURSOR))
				response.hdr.type = gpu_cursor(sc, &request.cursor);
		} else {
			response.hdr.type = gpu_control(sc, &request, iov, req->readable,
			    bytes, &response, &response_size, writable);
		}
	}
	/* All resource updates complete before their fenced response is visible. */
	if ((request.hdr.flags & VIRTIO_GPU_FLAG_FENCE) != 0) {
		response.hdr.flags = VIRTIO_GPU_FLAG_FENCE;
		response.hdr.fence_id = request.hdr.fence_id;
	}
	if (writable == 0)
		return (0); /* Linux submits cursor updates without a response buffer. */
	return (buf_to_iov(&response, response_size, iov + req->readable, req->writable));
}

/*
 * The renderer has copied the response into device-owned descriptors.
 * Publish their used entries only after the corresponding GPU fences retire.
 */
static void
gpu_retire_fences(struct pci_gpu_softc *sc)
{
	struct vqueue_info *vq = &sc->queues[GPU_CONTROLQ];
	uint64_t tokens[GPU_RENDER_MAX_PENDING];
	unsigned int slots[GPU_RENDER_MAX_PENDING], count, slot;
	struct gpu_pending_fence *fence;

	if (sc->nfences == 0)
		return;
	if (!vq_ring_ready(vq) ||
	    gpu_renderer_poll_fences(sc->renderer, tokens, &count) != 0 ||
	    count > sc->nfences)
		goto invalid;
	/* Validate the whole batch before touching the used ring. */
	for (unsigned int i = 0; i < count; i++) {
		for (slot = 0; slot < GPU_RENDER_MAX_PENDING; slot++)
			if (tokens[i] != 0 && sc->fences[slot].token == tokens[i])
				break;
		if (slot == GPU_RENDER_MAX_PENDING)
			goto invalid;
		for (unsigned int j = 0; j < i; j++)
			if (slots[j] == slot)
				goto invalid;
		slots[i] = slot;
	}
	if (count == 0)
		return;
	for (unsigned int i = 0; i < count; i++) {
		fence = &sc->fences[slots[i]];
		vq_relchain_prepare(vq, fence->idx, fence->used);
		fence->token = 0;
		sc->nfences--;
	}
	vq_relchain_publish(vq);
	vq_endchains(vq, sc->nfences == 0 && !vq_has_descs(vq));
	return;
invalid:
	vi_needs_reset(&sc->vs);
}

/* Process a bounded batch, giving the cursor queue priority between batches. */
static bool
gpu_drain(struct pci_gpu_softc *sc, unsigned int queue)
{
	struct vqueue_info *vq = &sc->queues[queue];
	struct iovec iov[GPU_MAX_IOVS];
	struct vi_req req;
	unsigned int batch;
	size_t used;
	uint64_t token;
	int n;

	if (!vq_ring_ready(vq))
		return (false);
	for (batch = 0; batch < GPU_BATCH && vq_has_descs(vq); batch++) {
		if (queue == GPU_CONTROLQ && sc->nfences == GPU_RENDER_MAX_PENDING)
			break;
		n = vq_getchain(vq, iov, nitems(iov), &req);
		if (n <= 0 || n > (int)nitems(iov)) {
			if (n != 0)
				vi_needs_reset(&sc->vs);
			break;
		}
		used = gpu_request(sc, queue == GPU_CURSORQ, iov, &req, &token);
		if (token != 0) {
			for (unsigned int i = 0; i < GPU_RENDER_MAX_PENDING; i++)
				if (sc->fences[i].token == 0) {
					sc->fences[i] = (struct gpu_pending_fence){
					    .token = token, .idx = req.idx, .used = used };
					sc->nfences++;
					break;
				}
		} else
			vq_relchain_prepare(vq, req.idx, used);
		if (!vi_driver_ready(&sc->vs))
			break;
	}
	vq_relchain_publish(vq);
	vq_endchains(vq, !vq_has_descs(vq) &&
	    (queue != GPU_CONTROLQ || sc->nfences == 0));
	if (!vi_driver_ready(&sc->vs))
		return (false);
	if (vq_has_descs(vq))
		return (true);
	vq_kick_enable(vq);
	if (!vq_has_descs(vq))
		return (false);
	vq_kick_disable(vq);
	return (true);
}

static void *
gpu_worker(void *arg)
{
	struct pci_gpu_softc *sc = arg;
	struct timespec deadline;
	uint64_t now;
	uint64_t wake;
	bool remote_mappings;
	int q;

	pthread_mutex_lock(&sc->mtx);
	for (;;) {
		remote_mappings = gpu_renderer_has_remote_mappings(sc->renderer);
		if (remote_mappings && gpu_renderer_check_alive(sc->renderer) != 0) {
			vi_needs_reset(&sc->vs);
			remote_mappings = false;
		}
		if (vi_driver_ready(&sc->vs)) {
			gpu_retire_fences(sc);
			for (q = GPU_CURSORQ; q >= GPU_CONTROLQ; q--) {
				if (!vi_driver_ready(&sc->vs))
					break;
				if (q == GPU_CONTROLQ && sc->nfences == GPU_RENDER_MAX_PENDING)
					continue;
				if ((sc->pending & (1U << q)) != 0 && !gpu_drain(sc, q))
					sc->pending &= ~(1U << q);
				if (!vi_driver_ready(&sc->vs))
					break;
			}
		} else
			sc->pending = 0;
		now = gpu_now();
		remote_mappings = gpu_renderer_has_remote_mappings(sc->renderer);
		if (sc->dirty && now >= sc->next_frame)
			gpu_present(sc, now);
		if (sc->pending != 0 && (sc->nfences < GPU_RENDER_MAX_PENDING ||
		    (sc->pending & (1U << GPU_CURSORQ)) != 0)) {
			/* Allow configuration writes and notifications between batches. */
			pthread_mutex_unlock(&sc->mtx);
			pthread_mutex_lock(&sc->mtx);
		} else if (sc->dirty || remote_mappings ||
		    (vi_driver_ready(&sc->vs) && sc->nfences != 0)) {
			wake = sc->dirty ? sc->next_frame : UINT64_MAX;
			if (vi_driver_ready(&sc->vs) && sc->nfences != 0)
				wake = MIN(wake, now + GPU_FENCE_POLL_NS);
			if (remote_mappings)
				wake = MIN(wake, now + GPU_RENDER_WATCH_NS);
			deadline.tv_sec = wake / NS_PER_SECOND;
			deadline.tv_nsec = wake % NS_PER_SECOND;
			pthread_cond_timedwait(&sc->cv, &sc->mtx, &deadline);
		} else
			pthread_cond_wait(&sc->cv, &sc->mtx);
	}
}

/* Called with the device mutex held by the modern PCI transport. */
static void
gpu_notify(void *arg, struct vqueue_info *vq)
{
	struct pci_gpu_softc *sc = arg;

	vq_kick_disable(vq);
	sc->pending |= 1U << vq->vq_num;
	pthread_cond_signal(&sc->cv);
}

static void
gpu_reset(void *arg)
{
	struct pci_gpu_softc *sc = arg;
	unsigned int i;
	int error = 0;

	if (sc->renderer != NULL)
		error = gpu_renderer_reset(sc->renderer);
	else
		for (i = 0; i < nitems(sc->resources); i++) {
			if (sc->resources[i].id != 0)
				gpu_unref(sc, &sc->resources[i]);
		}
	sc->cursor_visible = false;
	sc->pending = 0;
	memset(sc->fences, 0, sizeof(sc->fences));
	sc->nfences = 0;
	sc->next_frame = 0;
	vi_reset_dev(&sc->vs);
	if (error != 0)
		vi_needs_reset(&sc->vs);
	pthread_cond_signal(&sc->cv);
}

static int
gpu_cfgread(void *arg, int offset, int size, uint32_t *value)
{
	struct pci_gpu_softc *sc = arg;
	const struct virtio_gpu_config config = { .num_scanouts = 1,
	    .num_capsets = sc->renderer != NULL ? gpu_renderer_capsets(sc->renderer) : 0 };

	if (offset < 0 || size < 1 || (size_t)offset + size > sizeof(config))
		return (1);
	*value = 0;
	memcpy(value, (const uint8_t *)&config + offset, size);
	return (0);
}

static int
gpu_cfgwrite(void *arg __unused, int offset, int size, uint32_t value __unused)
{
	/* No dynamic display events are exposed. The clear register is writable. */
	return (offset < (int)offsetof(struct virtio_gpu_config, events_clear) ||
	    offset + size > (int)offsetof(struct virtio_gpu_config, num_scanouts));
}

static struct virtio_consts gpu_vi_consts = {
	.vc_name = "virtio-gpu",
	.vc_nvq = GPU_NQUEUES,
	.vc_cfgsize = sizeof(struct virtio_gpu_config),
	.vc_reset = gpu_reset,
	.vc_qnotify = gpu_notify,
	.vc_cfgread = gpu_cfgread,
	.vc_cfgwrite = gpu_cfgwrite,
	.vc_hv_caps = VIRTIO_F_VERSION_1 | VIRTIO_RING_F_INDIRECT_DESC |
	    VIRTIO_RING_F_EVENT_IDX,
};

static int
gpu_host_visible_init(struct pci_devinst *pi)
{
	struct virtio_pci_cap64 cap = {0};

	cap.cap.cap_vndr = PCIY_VENDOR;
	cap.cap.cap_len = sizeof(cap);
	cap.cap.cfg_type = VIRTIO_PCI_CAP_SHARED_MEMORY_CFG;
	cap.cap.bar = GPU_HOST_VISIBLE_BAR;
	cap.cap.padding[0] = VIRTIO_GPU_SHM_ID_HOST_VISIBLE;
	cap.cap.length = (uint32_t)gpu_options.host_visible;
	cap.length_hi = (uint64_t)gpu_options.host_visible >> 32;
	pci_emul_alloc_bar(pi, GPU_HOST_VISIBLE_BAR, PCIBAR_MEM64, gpu_options.host_visible);
	pi->pi_bar[GPU_HOST_VISIBLE_BAR].lobits |= PCIM_BAR_MEM_PREFETCH;
	pci_set_cfgdata32(pi, PCIR_BAR(GPU_HOST_VISIBLE_BAR), pi->pi_bar[GPU_HOST_VISIBLE_BAR].lobits);
	return (pci_emul_add_capability(pi, (u_char *)&cap, sizeof(cap)));
}

static void
gpu_baraddr(struct pci_devinst *pi, int baridx, int enabled, uint64_t address)
{
	struct pci_gpu_softc *sc = pi->pi_arg;

	if (baridx != GPU_HOST_VISIBLE_BAR || gpu_options.host_visible == 0)
		return;
	pthread_mutex_lock(&sc->mtx);
	if (gpu_renderer_baraddr(sc->renderer, enabled != 0, address) != 0) {
		warn("virtio-gpu: host-visible BAR relocation");
		vi_needs_reset(&sc->vs);
	}
	pthread_mutex_unlock(&sc->mtx);
}

static uint64_t
gpu_barread(struct pci_devinst *pi, int baridx, uint64_t offset, int size)
{
	if (baridx == GPU_HOST_VISIBLE_BAR)
		return (UINT64_MAX);
	return (vi_pci_modern_read(pi, baridx, offset, size));
}

static void
gpu_barwrite(struct pci_devinst *pi, int baridx, uint64_t offset, int size, uint64_t value)
{
	if (baridx != GPU_HOST_VISIBLE_BAR)
		vi_pci_modern_write(pi, baridx, offset, size, value);
}

static int
pci_gpu_init(struct pci_devinst *pi, nvlist_t *nvl __unused)
{
	struct pci_gpu_softc *sc;
	pthread_condattr_t attr;
	pthread_t thread;
	uint64_t epoch;
	int error;

	if (gpu_options.region == NULL || gpu_options.region == MAP_FAILED ||
	    (!gpu_options.virgl && (gpu_options.pool == NULL || gpu_options.pool == MAP_FAILED)))
		return (EINVAL);
	sc = calloc(1, sizeof(*sc));
	if (sc == NULL)
		return (ENOMEM);
	TAILQ_INIT(&sc->allocations);
	sc->frame_interval = NS_PER_SECOND / gpu_options.fps;
	if (gpu_options.virgl) {
		sc->renderer = gpu_renderer_start(pi->pi_vmctx, gpu_options.rendernode,
		    gpu_options.stagefd, gpu_options.stage, gpu_options.region_size,
		    gpu_options.resource_size, gpu_options.width, gpu_options.height, gpu_options.fps,
		    gpu_options.host_visible);
		if (sc->renderer == NULL) {
			error = errno;
			warn("virtio-gpu: cannot start accelerated renderer");
			goto free_sc;
		}
		gpu_vi_consts.vc_hv_caps |= UINT64_C(1) << VIRTIO_GPU_F_VIRGL;
		if ((gpu_renderer_features(sc->renderer) & GPU_RENDER_CONTEXT_INIT) != 0)
			gpu_vi_consts.vc_hv_caps |= UINT64_C(1) << VIRTIO_GPU_F_CONTEXT_INIT;
		if ((gpu_renderer_features(sc->renderer) & GPU_RENDER_BLOB) != 0)
			gpu_vi_consts.vc_hv_caps |= UINT64_C(1) << VIRTIO_GPU_F_RESOURCE_BLOB;
	} else {
		sc->image = gpu_options.pool + gpu_options.resource_size;
		do {
			arc4random_buf(&epoch, sizeof(epoch));
		} while (epoch == 0);
		if (vmframe_writer_init(&sc->writer, gpu_options.region,
		    gpu_options.region_size, epoch) != 0) {
			error = errno;
			goto free_sc;
		}
	}
	error = pthread_mutex_init(&sc->mtx, NULL);
	if (error != 0)
		goto free_sc;
	error = pthread_condattr_init(&attr);
	if (error != 0)
		goto free_mtx;
	error = pthread_condattr_setclock(&attr, CLOCK_MONOTONIC);
	if (error == 0)
		error = pthread_cond_init(&sc->cv, &attr);
	pthread_condattr_destroy(&attr);
	if (error != 0)
		goto free_mtx;
	vi_softc_linkup(&sc->vs, &gpu_vi_consts, sc, pi, sc->queues);
	sc->vs.vs_mtx = &sc->mtx;
	sc->queues[GPU_CONTROLQ].vq_qsize = GPU_CONTROL_RING;
	sc->queues[GPU_CURSORQ].vq_qsize = GPU_CURSOR_RING;
	pci_set_cfgdata16(pi, PCIR_VENDOR, VIRTIO_VENDOR);
	pci_set_cfgdata16(pi, PCIR_DEVICE, 0x1040 + VIRTIO_ID_GPU);
	pci_set_cfgdata8(pi, PCIR_CLASS, PCIC_DISPLAY);
	pci_set_cfgdata8(pi, PCIR_SUBCLASS, PCIS_DISPLAY_OTHER);
	pci_set_cfgdata8(pi, PCIR_REVID, 1);
	pci_set_cfgdata16(pi, PCIR_SUBVEND_0, VIRTIO_VENDOR);
	pci_set_cfgdata16(pi, PCIR_SUBDEV_0, VIRTIO_ID_GPU);
	if (vi_intr_init(&sc->vs, 1, fbsdrun_virtio_msix()) != 0 ||
	    vi_set_modern_bar(&sc->vs, 0) != 0 ||
	    (gpu_options.host_visible != 0 && gpu_host_visible_init(pi) != 0)) {
		error = EINVAL;
		goto free_cv;
	}
	error = pthread_create(&thread, NULL, gpu_worker, sc);
	if (error != 0)
		goto free_cv;
	pthread_set_name_np(thread, "virtio-gpu");
	pthread_detach(thread);
	return (0);

free_cv:
	pi->pi_arg = NULL;
	pthread_mutex_destroy(&sc->vs.vs_isr_mtx);
	pthread_cond_destroy(&sc->cv);
free_mtx:
	pthread_mutex_destroy(&sc->mtx);
free_sc:
	gpu_renderer_stop(sc->renderer);
	free(sc);
	return (error);
}

static const struct pci_devemu pci_de_gpu = {
	.pe_emu = "virtio-gpu",
	.pe_init = pci_gpu_init,
	.pe_cfgread = vi_pci_modern_cfgread,
	.pe_cfgwrite = vi_pci_modern_cfgwrite,
	.pe_barread = gpu_barread,
	.pe_barwrite = gpu_barwrite,
	.pe_baraddr = gpu_baraddr,
};
PCI_EMUL_SET(pci_de_gpu);
