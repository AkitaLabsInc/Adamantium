/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#ifndef _PCI_VIRTIO_BALLOON_H_
#define _PCI_VIRTIO_BALLOON_H_

#include <sys/types.h>
#include <stdbool.h>

bool pci_virtio_balloon_configure(size_t memsize);

#endif
