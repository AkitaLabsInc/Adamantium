/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _GEOM_HIBERNATE_H_
#define _GEOM_HIBERNATE_H_

#include <sys/bus.h>

/*
 * Internal GEOM hibernation storage description. The issuing consumer must
 * be the HIBERNATE class, on a directly attached GPT hibernation partition.
 * The disk's device busy reference belongs to the successful caller.
 */
enum g_hibernate_disk_type {
	G_HIBERNATE_DISK_NONE,
	G_HIBERNATE_DISK_VIRTIO_PCI
};

struct g_hibernate_virtio {
	struct resource_map common;
	struct resource_map notify;
	struct resource_map config;
	uint32_t notify_multiplier;
};

struct g_hibernate_disk {
	uint64_t offset;
	uint64_t length;
	uint32_t sector_size;
	uint8_t partition_id[16];
	enum g_hibernate_disk_type type;
	device_t device;
	struct g_hibernate_virtio virtio;
};

#endif
