/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Software hibernation transaction shared with the ACPI suspend path.
 */
#ifndef _MACHINE_HIBERNATE_STORAGE_H_
#define _MACHINE_HIBERNATE_STORAGE_H_

struct susppcb;

bool hibernate_storage_supported(void);
void hibernate_storage_set_dma_available(bool);
int hibernate_storage_begin(uint64_t);
/* Called after device suspension and platform DMA fencing. */
int hibernate_storage_prepare(void);
/* Called on the BSP, with interrupts and all other CPUs suspended. */
int hibernate_storage_capture(struct susppcb *);
/* Called before returning to normal device and filesystem operation. */
int hibernate_storage_finish(bool);

#endif
