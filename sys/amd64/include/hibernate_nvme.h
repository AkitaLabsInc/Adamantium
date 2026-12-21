/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _MACHINE_HIBERNATE_NVME_H_
#define _MACHINE_HIBERNATE_NVME_H_

#include <machine/hibernate_image.h>

struct g_hibernate_disk;
struct hibernate_nvme;

size_t hibernate_nvme_workspace_size(void);
int hibernate_nvme_prepare(struct hibernate_nvme **, uint64_t, size_t,
    const struct g_hibernate_disk *);
int hibernate_nvme_start(struct hibernate_nvme *);
const struct hibernate_image_io *hibernate_nvme_io(struct hibernate_nvme *);
/* Stop and reset the controller before releasing the DMA workspace. */
int hibernate_nvme_stop(struct hibernate_nvme *);

#endif
