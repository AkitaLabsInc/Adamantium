/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _MACHINE_HIBERNATE_DMA_H_
#define _MACHINE_HIBERNATE_DMA_H_

#include <sys/bus.h>

struct hibernate_dma_guard;

bool hibernate_pci_dma_ready(device_t);
int hibernate_pci_dma_fence(device_t);
int hibernate_pci_dma_enable(device_t);

/* Driver suspension and the bus topology lock must precede quarantine. */
bool hibernate_dma_test_enabled(void);
int hibernate_dma_quiesce(struct hibernate_dma_guard **);
int hibernate_dma_restore(struct hibernate_dma_guard *);
/* Reapply the DMA fence after a cold boot, until PCI config restoration. */
int hibernate_dma_cold_resume(struct hibernate_dma_guard *);
int hibernate_dma_fingerprint(const uint8_t *, uint8_t *);

#endif
