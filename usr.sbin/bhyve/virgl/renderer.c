/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * VirGL rendering for the modern VirtIO GPU device. The process can map its
 * own guest RAM and display buffers, and has no VMM ioctl descriptor.
 */
#include <sys/types.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/uio.h>

#include <dlfcn.h>
#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <limits.h>
#include <poll.h>
#include <pwd.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include <dev/virtio/gpu/virtio_gpu.h>

#include "gpu_renderer.h"
#include "virgl_abi.h"
#include "vmframe.h"

#ifndef VIRGL_LIBRARY
#define VIRGL_LIBRARY "/usr/local/lib/libvirglrenderer.so.1"
#endif
#define RESOURCE_MAX GPU_RENDER_MAX_RESOURCES
#define CONTEXT_MAX 64
#define CURSOR_SIZE 64
#define FENCE_TIMEOUT_NS UINT64_C(5000000000)
#define NS_PER_SEC UINT64_C(1000000000)
#define RESP_NODATA VIRTIO_GPU_RESP_OK_NODATA
#define RESP_PARAMETER VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER
#define RESP_RESOURCE VIRTIO_GPU_RESP_ERR_INVALID_RESOURCE_ID
#define RESP_CONTEXT VIRTIO_GPU_RESP_ERR_INVALID_CONTEXT_ID
#define RESP_FAIL VIRTIO_GPU_RESP_ERR_UNSPEC
#define RESP_MEMORY VIRTIO_GPU_RESP_ERR_OUT_OF_MEMORY

struct render_resource {
	struct virgl_renderer_resource_create_args args;
	struct iovec *backing;
	uint32_t entries;
	uint64_t backing_bytes;
	uint64_t cost;
	uint64_t blob_size;
	uint32_t blob_mem, blob_flags;
};

struct render_context {
	uint32_t id, capset;
};

struct render_state {
	struct virgl_api api;
	struct gpu_render_init init;
	struct render_resource resources[RESOURCE_MAX];
	struct render_context contexts[CONTEXT_MAX];
	uint64_t used;
	uint8_t *guest;
	uint8_t *stage;
	struct vmframe_writer writer;
	uint32_t capset_id[3], capset_version[3], capset_size[3], capsets;
	uint32_t scanout;
	struct virtio_gpu_rect visible;
	void *scanout_map;
	uint32_t scanout_width, scanout_height, scanout_stride, scanout_offset;
	uint32_t scanout_format;
	uint8_t cursor[CURSOR_SIZE * CURSOR_SIZE * 4];
	uint32_t cursor_x, cursor_y, hot_x, hot_y;
	uint32_t fence, retired;
	uint32_t features, retired_context, retired_ring;
	uint64_t context_fence, retired_context_fence;
	uint64_t next_frame, interval;
	bool cursor_visible, dirty;
};

static uint64_t
now_ns(void)
{
	struct timespec ts;

	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		err(1, "clock_gettime");
	return ((uint64_t)ts.tv_sec * NS_PER_SEC + ts.tv_nsec);
}

static void
write_fence(void *cookie, uint32_t fence)
{
	struct render_state *s = cookie;

	s->retired = fence;
}

static void
write_context_fence(void *cookie, uint32_t context, uint32_t ring, uint64_t fence)
{
	struct render_state *s = cookie;

	s->retired_context = context;
	s->retired_ring = ring;
	s->retired_context_fence = fence;
}

static int
get_drm_fd(void *cookie __unused)
{
#ifdef GPU_RENDERER_TEST_SOFTWARE
	return (-1);
#else
	return (dup(GPU_RENDER_DRM));
#endif
}

