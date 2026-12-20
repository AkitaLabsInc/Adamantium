/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#ifndef _PCI_IVSHMEM_H_
#define _PCI_IVSHMEM_H_

#include <sys/types.h>

struct vmctx;

size_t pci_ivshmem_configure(void);
int pci_ivshmem_reserve(struct vmctx *ctx);

#endif
