/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * A fullscreen Wayland client for the bhyve desktop regression. Only real
 * input events arriving at this surface advance its visible state.
 */
#define _GNU_SOURCE
#include <sys/mman.h>

#include <err.h>
#include <linux/input-event-codes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>

#include "xdg-shell.h"

static struct wl_compositor *compositor;
static struct wl_shm *shm;
static struct xdg_wm_base *shell;
static struct wl_surface *surface;
static int width, height, x, y;
static unsigned int phase;
static bool key_down, button_down;

#ifndef CACHYOS_REUSE_BUFFERS
#define CACHYOS_REUSE_BUFFERS 0
#endif

/* Optional comparison with the original allocate-per-paint workload.
 * Keep at most two mappings, and never write to a compositor-owned one. */
struct frame {
	struct wl_buffer *buffer;
	uint32_t *pixel;
	int width, height;
	bool busy;
};
static struct frame frames[2];
static unsigned int reused;

static void
release(void *data, struct wl_buffer *buffer)
{
	struct frame *frame = data;

	if (frame != NULL)
		frame->busy = false;
	else
		wl_buffer_destroy(buffer);
}

static const struct wl_buffer_listener buffer_events = { .release = release };

static void
paint(struct wl_surface *target, int w, int h, uint32_t color)
{
	struct wl_shm_pool *pool;
	struct wl_buffer *buffer;
	struct frame *frame = NULL;
	uint32_t *pixel;
	int fd, size;

	if (w < 1 || w > 3840 || h < 1 || h > 2160)
		errx(1, "Unexpected surface size %dx%d", w, h);
	size = w * h * 4;
	if (CACHYOS_REUSE_BUFFERS && target == surface) {
		for (size_t i = 0; i < sizeof(frames) / sizeof(frames[0]); i++) {
			if (!frames[i].busy) {
				frame = &frames[i];
				break;
			}
		}
	}
	if (frame != NULL && frame->buffer != NULL) {
		if (frame->width == w && frame->height == h) {
			buffer = frame->buffer;
			pixel = frame->pixel;
			reused++;
			goto fill;
		}
		wl_buffer_destroy(frame->buffer);
		munmap(frame->pixel, frame->width * frame->height * 4);
	}
	fd = memfd_create("desktop-test", MFD_CLOEXEC);
	if (fd < 0 || ftruncate(fd, size) == -1)
		err(1, "memfd");
	pixel = mmap(NULL, size, PROT_WRITE, MAP_SHARED, fd, 0);
	if (pixel == MAP_FAILED)
		err(1, "mmap");
	pool = wl_shm_create_pool(shm, fd, size);
	close(fd);
	buffer = wl_shm_pool_create_buffer(pool, 0, w, h, w * 4,
	    WL_SHM_FORMAT_XRGB8888);
	wl_shm_pool_destroy(pool);
	wl_buffer_add_listener(buffer, &buffer_events, frame);
	if (frame != NULL)
		*frame = (struct frame){ buffer, pixel, w, h, false };
fill:
	for (int i = 0; i < w * h; i++)
		pixel[i] = color;
	if (frame == NULL)
		munmap(pixel, size);
	else
		frame->busy = true;
	wl_surface_attach(target, buffer, 0, 0);
	wl_surface_damage(target, 0, 0, w, h);
	wl_surface_commit(target);
}

static void
show(void)
{
	static const uint32_t colors[] = { 0x123456, 0x26b75e, 0xec8741 };

	paint(surface, width, height, colors[phase]);
	printf("CACHY_SURFACE %dx%d phase=%u\n", width, height, phase);
}

static void
motion(void *d, struct wl_pointer *p, uint32_t time, wl_fixed_t sx, wl_fixed_t sy)
{
	x = wl_fixed_to_int(sx);
	y = wl_fixed_to_int(sy);
}

