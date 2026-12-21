/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Optional DMA-BUF readback for non-mappable VirtIO GPU scanout blobs.
 * Keep the framebuffer and texture in an independent EGL context on the
 * renderer's display so no VirGL guest GL state is changed.
 */
#include <sys/types.h>

#include <dlfcn.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include <dev/virtio/gpu/virtio_gpu.h>

#include "scanout_egl.h"

/* The renderer is built in base without a dependency on ports GL headers. */
#define EGL_NONE			0x3038
#define EGL_WIDTH			0x3057
#define EGL_HEIGHT			0x3056
#define EGL_EXTENSIONS			0x3055
#define EGL_CONFIG_ID			0x3028
#define EGL_DRAW			0x3059
#define EGL_READ			0x305a
#define EGL_OPENGL_ES_API		0x30a0
#define EGL_CONTEXT_CLIENT_VERSION	0x3098
#define EGL_LINUX_DMA_BUF_EXT		0x3270
#define EGL_LINUX_DRM_FOURCC_EXT	0x3271
#define EGL_DMA_BUF_PLANE0_FD_EXT	0x3272
#define EGL_DMA_BUF_PLANE0_OFFSET_EXT	0x3273
#define EGL_DMA_BUF_PLANE0_PITCH_EXT	0x3274
#define EGL_DMA_BUF_MODIFIER_LO_EXT	0x3443
#define EGL_DMA_BUF_MODIFIER_HI_EXT	0x3444

#define GL_TEXTURE_2D			0x0de1
#define GL_FRAMEBUFFER			0x8d40
#define GL_COLOR_ATTACHMENT0		0x8ce0
#define GL_FRAMEBUFFER_COMPLETE		0x8cd5
#define GL_PACK_ALIGNMENT		0x0d05
#define GL_RGBA				0x1908
#define GL_UNSIGNED_BYTE		0x1401

struct egl_scanout {
	void *library, *display, *context, *image;
	unsigned int api, texture, framebuffer;
	uint32_t width, height;
	void *(*current_display)(void);
	void *(*current_context)(void);
	void *(*current_surface)(int);
	unsigned int (*query_api)(void);
	const char *(*query_string)(void *, int);
	unsigned int (*query_context)(void *, void *, int, int *);
	unsigned int (*choose_config)(void *, const int *, void **, int, int *);
	unsigned int (*bind_api)(unsigned int);
	void *(*create_context)(void *, void *, void *, const int *);
	unsigned int (*destroy_context)(void *, void *);
	unsigned int (*make_current)(void *, void *, void *, void *);
	void *(*create_image)(void *, void *, unsigned int, void *, const int *);
	unsigned int (*destroy_image)(void *, void *);
	void (*gen_textures)(int, unsigned int *);
	void (*bind_texture)(unsigned int, unsigned int);
	void (*image_target)(unsigned int, void *);
	void (*gen_framebuffers)(int, unsigned int *);
	void (*bind_framebuffer)(unsigned int, unsigned int);
	void (*framebuffer_texture)(unsigned int, unsigned int, unsigned int,
	    unsigned int, int);
	unsigned int (*check_framebuffer)(unsigned int);
	void (*pixel_store)(unsigned int, int);
	void (*read_pixels)(int, int, int, int, unsigned int, unsigned int, void *);
	unsigned int (*get_error)(void);
};

struct egl_binding {
	void *display, *context, *draw, *read;
	unsigned int api;
};

static bool
has_extension(const char *list, const char *extension)
{
	size_t length = strlen(extension);
	const char *p;

	if (list == NULL)
		return (false);
	for (p = list; (p = strstr(p, extension)) != NULL; p += length) {
		if ((p == list || p[-1] == ' ') &&
		    (p[length] == '\0' || p[length] == ' '))
			return (true);
	}
	return (false);
}

