/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef PCI_VIRTIO_GPU_H
#define PCI_VIRTIO_GPU_H

#include <stddef.h>

struct vmctx;

size_t pci_virtio_gpu_configure(void);
int pci_virtio_gpu_reserve(struct vmctx *);

#endif