static void
load_renderer(struct render_state *s)
{
	void *lib, *egl;
	int flags = VIRGL_RENDERER_USE_EGL | VIRGL_RENDERER_USE_SURFACELESS |
	    VIRGL_RENDERER_THREAD_SYNC;
	bool venus = (s->init.features & GPU_RENDER_VENUS) != 0;
	bool venus_capset = false;
	const uint32_t ids[] = { VIRTIO_GPU_CAPSET_VIRGL, VIRTIO_GPU_CAPSET_VIRGL2,
	    VIRTIO_GPU_CAPSET_VENUS };
	void (*(*get_proc)(const char *))(void);
	const unsigned char *(*get_string)(unsigned int);
	const unsigned char *renderer_name;
	static struct virgl_renderer_callbacks callbacks = {
	    .version = 2, .write_fence = write_fence, .get_drm_fd = get_drm_fd,
	    .write_context_fence = write_context_fence };

	lib = dlopen(VIRGL_LIBRARY, RTLD_NOW | RTLD_LOCAL);
	if (lib == NULL)
		errx(1, "cannot load virglrenderer: %s", dlerror());
#define LOAD(name) do { \
	s->api.name = (__typeof__(s->api.name))dlsym(lib, "virgl_renderer_" #name); \
	if (s->api.name == NULL) errx(1, "missing virgl_renderer_%s", #name); \
} while (0)
	LOAD(init);
	LOAD(poll);
	LOAD(reset);
	LOAD(cleanup);
	LOAD(get_cap_set);
	LOAD(fill_caps);
	LOAD(context_create);
	LOAD(context_destroy);
	LOAD(resource_create);
	LOAD(resource_unref);
	LOAD(resource_attach_iov);
	LOAD(resource_detach_iov);
	LOAD(ctx_attach_resource);
	LOAD(ctx_detach_resource);
	LOAD(submit_cmd);
	LOAD(transfer_read_iov);
	LOAD(transfer_write_iov);
	LOAD(create_fence);
	LOAD(force_ctx_0);
	LOAD(get_cursor_data);
	if (venus) {
		LOAD(resource_create_blob);
		LOAD(resource_export_blob);
		LOAD(resource_get_map_info);
		LOAD(resource_map);
		LOAD(resource_unmap);
		flags |= VIRGL_RENDERER_VENUS | VIRGL_RENDERER_USE_EXTERNAL_BLOB;
	}
#undef LOAD
	s->api.context_create_with_flags = dlsym(lib, "virgl_renderer_context_create_with_flags");
	s->api.context_create_fence = dlsym(lib, "virgl_renderer_context_create_fence");
	s->api.context_poll = dlsym(lib, "virgl_renderer_context_poll");
	s->api.get_poll_fd = dlsym(lib, "virgl_renderer_get_poll_fd");
	if (s->api.context_create_with_flags != NULL && s->api.context_create_fence != NULL &&
	    s->api.context_poll != NULL) {
		s->features = GPU_RENDER_CONTEXT_INIT;
		callbacks.version = 3;
	}
	if (venus && (s->features & GPU_RENDER_CONTEXT_INIT) == 0)
		errx(1, "Venus requires context timelines");
	if (s->api.init(s, flags, &callbacks) != 0)
		errx(1, "virglrenderer EGL initialization failed");
	for (unsigned int i = 0; i < sizeof(ids) / sizeof(ids[0]); i++) {
		uint32_t id = ids[i];
		uint32_t ver = 0, size = 0;
		if (id == VIRTIO_GPU_CAPSET_VENUS && !venus)
			continue;
		s->api.get_cap_set(id, &ver, &size);
		if (size == 0 || size > GPU_RENDER_OUTPUT_SIZE - sizeof(struct virtio_gpu_ctrl_hdr))
			continue;
		s->capset_id[s->capsets] = id;
		s->capset_version[s->capsets] = ver;
		s->capset_size[s->capsets++] = size;
		if (id == VIRTIO_GPU_CAPSET_VENUS)
			venus_capset = true;
	}
	if (s->capsets == 0)
		errx(1, "virglrenderer exposes no usable VirGL capsets");
	if (venus && !venus_capset)
		errx(1, "virglrenderer exposes no usable Venus capset");
	if (venus)
		s->features |= GPU_RENDER_BLOB | GPU_RENDER_VENUS;
	/* Record the actual GL renderer for hardware acceptance and diagnosis. */
	egl = dlopen("libEGL.so.1", RTLD_LAZY | RTLD_LOCAL);
	if (egl != NULL) {
		get_proc = dlsym(egl, "eglGetProcAddress");
		get_string = get_proc != NULL ?
		    (const unsigned char *(*)(unsigned int))get_proc("glGetString") : NULL;
		s->api.force_ctx_0();
		if (get_string != NULL && (renderer_name = get_string(0x1f01)) != NULL)
			warnx("VirGL OpenGL renderer: %s", renderer_name);
		dlclose(egl);
	}
}

static void
drop_privileges(void)
{
	struct passwd *pw;
	uid_t uid;
	gid_t gid;

	if (geteuid() != 0)
		return;
	pw = getpwnam("nobody");
	if (pw == NULL)
		errx(1, "cannot find the renderer's unprivileged account");
	uid = pw->pw_uid;
	gid = pw->pw_gid;
	if (setgroups(0, NULL) != 0 || setgid(gid) != 0 || setuid(uid) != 0)
		err(1, "drop renderer privileges");
}

static void
map_memory(struct render_state *s)
{
	const struct gpu_render_mapping *m;
	uint64_t end = 0;
	void *mapping;
	unsigned int i;
	long pagesize = sysconf(_SC_PAGESIZE);

	if (pagesize <= 0 || s->init.version != GPU_RENDER_PROTOCOL ||
	    (s->init.features & ~GPU_RENDER_VENUS) != 0 ||
	    s->init.maps == 0 || s->init.maps > GPU_RENDER_MAPS ||
	    s->init.fps == 0 || s->init.fps > 240 ||
	    s->init.resource_limit < 16U * 1024 * 1024 ||
	    s->init.resource_limit > ((s->init.features & GPU_RENDER_VENUS) != 0 ?
	    GPU_RENDER_MAX_MEMORY : UINT64_C(1024) * 1024 * 1024) ||
	    s->init.scanout_size > VMFRAME_MAX_SIZE ||
	    vmframe_capacity(s->init.scanout_size, s->init.width, s->init.height) == 0)
		errx(1, "invalid renderer initialization");
	for (i = 0; i < s->init.maps; i++) {
		m = &s->init.memory[i];
		if (m->gpa < end || m->gpa > INT64_MAX || m->length == 0 || m->gpa % pagesize != 0 ||
		    m->length % pagesize != 0 || m->length > INT64_MAX - m->gpa)
			errx(1, "invalid renderer guest mapping");
		end = m->gpa + m->length;
	}
	if (end > SIZE_MAX)
		errx(1, "guest address space too large");
	s->guest = mmap(NULL, end, PROT_NONE, MAP_ANON | MAP_PRIVATE, -1, 0);
	if (s->guest == MAP_FAILED)
		err(1, "reserve renderer guest address space");
	for (i = 0; i < s->init.maps; i++) {
		m = &s->init.memory[i];
		mapping = mmap(s->guest + m->gpa, m->length, PROT_READ | PROT_WRITE,
		    MAP_SHARED | MAP_FIXED, GPU_RENDER_MEMORY, m->gpa);
		if (mapping == MAP_FAILED)
			err(1, "map renderer guest memory");
	}
	close(GPU_RENDER_MEMORY);
	s->stage = mmap(NULL, GPU_RENDER_STAGE_SIZE, PROT_READ | PROT_WRITE,
	    MAP_SHARED, GPU_RENDER_STAGE, 0);
	close(GPU_RENDER_STAGE);
	if (s->stage == MAP_FAILED)
		err(1, "map renderer command storage");
	mapping = mmap(NULL, s->init.scanout_size, PROT_READ | PROT_WRITE,
	    MAP_SHARED, GPU_RENDER_SCANOUT, 0);
	close(GPU_RENDER_SCANOUT);
	if (mapping == MAP_FAILED || vmframe_writer_init(&s->writer, mapping,
	    s->init.scanout_size, now_ns() | 1) != 0)
		err(1, "map renderer scanout");
	s->interval = NS_PER_SEC / s->init.fps;
}

static bool
guest_range(const struct render_state *s, uint64_t addr, uint32_t length)
{
	uint64_t end = addr + length;
	unsigned int i;

	if (length == 0 || end < addr)
		return (false);
	for (i = 0; i < s->init.maps; i++) {
		const struct gpu_render_mapping *m = &s->init.memory[i];
		if (addr < m->gpa)
			return (false);
		if (addr >= m->gpa + m->length)
			continue;
		if (end <= m->gpa + m->length)
			return (true);
		addr = m->gpa + m->length;
	}
	return (false);
}

static struct render_resource *
find_resource(struct render_state *s, uint32_t id)
{
	if (id != 0)
		for (unsigned int i = 0; i < RESOURCE_MAX; i++)
			if (s->resources[i].args.handle == id)
				return (&s->resources[i]);
	return (NULL);
}

static struct render_context *
find_context(struct render_state *s, uint32_t id)
{
	for (unsigned int i = 0; i < CONTEXT_MAX; i++)
		if (s->contexts[i].id == id)
			return (&s->contexts[i]);
	return (NULL);
}

static bool
valid_context(struct render_state *s, uint32_t id)
{
	return (id == 0 || find_context(s, id) != NULL);
}

static bool
pixel_format(uint32_t format, int *r, int *g, int *b)
{
	switch (format) {
	case VIRTIO_GPU_FORMAT_B8G8R8A8_UNORM:
	case VIRTIO_GPU_FORMAT_B8G8R8X8_UNORM: *b=0; *g=1; *r=2; break;
	case VIRTIO_GPU_FORMAT_R8G8B8A8_UNORM:
	case VIRTIO_GPU_FORMAT_R8G8B8X8_UNORM: *r=0; *g=1; *b=2; break;
	case VIRTIO_GPU_FORMAT_A8R8G8B8_UNORM:
	case VIRTIO_GPU_FORMAT_X8R8G8B8_UNORM: *r=1; *g=2; *b=3; break;
	case VIRTIO_GPU_FORMAT_A8B8G8R8_UNORM:
	case VIRTIO_GPU_FORMAT_X8B8G8R8_UNORM: *b=1; *g=2; *r=3; break;
	default: return (false);
	}
	return (true);
}

/* A conservative allocation estimate, including array layers, MSAA and mips. */
static uint64_t
resource_cost(const struct virgl_renderer_resource_create_args *a, uint64_t limit)
{
	uint64_t bytes = 16;
	uint32_t factors[] = { a->width, a->height, a->depth, a->array_size,
	    a->nr_samples == 0 ? 1 : a->nr_samples, a->last_level == 0 ? 1 : 2 };
	if (a->target > 8 || a->width == 0 || a->height == 0 || a->depth == 0 ||
	    a->array_size == 0 || a->last_level > 15 || a->nr_samples > 16)
		return (0);
	if (a->target == 0)
		return (a->width <= limit && a->height == 1 && a->depth == 1 &&
		    a->array_size == 1 && a->last_level == 0 && a->nr_samples == 0 ? a->width : 0);
	if (a->width > 16384 || a->height > 16384 || a->depth > 2048 || a->array_size > 2048)
		return (0);
	for (unsigned int i = 0; i < sizeof(factors) / sizeof(factors[0]); i++) {
		if (bytes > limit / factors[i])
			return (0);
		bytes *= factors[i];
	}
	return (bytes);
}

static uint32_t
create_resource(struct render_state *s, const struct virgl_renderer_resource_create_args *a)
{
	struct render_resource *res = NULL;
	struct virgl_renderer_resource_create_args args = *a;
	uint64_t cost;

	if (a->handle == 0 || a->handle > INT_MAX || find_resource(s, a->handle) != NULL)
		return (RESP_RESOURCE);
	for (unsigned int i = 0; i < RESOURCE_MAX; i++)
		if (s->resources[i].args.handle == 0) {
			res = &s->resources[i];
			break;
		}
	cost = resource_cost(a, s->init.resource_limit - s->used);
	if (res == NULL || cost == 0)
		return (RESP_MEMORY);
	if (s->api.resource_create(&args, NULL, 0) != 0)
		return (RESP_FAIL);
	res->args = *a;
	res->cost = cost;
	s->used += cost;
	return (RESP_NODATA);
}

static void
clear_scanout(struct render_state *s)
{
	s->scanout = 0;
	s->dirty = false;
	vmframe_writer_clear(&s->writer);
}

static void
detach_backing(struct render_state *s, struct render_resource *r)
{
	struct iovec *backing;
	int entries;

	if (r->backing == NULL)
		return;
	s->api.resource_detach_iov(r->args.handle, &backing, &entries);
	/* Ownership of the attached iovec array remains with this process. */
	free(r->backing);
	s->used -= (uint64_t)r->entries * sizeof(*r->backing);
	r->backing = NULL;
	r->entries = 0;
	r->backing_bytes = 0;
}

static void
release_resource(struct render_state *s, struct render_resource *r)
{
	if (s->scanout == r->args.handle)
		clear_scanout(s);
	detach_backing(s, r);
	s->api.resource_unref(r->args.handle);
	s->used -= r->cost;
	memset(r, 0, sizeof(*r));
}

static uint32_t
attach_backing(struct render_state *s, const struct virtio_gpu_resource_attach_backing *cmd, size_t bytes)
{
	struct render_resource *r = find_resource(s, cmd->resource_id);
	const struct virtio_gpu_mem_entry *entries = (const void *)(cmd + 1);
	struct iovec *iov;
	uint64_t total = 0, cost;
	uint32_t i, count = cmd->nr_entries;

	if (r == NULL)
		return (RESP_RESOURCE);
	if (r->backing != NULL || count == 0 || count > GPU_RENDER_MAX_ENTRIES ||
	    count > (bytes - sizeof(*cmd)) / sizeof(*entries))
		return (RESP_PARAMETER);
	cost = (uint64_t)count * sizeof(*iov);
	if (cost > s->init.resource_limit - s->used)
		return (RESP_MEMORY);
	iov = calloc(count, sizeof(*iov));
	if (iov == NULL)
		return (RESP_MEMORY);
	for (i = 0; i < count; i++) {
		if (!guest_range(s, entries[i].addr, entries[i].length) ||
		    entries[i].length > SIZE_MAX - total)
			goto invalid;
		iov[i].iov_base = s->guest + entries[i].addr;
		iov[i].iov_len = entries[i].length;
		total += entries[i].length;
	}
	if (s->api.resource_attach_iov(cmd->resource_id, iov, count) != 0)
		goto invalid;
	r->entries = count;
	r->backing = iov;
	r->backing_bytes = total;
	s->used += cost;
	return (RESP_NODATA);
invalid:
	free(iov);
	return (RESP_PARAMETER);
}

static bool
valid_rect(const struct render_resource *r, const struct virtio_gpu_rect *rect)
{
	return (rect->width != 0 && rect->height != 0 && rect->x < r->args.width &&
	    rect->y < r->args.height && rect->width <= r->args.width - rect->x &&
	    rect->height <= r->args.height - rect->y);
}

static uint32_t
transfer_2d(struct render_state *s, const struct virtio_gpu_transfer_to_host_2d *cmd)
{
	struct render_resource *r = find_resource(s, cmd->resource_id);
	struct virgl_box b = { cmd->r.x, cmd->r.y, 0, cmd->r.width, cmd->r.height, 1 };

	if (r == NULL)
		return (RESP_RESOURCE);
	if (r->backing == NULL || !valid_rect(r, &cmd->r) || cmd->offset >= r->backing_bytes)
		return (RESP_PARAMETER);
	return (s->api.transfer_write_iov(cmd->resource_id, 0, 0, 0, 0, &b,
	    cmd->offset, NULL, 0) == 0 ? RESP_NODATA : RESP_PARAMETER);
}

static uint32_t
transfer_3d(struct render_state *s, const struct virtio_gpu_transfer_host_3d *cmd)
{
	struct render_resource *r = find_resource(s, cmd->resource_id);
	struct virgl_box b = { cmd->box.x, cmd->box.y, cmd->box.z,
	    cmd->box.w, cmd->box.h, cmd->box.d };
	int error;

	if (r == NULL)
		return (RESP_RESOURCE);
	if (!valid_context(s, cmd->hdr.ctx_id))
		return (RESP_CONTEXT);
	if (r->backing == NULL || cmd->offset >= r->backing_bytes ||
	    cmd->level > r->args.last_level || b.w == 0 || b.h == 0 || b.d == 0 ||
	    b.x > INT_MAX || b.y > INT_MAX || b.z > INT_MAX ||
	    b.w > INT_MAX - b.x || b.h > INT_MAX - b.y || b.d > INT_MAX - b.z)
		return (RESP_PARAMETER);
	if (cmd->hdr.type == VIRTIO_GPU_CMD_TRANSFER_TO_HOST_3D)
		error = s->api.transfer_write_iov(cmd->resource_id, cmd->hdr.ctx_id,
		    cmd->level, cmd->stride, cmd->layer_stride, &b, cmd->offset, NULL, 0);
	else
		error = s->api.transfer_read_iov(cmd->resource_id, cmd->hdr.ctx_id,
		    cmd->level, cmd->stride, cmd->layer_stride, &b, cmd->offset, NULL, 0);
	return (error == 0 ? RESP_NODATA : RESP_PARAMETER);
}

static uint32_t
set_scanout(struct render_state *s, const struct virtio_gpu_set_scanout *cmd)
{
	struct render_resource *r;
	int red, green, blue;

	if (cmd->scanout_id != 0)
		return (VIRTIO_GPU_RESP_ERR_INVALID_SCANOUT_ID);
	if (cmd->resource_id == 0) {
		clear_scanout(s);
		return (RESP_NODATA);
	}
	r = find_resource(s, cmd->resource_id);
	if (r == NULL)
		return (RESP_RESOURCE);
	if (!pixel_format(r->args.format, &red, &green, &blue) ||
	    !valid_rect(r, &cmd->r) || r->args.target != 2 ||
	    r->args.depth != 1 || r->args.array_size != 1 ||
	    vmframe_capacity(s->init.scanout_size, cmd->r.width, cmd->r.height) == 0)
		return (RESP_PARAMETER);
	s->scanout = cmd->resource_id;
	s->visible = cmd->r;
	s->dirty = true;
	return (RESP_NODATA);
}

static uint32_t
cursor_command(struct render_state *s, const struct virtio_gpu_update_cursor *cmd)
{
	struct render_resource *r;
	uint32_t w, h;
	uint8_t *data;
	if (cmd->pos.scanout_id != 0)
		return (VIRTIO_GPU_RESP_ERR_INVALID_SCANOUT_ID);
	if (cmd->hdr.type == VIRTIO_GPU_CMD_UPDATE_CURSOR) {
		if (cmd->resource_id == 0)
			s->cursor_visible = false;
		else {
			r = find_resource(s, cmd->resource_id);
			if (r == NULL)
				return (RESP_RESOURCE);
			if (r->args.width != CURSOR_SIZE || r->args.height != CURSOR_SIZE ||
			    cmd->hot_x >= CURSOR_SIZE || cmd->hot_y >= CURSOR_SIZE)
				return (RESP_PARAMETER);
			data = s->api.get_cursor_data(cmd->resource_id, &w, &h);
			if (data == NULL || w != CURSOR_SIZE || h != CURSOR_SIZE) {
				free(data);
				return (RESP_FAIL);
			}
			memcpy(s->cursor, data, sizeof(s->cursor));
			free(data);
			s->hot_x = cmd->hot_x;
			s->hot_y = cmd->hot_y;
			s->cursor_visible = true;
		}
	}
	s->cursor_x = cmd->pos.x;
	s->cursor_y = cmd->pos.y;
	if (s->scanout != 0)
		s->dirty = true;
	return (RESP_NODATA);
}

static void
compose_cursor(struct render_state *s, uint8_t *image)
{
	int64_t left = (int32_t)s->cursor_x - (int64_t)s->hot_x;
	int64_t top = (int32_t)s->cursor_y - (int64_t)s->hot_y;
	int64_t x, y;
	unsigned int c, inverse, value;
	uint8_t *dst, *src;

	for (y = top < 0 ? 0 : top; y < top + CURSOR_SIZE && y < s->visible.height; y++) {
		for (x = left < 0 ? 0 : left; x < left + CURSOR_SIZE && x < s->visible.width; x++) {
			src = s->cursor + ((y - top) * CURSOR_SIZE + x - left) * 4;
			dst = image + (y * s->visible.width + x) * 4;
			inverse = 255 - src[3];
			for (c = 0; c < 3; c++) {
				value = src[c] + (inverse * dst[c] + 127) / 255;
				dst[c] = value > 255 ? 255 : value;
			}
			dst[3] = 255;
		}
	}
}

static void
present(struct render_state *s, uint64_t now)
{
	struct render_resource *r = find_resource(s, s->scanout);
	struct virtio_gpu_rect *v = &s->visible;
	struct virgl_box b = { v->x, v->y, 0, v->width, v->height, 1 };
	struct iovec iov;
	uint8_t *image, *p, pixel[4];
	int red, green, blue;

	s->dirty = false;
	s->next_frame = now + s->interval;
	if (r == NULL || !pixel_format(r->args.format, &red, &green, &blue))
		return;
	image = vmframe_writer_begin(&s->writer, v->width, v->height, now);
	if (image == NULL)
		return;
	iov = (struct iovec){ image, (size_t)v->width * v->height * 4 };
	s->api.force_ctx_0();
	if (s->api.transfer_read_iov(s->scanout, 0, 0, v->width * 4, 0,
	    &b, 0, &iov, 1) != 0) {
		vmframe_writer_clear(&s->writer);
		return;
	}
	for (p = image; p < image + iov.iov_len; p += 4) {
		memcpy(pixel, p, 4);
		p[0] = pixel[blue]; p[1] = pixel[green]; p[2] = pixel[red]; p[3] = 255;
	}
	if (s->cursor_visible)
		compose_cursor(s, image);
	vmframe_writer_end(&s->writer);
}

static bool
wait_fence(struct render_state *s, uint32_t context)
{
	uint64_t deadline = now_ns() + FENCE_TIMEOUT_NS;
	bool context_sync = context != 0 && (s->features & GPU_RENDER_CONTEXT_INIT) != 0;
	struct pollfd pfd = { .fd = s->api.get_poll_fd != NULL ? s->api.get_poll_fd() : -1,
	    .events = POLLIN };
	struct timespec delay = { .tv_nsec = 250000 };
	uint64_t now;

	if (context_sync) {
		/* VirGL has one execution stream. Serialize all guest timelines on
		 * that stream, and retain the requested ring in the VirtIO reply. */
		if (++s->context_fence == 0 ||
		    s->api.context_create_fence(context, 0, 0, s->context_fence) != 0)
			return (false);
	} else {
		if (s->fence == INT_MAX || s->api.create_fence(++s->fence, context) != 0)
			return (false);
	}
	for (;;) {
		if (context_sync) {
			s->api.context_poll(context);
			if (s->retired_context == context && s->retired_context_fence == s->context_fence)
				return (true);
		} else {
			s->api.poll();
			if (s->retired == s->fence)
				return (true);
		}
		now = now_ns();
		if (now >= deadline)
			return (false);
		if (pfd.fd >= 0) {
			if (poll(&pfd, 1, (deadline - now + 999999) / 1000000) < 0 && errno != EINTR)
				return (false);
		} else
			nanosleep(&delay, NULL);
	}
}

/* Each request has already been copied out of guest memory by bhyve. */
static uint32_t
control_command(struct render_state *s, const struct virtio_gpu_ctrl_hdr *hdr,
    size_t bytes, uint8_t *response, size_t writable, size_t *length, unsigned int features)
{
	struct render_resource *r;
	struct virgl_renderer_resource_create_args a;
	uint32_t *ctx;
#define COMMAND(type, name) const struct type *name = (const void *)hdr; \
	if (bytes < sizeof(*name)) return (RESP_PARAMETER)

	switch (hdr->type) {
	case VIRTIO_GPU_CMD_GET_DISPLAY_INFO: {
		struct virtio_gpu_resp_display_info *out = (void *)response;
		if (writable < sizeof(*out)) return (RESP_PARAMETER);
		memset(out, 0, sizeof(*out));
		out->pmodes[0].enabled = 1;
		out->pmodes[0].r.width = s->init.width;
		out->pmodes[0].r.height = s->init.height;
		*length = sizeof(*out);
		return (VIRTIO_GPU_RESP_OK_DISPLAY_INFO);
	}
	case VIRTIO_GPU_CMD_GET_CAPSET_INFO: {
		COMMAND(virtio_gpu_get_capset_info, cmd);
		struct virtio_gpu_resp_capset_info *out = (void *)response;
		if (cmd->capset_index >= s->capsets || writable < sizeof(*out))
			return (RESP_PARAMETER);
		memset(out, 0, sizeof(*out));
		out->capset_id = s->capset_id[cmd->capset_index];
		out->capset_max_version = s->capset_version[cmd->capset_index];
		out->capset_max_size = s->capset_size[cmd->capset_index];
		*length = sizeof(*out);
		return (VIRTIO_GPU_RESP_OK_CAPSET_INFO);
	}
	case VIRTIO_GPU_CMD_GET_CAPSET: {
		COMMAND(virtio_gpu_get_capset, cmd);
		for (unsigned int i = 0; i < s->capsets; i++) {
			if (cmd->capset_id != s->capset_id[i]) continue;
			if (cmd->capset_version > s->capset_version[i] ||
			    sizeof(*hdr) + s->capset_size[i] > writable) return (RESP_PARAMETER);
			memset(response + sizeof(*hdr), 0, s->capset_size[i]);
			s->api.fill_caps(cmd->capset_id, cmd->capset_version, response + sizeof(*hdr));
			*length = sizeof(*hdr) + s->capset_size[i];
			return (VIRTIO_GPU_RESP_OK_CAPSET);
		}
		return (RESP_PARAMETER);
	}
	case VIRTIO_GPU_CMD_RESOURCE_CREATE_2D: {
		COMMAND(virtio_gpu_resource_create_2d, cmd);
		int red, green, blue;
		if (!pixel_format(cmd->format, &red, &green, &blue)) return (RESP_PARAMETER);
		a = (struct virgl_renderer_resource_create_args){ .handle = cmd->resource_id,
		    .target = 2, .format = cmd->format, .bind = VIRGL_RES_BIND_RENDER_TARGET |
		    VIRGL_RES_BIND_SAMPLER_VIEW | VIRGL_RES_BIND_SCANOUT, .width = cmd->width,
		    .height = cmd->height, .depth = 1, .array_size = 1,
		    .flags = VIRTIO_GPU_RESOURCE_FLAG_Y_0_TOP };
		return (create_resource(s, &a));
	}
	case VIRTIO_GPU_CMD_RESOURCE_CREATE_3D: {
		COMMAND(virtio_gpu_resource_create_3d, cmd);
		a = (struct virgl_renderer_resource_create_args){ .handle = cmd->resource_id,
		    .target = cmd->target, .format = cmd->format, .bind = cmd->bind,
		    .width = cmd->width, .height = cmd->height, .depth = cmd->depth,
		    .array_size = cmd->array_size, .last_level = cmd->last_level,
		    .nr_samples = cmd->nr_samples, .flags = cmd->flags };
		return (create_resource(s, &a));
	}
	case VIRTIO_GPU_CMD_RESOURCE_UNREF: {
		COMMAND(virtio_gpu_resource_unref, cmd);
		r = find_resource(s, cmd->resource_id);
		if (r == NULL) return (RESP_RESOURCE);
		release_resource(s, r);
		return (RESP_NODATA);
	}
	case VIRTIO_GPU_CMD_RESOURCE_ATTACH_BACKING: {
		COMMAND(virtio_gpu_resource_attach_backing, cmd);
		return (attach_backing(s, cmd, bytes));
	}
	case VIRTIO_GPU_CMD_RESOURCE_DETACH_BACKING: {
		COMMAND(virtio_gpu_resource_detach_backing, cmd);
		r = find_resource(s, cmd->resource_id);
		if (r == NULL) return (RESP_RESOURCE);
		detach_backing(s, r);
		return (RESP_NODATA);
	}
	case VIRTIO_GPU_CMD_TRANSFER_TO_HOST_2D: {
		COMMAND(virtio_gpu_transfer_to_host_2d, cmd);
		return (transfer_2d(s, cmd));
	}
	case VIRTIO_GPU_CMD_TRANSFER_TO_HOST_3D:
	case VIRTIO_GPU_CMD_TRANSFER_FROM_HOST_3D: {
		COMMAND(virtio_gpu_transfer_host_3d, cmd);
		return (transfer_3d(s, cmd));
	}
	case VIRTIO_GPU_CMD_SET_SCANOUT: {
		COMMAND(virtio_gpu_set_scanout, cmd);
		return (set_scanout(s, cmd));
	}
	case VIRTIO_GPU_CMD_RESOURCE_FLUSH: {
		COMMAND(virtio_gpu_resource_flush, cmd);
		r = find_resource(s, cmd->resource_id);
		if (r == NULL) return (RESP_RESOURCE);
		if (!valid_rect(r, &cmd->r)) return (RESP_PARAMETER);
		if (s->scanout == cmd->resource_id) s->dirty = true;
		return (RESP_NODATA);
	}
	case VIRTIO_GPU_CMD_CTX_CREATE: {
		COMMAND(virtio_gpu_ctx_create, cmd);
		if (hdr->ctx_id == 0 || hdr->ctx_id > INT_MAX || find_context(s, hdr->ctx_id) != NULL)
			return (RESP_CONTEXT);
		if (cmd->nlen > sizeof(cmd->debug_name) ||
		    (cmd->context_init != 0 && ((features & GPU_RENDER_CONTEXT_INIT) == 0 ||
		    (cmd->context_init != VIRTIO_GPU_CAPSET_VIRGL && cmd->context_init != VIRTIO_GPU_CAPSET_VIRGL2))))
			return (RESP_PARAMETER);
		ctx = find_context(s, 0);
		if (ctx == NULL) return (RESP_MEMORY);
		if ((cmd->context_init == 0 ? s->api.context_create(hdr->ctx_id,
		    cmd->nlen, cmd->debug_name) : s->api.context_create_with_flags(hdr->ctx_id,
		    cmd->context_init, cmd->nlen, cmd->debug_name)) != 0)
			return (RESP_FAIL);
		*ctx = hdr->ctx_id;
		return (RESP_NODATA);
	}
	case VIRTIO_GPU_CMD_CTX_DESTROY:
		ctx = find_context(s, hdr->ctx_id);
		if (hdr->ctx_id == 0 || ctx == NULL) return (RESP_CONTEXT);
		s->api.context_destroy(hdr->ctx_id);
		*ctx = 0;
		return (RESP_NODATA);
	case VIRTIO_GPU_CMD_CTX_ATTACH_RESOURCE:
	case VIRTIO_GPU_CMD_CTX_DETACH_RESOURCE: {
		COMMAND(virtio_gpu_ctx_resource, cmd);
		if (hdr->ctx_id == 0 || !valid_context(s, hdr->ctx_id)) return (RESP_CONTEXT);
		if (find_resource(s, cmd->resource_id) == NULL) return (RESP_RESOURCE);
		if (hdr->type == VIRTIO_GPU_CMD_CTX_ATTACH_RESOURCE)
			s->api.ctx_attach_resource(hdr->ctx_id, cmd->resource_id);
		else
			s->api.ctx_detach_resource(hdr->ctx_id, cmd->resource_id);
		return (RESP_NODATA);
	}
	case VIRTIO_GPU_CMD_SUBMIT_3D: {
		COMMAND(virtio_gpu_cmd_submit, cmd);
		if (hdr->ctx_id == 0 || !valid_context(s, hdr->ctx_id)) return (RESP_CONTEXT);
		if (cmd->size == 0 || cmd->size % 4 != 0 || cmd->size > bytes - sizeof(*cmd))
			return (RESP_PARAMETER);
		return (s->api.submit_cmd((void *)(uintptr_t)(cmd + 1), hdr->ctx_id,
		    cmd->size / 4) == 0 ? RESP_NODATA : RESP_FAIL);
	}
	default:
		return (RESP_PARAMETER);
	}
#undef COMMAND
}

static void
reset_renderer(struct render_state *s)
{
	for (unsigned int i = 0; i < RESOURCE_MAX; i++)
		if (s->resources[i].args.handle != 0)
			release_resource(s, &s->resources[i]);
	s->api.reset();
	memset(s->contexts, 0, sizeof(s->contexts));
	s->fence = s->retired = 0;
	s->context_fence = s->retired_context_fence = 0;
	s->retired_context = 0;
	s->cursor_visible = false;
	clear_scanout(s);
}

static int
process_message(struct render_state *s, const struct gpu_render_message *message,
    struct gpu_render_reply *reply)
{
	const struct virtio_gpu_ctrl_hdr *hdr = (const void *)s->stage;
	uint8_t *response = s->stage + GPU_RENDER_INPUT_SIZE;
	struct virtio_gpu_ctrl_hdr *out = (void *)response;
	size_t length = sizeof(*out);
	uint32_t type, context, valid_flags;

	if (message->operation == GPU_RENDER_RESET) {
		reset_renderer(s);
		return (0);
	}
	if (message->operation != GPU_RENDER_REQUEST || message->length < sizeof(*hdr) ||
	    message->length > GPU_RENDER_INPUT_SIZE || message->queue > 1 ||
	    message->writable > GPU_RENDER_OUTPUT_SIZE ||
	    (message->features & ~s->features) != 0 || message->reserved != 0 ||
	    (message->queue == 0 && message->writable < sizeof(*out)) ||
	    (message->writable != 0 && message->writable < sizeof(*out)))
		return (EINVAL);
	type = RESP_PARAMETER;
	valid_flags = VIRTIO_GPU_FLAG_FENCE;
	if ((message->features & GPU_RENDER_CONTEXT_INIT) != 0 && hdr->ring_idx < 64)
		valid_flags |= VIRTIO_GPU_FLAG_INFO_RING_IDX;
	if ((hdr->flags & ~valid_flags) == 0) {
		if (message->queue == 1) {
			if (message->length >= sizeof(struct virtio_gpu_update_cursor) &&
			    (hdr->type == VIRTIO_GPU_CMD_UPDATE_CURSOR || hdr->type == VIRTIO_GPU_CMD_MOVE_CURSOR))
				type = cursor_command(s, (const void *)hdr);
		} else
			type = control_command(s, hdr, message->length, response, message->writable,
			    &length, message->features);
	}
	/* Serialize fenced replies with actual renderer completion. */
	if ((hdr->flags & VIRTIO_GPU_FLAG_FENCE) != 0 && type < RESP_FAIL) {
		context = valid_context(s, hdr->ctx_id) ? hdr->ctx_id : 0;
		if (!wait_fence(s, context))
			return (ETIMEDOUT);
	}
	memset(out, 0, sizeof(*out));
	out->type = type;
	out->flags = hdr->flags & valid_flags;
	if ((out->flags & VIRTIO_GPU_FLAG_FENCE) != 0)
		out->fence_id = hdr->fence_id;
	if ((out->flags & VIRTIO_GPU_FLAG_INFO_RING_IDX) != 0) {
		out->ctx_id = hdr->ctx_id;
		out->ring_idx = hdr->ring_idx;
	}
	reply->length = message->writable == 0 ? 0 : length;
	return (0);
}

static ssize_t
receive_packet(void *buf, size_t size)
{
	struct iovec iov = { buf, size };
	struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1 };
	ssize_t n;

	do { n = recvmsg(GPU_RENDER_SOCKET, &msg, 0); } while (n < 0 && errno == EINTR);
	if (n >= 0 && (msg.msg_flags & MSG_TRUNC) != 0) {
		errno = EMSGSIZE;
		return (-1);
	}
	return (n);
}