static uint32_t
drm_format(uint32_t format)
{
#define FOURCC(a, b) ((uint32_t)(a) | (uint32_t)(b) << 8 | \
    (uint32_t)'2' << 16 | (uint32_t)'4' << 24)
	switch (format) {
	case VIRTIO_GPU_FORMAT_B8G8R8A8_UNORM: return (FOURCC('A', 'R'));
	case VIRTIO_GPU_FORMAT_B8G8R8X8_UNORM: return (FOURCC('X', 'R'));
	case VIRTIO_GPU_FORMAT_R8G8B8A8_UNORM: return (FOURCC('A', 'B'));
	case VIRTIO_GPU_FORMAT_R8G8B8X8_UNORM: return (FOURCC('X', 'B'));
	case VIRTIO_GPU_FORMAT_A8R8G8B8_UNORM: return (FOURCC('B', 'A'));
	case VIRTIO_GPU_FORMAT_X8R8G8B8_UNORM: return (FOURCC('B', 'X'));
	case VIRTIO_GPU_FORMAT_A8B8G8R8_UNORM: return (FOURCC('R', 'A'));
	case VIRTIO_GPU_FORMAT_X8B8G8R8_UNORM: return (FOURCC('R', 'X'));
	default: return (0);
	}
#undef FOURCC
}

static bool
load_egl(struct egl_scanout *s)
{
	void (*(*get_proc)(const char *))(void);

	s->library = dlopen("libEGL.so.1", RTLD_NOW | RTLD_LOCAL);
	if (s->library == NULL)
		return (false);
	get_proc = dlsym(s->library, "eglGetProcAddress");
	if (get_proc == NULL)
		return (false);
#define EGL_LOAD(field, name) do { \
	s->field = (__typeof__(s->field))dlsym(s->library, name); \
	if (s->field == NULL) return (false); \
} while (0)
	EGL_LOAD(current_display, "eglGetCurrentDisplay");
	EGL_LOAD(current_context, "eglGetCurrentContext");
	EGL_LOAD(current_surface, "eglGetCurrentSurface");
	EGL_LOAD(query_api, "eglQueryAPI");
	EGL_LOAD(query_string, "eglQueryString");
	EGL_LOAD(query_context, "eglQueryContext");
	EGL_LOAD(choose_config, "eglChooseConfig");
	EGL_LOAD(bind_api, "eglBindAPI");
	EGL_LOAD(create_context, "eglCreateContext");
	EGL_LOAD(destroy_context, "eglDestroyContext");
	EGL_LOAD(make_current, "eglMakeCurrent");
#undef EGL_LOAD
#define PROC_LOAD(field, name) do { \
	s->field = (__typeof__(s->field))get_proc(name); \
	if (s->field == NULL) return (false); \
} while (0)
	PROC_LOAD(create_image, "eglCreateImageKHR");
	PROC_LOAD(destroy_image, "eglDestroyImageKHR");
	PROC_LOAD(gen_textures, "glGenTextures");
	PROC_LOAD(bind_texture, "glBindTexture");
	PROC_LOAD(image_target, "glEGLImageTargetTexture2DOES");
	PROC_LOAD(gen_framebuffers, "glGenFramebuffers");
	PROC_LOAD(bind_framebuffer, "glBindFramebuffer");
	PROC_LOAD(framebuffer_texture, "glFramebufferTexture2D");
	PROC_LOAD(check_framebuffer, "glCheckFramebufferStatus");
	PROC_LOAD(pixel_store, "glPixelStorei");
	PROC_LOAD(read_pixels, "glReadPixels");
	PROC_LOAD(get_error, "glGetError");
#undef PROC_LOAD
	return (true);
}

static struct egl_binding
save_binding(struct egl_scanout *s)
{
	return ((struct egl_binding){
	    .display = s->current_display(), .context = s->current_context(),
	    .draw = s->current_surface(EGL_DRAW), .read = s->current_surface(EGL_READ),
	    .api = s->query_api() });
}

static bool
restore_binding(struct egl_scanout *s, const struct egl_binding *old)
{
	if (!s->make_current(s->display, NULL, NULL, NULL))
		return (false);
	if (!s->bind_api(old->api))
		return (false);
	return (old->context == NULL ||
	    s->make_current(old->display, old->draw, old->read, old->context));
}

static bool
bind_scanout(struct egl_scanout *s, const struct egl_binding *old)
{
	if (!s->bind_api(s->api) ||
	    !s->make_current(s->display, NULL, NULL, s->context)) {
		s->bind_api(old->api);
		return (false);
	}
	return (true);
}

