/*-
 * SPDX-License-Identifier: MIT
 *
 * Copyright (C) 2014 Red Hat Inc.
 *
 * Stable portions of the public virglrenderer 1.x ABI used by bhyve.
 * Permission is hereby granted, free of charge, to any person obtaining a
 * copy of this software and associated documentation files (the "Software"),
 * to deal in the Software without restriction, including without limitation
 * the rights to use, copy, modify, merge, publish, distribute, sublicense,
 * and/or sell copies of the Software, and to permit persons to whom the
 * Software is furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included
 * in all copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
 * OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
 * THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
 * THE SOFTWARE.
 */
#ifndef _BHYVE_VIRGL_ABI_H_
#define _BHYVE_VIRGL_ABI_H_

#include <stdbool.h>
#include <stdint.h>
#include <sys/uio.h>

#define VIRGL_RENDERER_USE_EGL 1
#define VIRGL_RENDERER_THREAD_SYNC 2
#define VIRGL_RENDERER_USE_SURFACELESS (1 << 3)
#define VIRGL_RENDERER_USE_EXTERNAL_BLOB (1 << 5)
#define VIRGL_RENDERER_VENUS (1 << 6)
#define VIRGL_RENDERER_RENDER_SERVER (1 << 9)
#define VIRGL_RES_BIND_RENDER_TARGET (1 << 1)
#define VIRGL_RES_BIND_SAMPLER_VIEW (1 << 3)
#define VIRGL_RES_BIND_SCANOUT (1 << 18)

struct virgl_renderer_gl_ctx_param;
struct virgl_renderer_callbacks {
	int version;
	void (*write_fence)(void *, uint32_t);
	void *(*create_gl_context)(void *, int, struct virgl_renderer_gl_ctx_param *);
	void (*destroy_gl_context)(void *, void *);
	int (*make_current)(void *, int, void *);
	int (*get_drm_fd)(void *);
	void (*write_context_fence)(void *, uint32_t, uint32_t, uint64_t);
	int (*get_server_fd)(void *, uint32_t);
	void *(*get_egl_display)(void *);
};

struct virgl_renderer_resource_create_args {
	uint32_t handle;
	uint32_t target;
	uint32_t format;
	uint32_t bind;
	uint32_t width;
	uint32_t height;
	uint32_t depth;
	uint32_t array_size;
	uint32_t last_level;
	uint32_t nr_samples;
	uint32_t flags;
};

struct virgl_renderer_resource_create_blob_args {
	uint32_t res_handle;
	uint32_t ctx_id;
	uint32_t blob_mem;
	uint32_t blob_flags;
	uint64_t blob_id;
	uint64_t size;
	const struct iovec *iovecs;
	uint32_t num_iovs;
};

/* Layout of the Gallium transfer box consumed by the public API. */
struct virgl_box {
	uint32_t x, y, z;
	uint32_t w, h, d;
};

struct virgl_api {
	int (*init)(void *, int, struct virgl_renderer_callbacks *);
	void (*poll)(void);
	void (*reset)(void);
	void (*cleanup)(void *);
	void (*get_cap_set)(uint32_t, uint32_t *, uint32_t *);
	void (*fill_caps)(uint32_t, uint32_t, void *);
	int (*context_create)(uint32_t, uint32_t, const char *);
	int (*context_create_with_flags)(uint32_t, uint32_t, uint32_t, const char *);
	int (*context_create_fence)(uint32_t, uint32_t, uint32_t, uint64_t);
	void (*context_poll)(uint32_t);
	int (*context_get_poll_fd)(uint32_t);
	void (*context_destroy)(uint32_t);
	int (*resource_create)(struct virgl_renderer_resource_create_args *, struct iovec *, uint32_t);
	int (*resource_create_blob)(const struct virgl_renderer_resource_create_blob_args *);
	int (*resource_export_blob)(uint32_t, uint32_t *, int *);
	int (*resource_get_map_info)(uint32_t, uint32_t *);
	int (*resource_map)(uint32_t, void **, uint64_t *);
	int (*resource_unmap)(uint32_t);
	void (*resource_unref)(uint32_t);
	int (*resource_attach_iov)(int, struct iovec *, int);
	void (*resource_detach_iov)(int, struct iovec **, int *);
	void (*ctx_attach_resource)(int, int);
	void (*ctx_detach_resource)(int, int);
	int (*submit_cmd)(void *, int, int);
	int (*transfer_read_iov)(uint32_t, uint32_t, uint32_t, uint32_t, uint32_t,
	    struct virgl_box *, uint64_t, struct iovec *, int);
	int (*transfer_write_iov)(uint32_t, uint32_t, uint32_t, uint32_t, uint32_t,
	    struct virgl_box *, uint64_t, struct iovec *, unsigned int);
	int (*create_fence)(int, uint32_t);
	int (*get_poll_fd)(void);
	void (*force_ctx_0)(void);
	void *(*get_cursor_data)(uint32_t, uint32_t *, uint32_t *);
};
#endif
