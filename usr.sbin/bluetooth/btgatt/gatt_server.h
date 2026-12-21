/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _BTGATT_GATT_SERVER_H_
#define _BTGATT_GATT_SERVER_H_

#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>

#define GATT_SERVER_VALUE_MAX 512
#define GATT_SERVER_MTU_MAX 517

struct gatt_server {
	uint16_t mtu, local_mtu, subscription;
	uint8_t value[GATT_SERVER_VALUE_MAX], prepared[GATT_SERVER_VALUE_MAX];
	size_t value_len, prepared_len;
	bool preparing, indication_pending, changed;
};

void gatt_server_init(struct gatt_server *, uint16_t, const uint8_t *, size_t);
/* Produce at most one response, then a separately scheduled server event. */
size_t gatt_server_request(struct gatt_server *, const uint8_t *, size_t,
    uint8_t [GATT_SERVER_MTU_MAX]);
size_t gatt_server_event(struct gatt_server *, uint8_t [GATT_SERVER_MTU_MAX]);

#endif
