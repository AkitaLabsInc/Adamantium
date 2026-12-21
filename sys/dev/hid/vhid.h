/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Userspace-backed HID input transport.
 */
#ifndef _DEV_HID_VHID_H_
#define _DEV_HID_VHID_H_

#include <sys/types.h>
#include <sys/ioccom.h>

#define VHID_MAX_DESCRIPTOR 512
#define VHID_MAX_REPORT 513

/* One HID device per open file description. Write one complete input
 * report per write(2), including its report ID if the descriptor uses IDs. */
struct vhid_create {
	uint16_t descriptor_length;
	uint16_t vendor;
	uint16_t product;
	uint16_t version;
	char name[80];
	char serial[80];
	uint8_t descriptor[VHID_MAX_DESCRIPTOR];
};

struct vhid_input_size {
	uint16_t report_id;
	uint16_t size;	/* Payload bytes, excluding the optional ID. */
};

#define VHID_CREATE _IOW('V', 0x70, struct vhid_create)
#define VHID_GET_INPUT_SIZE _IOWR('V', 0x71, struct vhid_input_size)

#endif
