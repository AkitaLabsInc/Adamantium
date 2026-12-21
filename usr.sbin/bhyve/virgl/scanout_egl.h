/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _BHYVE_SCANOUT_EGL_H_
#define _BHYVE_SCANOUT_EGL_H_

#include <stdbool.h>
#include <stdint.h>

struct egl_scanout;

/* Import a linear, single-plane DMA-BUF using the renderer's EGL display. */
struct egl_scanout *egl_scanout_create(int, uint32_t, uint32_t, uint32_t,
    uint32_t, uint32_t);
bool egl_scanout_read(struct egl_scanout *, uint32_t, uint32_t, uint32_t,
    uint32_t, void *);
void egl_scanout_destroy(struct egl_scanout *);

#endif
