/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _HIBERNATE_EFI_H_
#define _HIBERNATE_EFI_H_

#include <machine/hibernate_image.h>

uint64_t hibernate_hardware_signature(void);
int hibernate_firmware_ranges(const void *, UINTN, UINTN,
    struct hibernate_memory_range *, size_t *);
void hibernate_auto_resume(void);
void hibernate_connect_storage(void);

#endif