static void
enter(void *d, struct wl_pointer *p, uint32_t serial, struct wl_surface *s,
    wl_fixed_t sx, wl_fixed_t sy)
{
	static struct wl_surface *cursor;

	motion(d, p, 0, sx, sy);
	if (cursor == NULL)
		cursor = wl_compositor_create_surface(compositor);
	wl_pointer_set_cursor(p, serial, cursor, 0, 0);
	paint(cursor, 16, 16, 0xe836ca);
}

static void
button(void *d, struct wl_pointer *p, uint32_t serial, uint32_t time,
    uint32_t code, uint32_t state)
{
	if (phase != 1 || code != BTN_LEFT)
		return;
	printf("CACHY_BUTTON %d,%d %u\n", x, y, state);
	if (abs(x - 3 * width / 4) > 5 || abs(y - height / 4) > 5)
		errx(1, "Incorrect tablet position");
	if (state == WL_POINTER_BUTTON_STATE_PRESSED)
		button_down = true;
	else if (button_down) {
		phase = 2;
		show();
	}
}

static uint64_t
monotonic_ns(void)
{
	struct timespec ts;

	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		err(1, "clock_gettime");
	return ((uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec);
}

static void
key(void *d, struct wl_keyboard *kbd, uint32_t serial, uint32_t time,
    uint32_t code, uint32_t state)
{
	static unsigned int paint_us[1024];
	static unsigned int sample;
	uint64_t start;
	FILE *out;

	if (phase == 2 && code == KEY_B && state == WL_KEYBOARD_KEY_STATE_RELEASED) {
		/* A distinct, ordered response identifies the matching input. */
		start = monotonic_ns();
		sample++;
		paint(surface, width, height, 0x34ac00 | (sample & 0xff));
		if (sample <= sizeof(paint_us) / sizeof(paint_us[0]))
			paint_us[sample - 1] = (monotonic_ns() - start) / 1000;
		/* The host limits each key to five seconds. Report progress
		 * to the local watchdog at most once every eight paints. */
		if ((sample % 8) == 1 && getenv("CACHY_TIMING") != NULL &&
		    write(4, ".", 1) != 1)
			err(1, "progress pipe");
		return;
	}
	if (phase == 2 && code == KEY_C && state == WL_KEYBOARD_KEY_STATE_RELEASED &&
	    sample > 0 && sample <= sizeof(paint_us) / sizeof(paint_us[0]) &&
	    getenv("CACHY_TIMING") != NULL) {
		/* Serial writes are expensive. Report only after all timed keys. */
		out = fdopen(3, "w");
		if (out == NULL)
			err(1, "timing stream");
		fprintf(out, "\nCACHY_BUFFER_REUSE enabled=%d hits=%u\n",
		    CACHYOS_REUSE_BUFFERS, reused);
		fprintf(out, "CACHY_PAINT_US");
		for (unsigned int i = 0; i < sample; i++)
			fprintf(out, " %u", paint_us[i]);
		fprintf(out, "\n");
		if (fclose(out) != 0)
			err(1, "timing report");
		if (write(4, ".", 1) != 1)
			err(1, "progress pipe");
		unsetenv("CACHY_TIMING");
		return;
	}
	if (phase != 0 || code != KEY_A)
		return;
	printf("CACHY_KEY %u %u\n", code, state);
	if (state == WL_KEYBOARD_KEY_STATE_PRESSED)
		key_down = true;
	else if (key_down) {
		phase = 1;
		show();
	}
}

static void
keymap(void *d, struct wl_keyboard *kbd, uint32_t fmt, int fd, uint32_t size)
{
	close(fd);
}

/* Bind version 1 of each interface. Unused events still need a listener. */
static void leave(void *d, struct wl_pointer *p, uint32_t n, struct wl_surface *s) {}
static void axis(void *d, struct wl_pointer *p, uint32_t t, uint32_t a, wl_fixed_t v) {}
static void focus(void *d, struct wl_keyboard *k, uint32_t n, struct wl_surface *s,
    struct wl_array *keys) {}
static void blur(void *d, struct wl_keyboard *k, uint32_t n, struct wl_surface *s) {}
static void modifiers(void *d, struct wl_keyboard *k, uint32_t n, uint32_t pressed,
    uint32_t latched, uint32_t locked, uint32_t group) {}
static void remove_global(void *d, struct wl_registry *reg, uint32_t name) {}

static void
capabilities(void *d, struct wl_seat *seat, uint32_t mask)
{
	static struct wl_pointer *pointer;
	static struct wl_keyboard *kbd;
	static const struct wl_pointer_listener ptr_events = {
		.enter = enter, .leave = leave, .motion = motion, .button = button,
		.axis = axis
	};
	static const struct wl_keyboard_listener key_events = {
		.keymap = keymap, .enter = focus, .leave = blur, .key = key,
		.modifiers = modifiers
	};

	if (pointer == NULL && (mask & WL_SEAT_CAPABILITY_POINTER)) {
		pointer = wl_seat_get_pointer(seat);
		wl_pointer_add_listener(pointer, &ptr_events, NULL);
	}
	if (kbd == NULL && (mask & WL_SEAT_CAPABILITY_KEYBOARD)) {
		kbd = wl_seat_get_keyboard(seat);
		wl_keyboard_add_listener(kbd, &key_events, NULL);
	}
}

static void
ping(void *d, struct xdg_wm_base *base, uint32_t serial)
{
	xdg_wm_base_pong(base, serial);
}

static void
global(void *d, struct wl_registry *reg, uint32_t name, const char *iface,
    uint32_t version)
{
	static const struct wl_seat_listener seat_events = { .capabilities = capabilities };
	static const struct xdg_wm_base_listener shell_events = { .ping = ping };

	if (strcmp(iface, "wl_compositor") == 0)
		compositor = wl_registry_bind(reg, name, &wl_compositor_interface, 1);
	else if (strcmp(iface, "wl_shm") == 0)
		shm = wl_registry_bind(reg, name, &wl_shm_interface, 1);
	else if (strcmp(iface, "wl_seat") == 0)
		wl_seat_add_listener(wl_registry_bind(reg, name, &wl_seat_interface, 1),
		    &seat_events, NULL);
	else if (strcmp(iface, "xdg_wm_base") == 0) {
		shell = wl_registry_bind(reg, name, &xdg_wm_base_interface, 1);
		xdg_wm_base_add_listener(shell, &shell_events, NULL);
	}
}

static void
resize(void *d, struct xdg_toplevel *top, int32_t w, int32_t h,
    struct wl_array *states)
{
	if (w > 0 && h > 0) {
		width = w;
		height = h;
	}
}

static void
configure(void *d, struct xdg_surface *s, uint32_t serial)
{
	xdg_surface_ack_configure(s, serial);
	show();
}

static void
quit(void *d, struct xdg_toplevel *top)
{
	exit(phase == 2 ? 0 : 1);
}

int
main(void)
{
	static const struct wl_registry_listener globals = { global, remove_global };
	static const struct xdg_surface_listener events = { .configure = configure };
	static const struct xdg_toplevel_listener top_events = {
		.configure = resize, .close = quit
	};
	struct wl_display *display;
	struct xdg_surface *xdg;
	struct xdg_toplevel *top;

	setlinebuf(stdout);
	display = wl_display_connect(NULL);
	if (display == NULL)
		err(1, "wl_display_connect");
	wl_registry_add_listener(wl_display_get_registry(display), &globals, NULL);
	if (wl_display_roundtrip(display) < 0 || !compositor || !shell || !shm)
		errx(1, "Missing Wayland globals");
	surface = wl_compositor_create_surface(compositor);
	xdg = xdg_wm_base_get_xdg_surface(shell, surface);
	xdg_surface_add_listener(xdg, &events, NULL);
	top = xdg_surface_get_toplevel(xdg);
	xdg_toplevel_add_listener(top, &top_events, NULL);
	xdg_toplevel_set_fullscreen(top, NULL);
	wl_surface_commit(surface);
	while (wl_display_dispatch(display) >= 0)
		continue;
	return (1);
}
