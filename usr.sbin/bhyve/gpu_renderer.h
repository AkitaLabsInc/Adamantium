/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Private protocol for the unprivileged VirtIO GPU renderer process.
 */
#ifndef _BHYVE_GPU_RENDERER_H_
#define _BHYVE_GPU_RENDERER_H_

#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>
#include <sys/uio.h>

#define GPU_RENDERER_PATH "/usr/libexec/bhyve-virgl-renderer"
#define GPU_RENDER_PROTOCOL 5
#define GPU_RENDER_CONTEXT_INIT 1U
#define GPU_RENDER_BLOB 2U
#define GPU_RENDER_VENUS 4U
#define GPU_RENDER_REMOTE_MAP 8U
#define GPU_RENDER_FD_DMABUF 1U
#define GPU_RENDER_FD_SHM 3U
#define GPU_RENDER_FD_REMOTE 4U
#define GPU_RENDER_MAX_RESOURCES 2048U
#define GPU_RENDER_MAX_MEMORY (16ULL * 1024 * 1024 * 1024)
#define GPU_RENDER_MAPS 16
#define GPU_RENDER_INPUT_SIZE (16U * 1024 * 1024)
#define GPU_RENDER_OUTPUT_SIZE (64U * 1024)
#define GPU_RENDER_STAGE_SIZE (GPU_RENDER_INPUT_SIZE + GPU_RENDER_OUTPUT_SIZE)
#define GPU_RENDER_MAX_ENTRIES 262144U
#define GPU_RENDER_MAX_PENDING 64U

/* Only these descriptors and the diagnostic streams survive exec. */
#define GPU_RENDER_SOCKET 3
#define GPU_RENDER_MEMORY 4
#define GPU_RENDER_STAGE 5
#define GPU_RENDER_SCANOUT 6
#define GPU_RENDER_DRM 7

struct gpu_render_mapping {
	uint64_t gpa;
	uint64_t length;
};

struct gpu_render_init {
	uint32_t version;
	uint32_t maps;
	uint32_t width;
	uint32_t height;
	uint32_t fps;
	uint32_t features;
	uint64_t scanout_size;
	uint64_t resource_limit;
	struct gpu_render_mapping memory[GPU_RENDER_MAPS];
};

enum gpu_render_operation {
	GPU_RENDER_REQUEST = 1,
	GPU_RENDER_RESET,
	GPU_RENDER_REQUEST_ASYNC,
	GPU_RENDER_POLL_FENCES,
	GPU_RENDER_DROP_MAPPING,
};

struct gpu_render_message {
	uint64_t sequence;
	uint32_t operation;
	uint32_t length;
	uint32_t writable;
	uint32_t queue;
	uint32_t features;
	uint32_t reserved;
};

struct gpu_render_reply {
	uint64_t sequence;
	uint32_t length;
	uint32_t capsets;
	int32_t error;
	uint32_t features;
	uint64_t blob_size;
	uint32_t fd_type;
	/* The command response is available, but its fence has not retired. */
	uint32_t pending;
	uint64_t blob_address;	/* Mapping in the helper, for REMOTE_MAP only. */
};

struct vmctx;
struct gpu_renderer;
int gpu_renderer_reserve(int *, void **);
struct gpu_renderer *gpu_renderer_start(struct vmctx *, const char *, int,
    void *, size_t, size_t, uint32_t, uint32_t, uint32_t, size_t);
unsigned int gpu_renderer_capsets(const struct gpu_renderer *);
unsigned int gpu_renderer_features(const struct gpu_renderer *);
int gpu_renderer_command(struct gpu_renderer *, unsigned int, unsigned int,
    const struct iovec *, unsigned int, unsigned int, size_t *, uint64_t *);
int gpu_renderer_poll_fences(struct gpu_renderer *, uint64_t *, unsigned int *);
bool gpu_renderer_has_remote_mappings(const struct gpu_renderer *);
int gpu_renderer_check_alive(struct gpu_renderer *);
int gpu_renderer_reset(struct gpu_renderer *);
int gpu_renderer_baraddr(struct gpu_renderer *, bool, uint64_t);
void gpu_renderer_stop(struct gpu_renderer *);

#endif
