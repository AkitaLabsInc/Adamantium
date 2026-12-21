/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * A small fixed GATT database for an encrypted ATT bearer. The service
 * supports long, reliable reads and writes and per-connection subscriptions.
 */
#include <sys/param.h>
#include <sys/endian.h>

#include <string.h>

#include "gatt_server.h"

#define LAST_HANDLE 7
#define SERVICE_TYPE 0x2800
#define CHARACTERISTIC_TYPE 0x2803
#define CCCD_TYPE 0x2902
#define VALUE_HANDLE 6
#define CCCD_HANDLE 7

/* UUIDs are transmitted least significant octet first over ATT. */
static const uint8_t service_uuid[16] = {
	0xb1,0x31,0x76,0xa4,0x03,0x61,0x43,0x96,0x9b,0x49,0xac,0x32,0x01,0xb0,0x7c,0xf8
};
static const uint8_t value_uuid[16] = {
	0xb1,0x31,0x76,0xa4,0x03,0x61,0x43,0x96,0x9b,0x49,0xac,0x32,0x02,0xb0,0x7c,0xf8
};
static const uint16_t types[LAST_HANDLE + 1] = {
	0, SERVICE_TYPE, CHARACTERISTIC_TYPE, 0x2a00,
	SERVICE_TYPE, CHARACTERISTIC_TYPE, 0, CCCD_TYPE
};
static const uint8_t name[] = "FreeBSD";

static size_t
attribute_uuid(uint16_t handle, uint8_t uuid[16])
{
	if (handle == VALUE_HANDLE) {
		memcpy(uuid, value_uuid, sizeof(value_uuid));
		return (16);
	}
	le16enc(uuid, types[handle]);
	return (2);
}

static size_t
attribute_value(const struct gatt_server *s, uint16_t handle, uint8_t *out)
{
	switch (handle) {
	case 1: le16enc(out, 0x1800); return (2);
	case 2: out[0] = 0x02; le16enc(out + 1, 3); le16enc(out + 3, 0x2a00); return (5);
	case 3: memcpy(out, name, sizeof(name) - 1); return (sizeof(name) - 1);
	case 4: memcpy(out, service_uuid, 16); return (16);
	case 5: out[0] = 0x3e; le16enc(out + 1, VALUE_HANDLE);
		memcpy(out + 3, value_uuid, 16); return (19);
	case VALUE_HANDLE: memcpy(out, s->value, s->value_len); return (s->value_len);
	case CCCD_HANDLE: le16enc(out, s->subscription); return (2);
	default: return (0);
	}
}

static size_t
error_reply(uint8_t op, uint16_t handle, uint8_t error, uint8_t *out)
{
	/* Commands and confirmations do not receive an ATT error response. */
	if ((op & 0x40) != 0 || op == 0x1e || op == 0x1b || op == 0x1d)
		return (0);
	out[0] = 1;
	out[1] = op;
	le16enc(out + 2, handle);
	out[4] = error;
	return (5);
}

static uint16_t
group_end(uint16_t handle)
{
	return (handle == 1 ? 3 : LAST_HANDLE);
}

void
gatt_server_init(struct gatt_server *s, uint16_t mtu, const uint8_t *value, size_t len)
{
	memset(s, 0, sizeof(*s));
	s->local_mtu = MAX(23, MIN(mtu, GATT_SERVER_MTU_MAX));
	s->mtu = 23;
	s->value_len = MIN(len, sizeof(s->value));
	if (s->value_len != 0)
		memcpy(s->value, value, s->value_len);
}

static size_t
discover(struct gatt_server *s, const uint8_t *p, size_t len, uint8_t *out)
{
	uint16_t start, end, type;
	uint8_t uuid[16], value[GATT_SERVER_VALUE_MAX];
	size_t total = 2, entry_size = 0, uuid_len, value_len, n;
	bool groups = p[0] == 0x10;

	if ((p[0] == 0x04 && len != 5) || (p[0] == 0x06 && len < 8) ||
	    ((p[0] == 0x08 || groups) && len != 7 && len != 21))
		return (error_reply(p[0], 0, 0x04, out));
	start = le16dec(p + 1);
	end = le16dec(p + 3);
	if (start == 0 || end < start)
		return (error_reply(p[0], start, 0x01, out));
	end = MIN(end, LAST_HANDLE);
	if (p[0] == 0x06) {
		type = le16dec(p + 5);
		total = 1;
		out[0] = 0x07;
		for (uint16_t handle = start; handle <= end; handle++) {
			if (types[handle] != type)
				continue;
			value_len = attribute_value(s, handle, value);
			if (value_len != len - 7 || memcmp(value, p + 7, value_len) != 0)
				continue;
			if (total + 4 > s->mtu)
				break;
			le16enc(out + total, handle);
			le16enc(out + total + 2, type == SERVICE_TYPE ? group_end(handle) : handle);
			total += 4;
		}
		return (total == 1 ? error_reply(p[0], start, 0x0a, out) : total);
	}
	if (groups && (len != 7 || le16dec(p + 5) != SERVICE_TYPE))
		return (error_reply(p[0], start, 0x10, out));
	out[0] = p[0] + 1;
	for (uint16_t handle = start; handle <= end; handle++) {
		uuid_len = attribute_uuid(handle, uuid);
		if (p[0] == 0x04) {
			n = uuid_len + 2;
			if (entry_size == 0) {
				entry_size = n;
				out[1] = uuid_len == 2 ? 1 : 2;
			}
			if (n != entry_size || total + n > s->mtu)
				break;
			le16enc(out + total, handle);
			memcpy(out + total + 2, uuid, uuid_len);
		} else {
			if (uuid_len != len - 5 || memcmp(uuid, p + 5, uuid_len) != 0)
				continue;
			value_len = attribute_value(s, handle, value);
			size_t prefix = groups ? 4 : 2;
			value_len = MIN(value_len, MIN((size_t)s->mtu - 2 - prefix, 255 - prefix));
			n = prefix + value_len;
			if (entry_size == 0) {
				entry_size = n;
				out[1] = entry_size;
			}
			if (n != entry_size || total + n > s->mtu)
				break;
			le16enc(out + total, handle);
			if (groups)
				le16enc(out + total + 2, group_end(handle));
			memcpy(out + total + prefix, value, value_len);
		}
		total += n;
	}
	return (total == 2 ? error_reply(p[0], start, 0x0a, out) : total);
}