static bool
send_reply(const struct gpu_render_reply *reply)
{
	return (send(GPU_RENDER_SOCKET, reply, sizeof(*reply), MSG_NOSIGNAL) == sizeof(*reply));
}

int
main(void)
{
	struct render_state *s = calloc(1, sizeof(*s));
	struct gpu_render_message message;
	struct gpu_render_reply reply = {0};
	struct pollfd pfd = { .fd = GPU_RENDER_SOCKET, .events = POLLIN };
	uint64_t now, sequence = 0;
	int timeout, n;

	if (s == NULL)
		err(1, "allocate renderer");
	if (receive_packet(&s->init, sizeof(s->init)) != sizeof(s->init))
		errx(1, "invalid renderer initialization packet");
	map_memory(s);
	drop_privileges();
	load_renderer(s);
	reply.capsets = s->capsets;
	reply.features = s->features;
	if (!send_reply(&reply))
		return (1);
	for (;;) {
		now = now_ns();
		if (s->dirty && now >= s->next_frame)
			present(s, now);
		timeout = -1;
		if (s->dirty) {
			now = now_ns();
			timeout = now >= s->next_frame ? 0 : (s->next_frame - now + 999999) / 1000000;
		}
		n = poll(&pfd, 1, timeout);
		if (n < 0 && errno == EINTR) continue;
		if (n == 0) continue;
		if (n < 0 || (pfd.revents & POLLIN) == 0) break;
		if (receive_packet(&message, sizeof(message)) != sizeof(message) ||
		    message.sequence != sequence + 1) break;
		sequence = message.sequence;
		reply = (struct gpu_render_reply){ .sequence = sequence };
		reply.error = process_message(s, &message, &reply);
		if (!send_reply(&reply) || reply.error != 0) break;
	}
	reset_renderer(s);
	s->api.cleanup(s);
	free(s);
	return (0);
}