static bool
create_context(struct egl_scanout *s, const struct egl_binding *old,
    const char *extensions)
{
	const int es_attrs[] = { EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE };
	const int gl_attrs[] = { EGL_NONE };
	void *config = NULL;
	int config_id, count;

	if (!s->query_context(s->display, old->context, EGL_CONFIG_ID, &config_id))
		return (false);
	if (config_id != 0) {
		const int attrs[] = { EGL_CONFIG_ID, config_id, EGL_NONE };
		if (!s->choose_config(s->display, attrs, &config, 1, &count) || count != 1)
			return (false);
	} else if (!has_extension(extensions, "EGL_KHR_no_config_context")) {
		return (false);
	}
	s->context = s->create_context(s->display, config, NULL,
	    s->api == EGL_OPENGL_ES_API ? es_attrs : gl_attrs);
	return (s->context != NULL);
}

struct egl_scanout *
egl_scanout_create(int fd, uint32_t format, uint32_t width, uint32_t height,
    uint32_t stride, uint32_t offset)
{
	struct egl_scanout *s;
	struct egl_binding old;
	const char *extensions;
	int attrs[] = { EGL_WIDTH, (int)width, EGL_HEIGHT, (int)height,
	    EGL_LINUX_DRM_FOURCC_EXT, (int)drm_format(format),
	    EGL_DMA_BUF_PLANE0_FD_EXT, fd, EGL_DMA_BUF_PLANE0_OFFSET_EXT, (int)offset,
	    EGL_DMA_BUF_PLANE0_PITCH_EXT, (int)stride,
	    EGL_NONE, 0, EGL_NONE, 0, EGL_NONE };
	bool complete;

	if (fd < 0 || attrs[5] == 0 || width == 0 || height == 0 ||
	    width > INT_MAX || height > INT_MAX || stride > INT_MAX ||
	    offset > INT_MAX || stride < (uint64_t)width * 4)
		return (NULL);
	s = calloc(1, sizeof(*s));
	if (s == NULL)
		return (NULL);
	if (!load_egl(s))
		goto fail;
	old = save_binding(s);
	s->display = old.display;
	s->api = old.api;
	s->width = width;
	s->height = height;
	if (s->display == NULL || old.context == NULL)
		goto fail;
	extensions = s->query_string(s->display, EGL_EXTENSIONS);
	if (!has_extension(extensions, "EGL_EXT_image_dma_buf_import"))
		goto fail;
	/* SET_SCANOUT_BLOB describes a linear layout, without modifier metadata. */
	if (has_extension(extensions, "EGL_EXT_image_dma_buf_import_modifiers")) {
		attrs[12] = EGL_DMA_BUF_MODIFIER_LO_EXT;
		attrs[14] = EGL_DMA_BUF_MODIFIER_HI_EXT;
	}
	s->image = s->create_image(s->display, NULL, EGL_LINUX_DMA_BUF_EXT, NULL, attrs);
	if (s->image == NULL || !create_context(s, &old, extensions) ||
	    !bind_scanout(s, &old))
		goto fail;
	s->gen_textures(1, &s->texture);
	s->bind_texture(GL_TEXTURE_2D, s->texture);
	s->image_target(GL_TEXTURE_2D, s->image);
	s->gen_framebuffers(1, &s->framebuffer);
	s->bind_framebuffer(GL_FRAMEBUFFER, s->framebuffer);
	s->framebuffer_texture(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D,
	    s->texture, 0);
	complete = s->check_framebuffer(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE &&
	    s->get_error() == 0;
	if (!restore_binding(s, &old) || !complete)
		goto fail;
	return (s);
fail:
	egl_scanout_destroy(s);
	return (NULL);
}

bool
egl_scanout_read(struct egl_scanout *s, uint32_t x, uint32_t y, uint32_t width,
    uint32_t height, void *pixels)
{
	struct egl_binding old;
	bool success;

	if (pixels == NULL || x >= s->width || y >= s->height ||
	    width == 0 || height == 0 || width > s->width - x || height > s->height - y)
		return (false);
	old = save_binding(s);
	if (!bind_scanout(s, &old))
		return (false);
	s->pixel_store(GL_PACK_ALIGNMENT, 1);
	s->read_pixels(x, y, width, height, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
	success = s->get_error() == 0;
	return (restore_binding(s, &old) && success);
}

void
egl_scanout_destroy(struct egl_scanout *s)
{
	if (s == NULL)
		return;
	/* GL objects belong exclusively to this context. The EGLImage retains
	 * the imported buffer after the caller closes the exported descriptor. */
	if (s->context != NULL)
		s->destroy_context(s->display, s->context);
	if (s->image != NULL)
		s->destroy_image(s->display, s->image);
	if (s->library != NULL)
		dlclose(s->library);
	free(s);
}