static uint8_t
write_value(struct gatt_server *s, uint16_t handle, const uint8_t *value, size_t len)
{
	if (handle == CCCD_HANDLE) {
		if (len != 2 || (le16dec(value) & ~3) != 0)
			return (0x0d);
		s->subscription = le16dec(value);
		return (0);
	}
	if (handle != VALUE_HANDLE)
		return (0x03);
	if (len > sizeof(s->value))
		return (0x0d);
	memcpy(s->value, value, len);
	s->value_len = len;
	s->changed = true;
	return (0);
}

size_t
gatt_server_request(struct gatt_server *s, const uint8_t *p, size_t len,
    uint8_t out[GATT_SERVER_MTU_MAX])
{
	uint16_t handle, offset;
	uint8_t value[GATT_SERVER_VALUE_MAX], error;
	size_t n;

	if (p == NULL || len == 0)
		return (0);
	if (len > s->mtu)
		return (error_reply(p[0], 0, 0x04, out));
	switch (p[0]) {
	case 0x02:
		if (len != 3 || le16dec(p + 1) < 23)
			return (error_reply(p[0], 0, 0x04, out));
		s->mtu = MIN(s->local_mtu, le16dec(p + 1));
		out[0] = 0x03;
		le16enc(out + 1, s->local_mtu);
		return (3);
	case 0x04: case 0x06: case 0x08: case 0x10:
		return (discover(s, p, len, out));
	case 0x0a: case 0x0c:
		if (len != (p[0] == 0x0a ? 3 : 5))
			return (error_reply(p[0], 0, 0x04, out));
		handle = le16dec(p + 1);
		if (handle == 0 || handle > LAST_HANDLE)
			return (error_reply(p[0], handle, 0x01, out));
		offset = p[0] == 0x0c ? le16dec(p + 3) : 0;
		n = attribute_value(s, handle, value);
		if (offset > n)
			return (error_reply(p[0], handle, 0x07, out));
		n = MIN(n - offset, (size_t)s->mtu - 1);
		out[0] = p[0] + 1;
		memcpy(out + 1, value + offset, n);
		return (n + 1);
	case 0x12: case 0x52:
		if (len < 3)
			return (error_reply(p[0], 0, 0x04, out));
		handle = le16dec(p + 1);
		if (handle == 0 || handle > LAST_HANDLE)
			return (error_reply(p[0], handle, 0x01, out));
		error = write_value(s, handle, p + 3, len - 3);
		if (error != 0)
			return (error_reply(p[0], handle, error, out));
		out[0] = 0x13;
		return (p[0] == 0x12 ? 1 : 0);
	case 0x16: /* Prepare Write Request */
		if (len < 5)
			return (error_reply(p[0], 0, 0x04, out));
		handle = le16dec(p + 1);
		offset = le16dec(p + 3);
		if (handle == 0 || handle > LAST_HANDLE)
			return (error_reply(p[0], handle, 0x01, out));
		if (handle != VALUE_HANDLE)
			return (error_reply(p[0], handle, 0x03, out));
		n = len - 5;
		if (offset > (s->preparing ? s->prepared_len : s->value_len) ||
		    offset > sizeof(s->prepared) || n > sizeof(s->prepared) - offset)
			return (error_reply(p[0], handle, 0x07, out));
		if (!s->preparing) {
			s->prepared_len = offset == 0 ? 0 : s->value_len;
			memcpy(s->prepared, s->value, s->prepared_len);
			s->preparing = true;
		}
		memcpy(s->prepared + offset, p + 5, n);
		s->prepared_len = MAX(s->prepared_len, offset + n);
		memcpy(out, p, len);
		out[0] = 0x17;
		return (len);
	case 0x18: /* Execute Write Request */
		if (len != 2 || p[1] > 1)
			return (error_reply(p[0], 0, 0x04, out));
		if (s->preparing && p[1] == 1)
			(void)write_value(s, VALUE_HANDLE, s->prepared, s->prepared_len);
		memset(s->prepared, 0, sizeof(s->prepared));
		s->preparing = false;
		s->prepared_len = 0;
		out[0] = 0x19;
		return (1);
	case 0x1e: /* Handle Value Confirmation */
		if (len == 1)
			s->indication_pending = false;
		return (0);
	default:
		/* Responses are consumed by the client transaction path. */
		if ((p[0] & 1) != 0)
			return (0);
		return (error_reply(p[0], 0, 0x06, out));
	}
}

size_t
gatt_server_event(struct gatt_server *s, uint8_t out[GATT_SERVER_MTU_MAX])
{
	size_t n;

	if (!s->changed || s->subscription == 0 || s->indication_pending)
		return (0);
	out[0] = (s->subscription & 1) != 0 ? 0x1b : 0x1d;
	le16enc(out + 1, VALUE_HANDLE);
	n = MIN(s->value_len, (size_t)s->mtu - 3);
	memcpy(out + 3, s->value, n);
	s->changed = false;
	s->indication_pending = out[0] == 0x1d;
	return (n + 3);
}
