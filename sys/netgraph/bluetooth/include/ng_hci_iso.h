/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Bluetooth LE HCI ISO framing, stream state and controller credit accounting.
 */
#ifndef _NETGRAPH_BLUETOOTH_NG_HCI_ISO_H_
#define _NETGRAPH_BLUETOOTH_NG_HCI_ISO_H_

#include <sys/endian.h>
#include <sys/errno.h>
#include <sys/types.h>
#include <netgraph/bluetooth/include/ng_hci.h>
#ifndef _KERNEL
#include <stdbool.h>
#include <string.h>
#endif

#define NG_HCI_ISO_FIRST 0
#define NG_HCI_ISO_CONT 1
#define NG_HCI_ISO_COMPLETE 2
#define NG_HCI_ISO_LAST 3
#define NG_HCI_ISO_MAX_HEADER 13
#define NG_HCI_ISO_MAX_STREAMS 64
#define NG_HCI_ISO_TX 1
#define NG_HCI_ISO_RX 2

#define NG_HCI_OCF_LE_SET_CIG_PARAMETERS 0x0062
#define NG_HCI_OCF_LE_SET_CIG_PARAMETERS_TEST 0x0063
#define NG_HCI_OCF_LE_CREATE_CIS 0x0064
#define NG_HCI_OCF_LE_REMOVE_CIG 0x0065
#define NG_HCI_OCF_LE_ACCEPT_CIS_REQUEST 0x0066
#define NG_HCI_OCF_LE_REJECT_CIS_REQUEST 0x0067
#define NG_HCI_OCF_LE_SETUP_ISO_DATA_PATH 0x006e
#define NG_HCI_OCF_LE_REMOVE_ISO_DATA_PATH 0x006f
#define NG_HCI_OCF_LE_SET_HOST_FEATURE 0x0074
#define NG_HCI_LE_HOST_FEATURE_ISO 32
#define NG_HCI_LE_FEATURE_CIS_CENTRAL (1ULL << 28)
#define NG_HCI_LE_FEATURE_CIS_PERIPHERAL (1ULL << 29)
#define NG_HCI_LE_EVENT_MASK_CIS ((1ULL << 24) | (1ULL << 25))
#define NG_HCI_LE_EVENT_MASK_CIS_NEW ((1ULL << 41) | (1ULL << 57))
#define NG_HCI_OCF_LE_SETUP_ISO_DATA_PATH_V2 0x00ab

#define NG_HCI_LEEV_CIS_ESTABLISHED 0x19
#define NG_HCI_LEEV_CIS_REQUEST 0x1a
#define NG_HCI_LEEV_CIS_ESTABLISHED_V2 0x2a
#define NG_HCI_LEEV_CIS_ESTABLISHED_V3 0x3a

/* Host-order snapshot of a single ISO stream and shared controller credits. */
#define NGM_HCI_NODE_GET_ISO_INFO 121
#define NGM_HCI_NODE_GET_ISO_CIGS 122
#define NG_HCI_ISO_CIG_COUNT 240
struct ng_hci_iso_cigs {
	uint8_t allocated[NG_HCI_ISO_CIG_COUNT / 8];
};
struct ng_hci_iso_info {
	uint16_t handle, packet_length, total, free, pending, remaining;
	uint8_t paths, fragmented;
};

struct ng_hci_iso_packet {
	uint16_t handle, load_length, fragment_length, sdu_length, sequence;
	uint32_t timestamp;
	uint8_t boundary, status;
	bool timestamp_present;
};

/* The packet indicator and up to 12 header bytes are contiguous. The
 * packet payload itself may reside in a chain of mbufs. */
static inline int
ng_hci_iso_decode(const uint8_t *header, size_t header_len, size_t packet_len,
    bool transmitting, struct ng_hci_iso_packet *result)
{
	struct ng_hci_iso_packet p = {0};
	uint16_t handle, length, sdu;
	size_t offset = 5;

	if (header_len < offset || packet_len < offset || header[0] != NG_HCI_ISO_DATA_PKT)
		return (EINVAL);
	handle = le16dec(header + 1);
	length = le16dec(header + 3);
	p.handle = handle & 0x0fff;
	p.boundary = (handle >> 12) & 3;
	p.timestamp_present = (handle & 0x4000) != 0;
	p.load_length = length & NG_HCI_ISO_PKT_SIZE;
	if ((handle & 0x8000) != 0 || (length & 0xc000) != 0 || p.handle > 0x0eff ||
	    p.load_length != packet_len - offset)
		return (EINVAL);
	if (p.boundary == NG_HCI_ISO_FIRST || p.boundary == NG_HCI_ISO_COMPLETE) {
		if (p.timestamp_present) {
			if (header_len < offset + 4 || packet_len < offset + 4)
				return (EMSGSIZE);
			p.timestamp = le32dec(header + offset);
			offset += 4;
		}
		if (header_len < offset + 4 || packet_len < offset + 4)
			return (EMSGSIZE);
		p.sequence = le16dec(header + offset);
		sdu = le16dec(header + offset + 2);
		p.sdu_length = sdu & 0x0fff;
		p.status = sdu >> 14;
		offset += 4;
		if ((sdu & 0x3000) != 0 || p.status == 3 || (transmitting && p.status != 0))
			return (EINVAL);
		p.fragment_length = packet_len - offset;
		if (p.fragment_length > p.sdu_length ||
		    (p.status == 2 && (p.boundary != NG_HCI_ISO_COMPLETE || p.sdu_length != 0)) ||
		    (p.boundary == NG_HCI_ISO_COMPLETE && p.status == 0 &&
		    p.fragment_length != p.sdu_length) ||
		    (p.boundary == NG_HCI_ISO_FIRST && p.fragment_length >= p.sdu_length))
			return (EINVAL);
	} else {
		if (p.timestamp_present)
			return (EINVAL);
		p.fragment_length = p.load_length;
	}
	*result = p;
	return (0);
}

struct ng_hci_iso_stream {
	uint16_t handle, pending, remaining;
	uint8_t paths;
	bool used, fragmented;
};

struct ng_hci_iso_state {
	uint16_t packet_length, total, free;
	struct ng_hci_iso_cigs cigs;
	struct ng_hci_iso_stream streams[NG_HCI_ISO_MAX_STREAMS];
};

static inline int
ng_hci_iso_cig_update(struct ng_hci_iso_state *state, uint8_t id, bool allocated)
{
	if (id >= NG_HCI_ISO_CIG_COUNT)
		return (EINVAL);
	if (allocated)
		state->cigs.allocated[id / 8] |= 1U << (id % 8);
	else
		state->cigs.allocated[id / 8] &= ~(1U << (id % 8));
	return (0);
}

static inline struct ng_hci_iso_stream *
ng_hci_iso_find(struct ng_hci_iso_state *state, uint16_t handle)
{
	for (unsigned int i = 0; i < NG_HCI_ISO_MAX_STREAMS; i++)
		if (state->streams[i].used && state->streams[i].handle == handle)
			return (&state->streams[i]);
	return (NULL);
}

static inline int
ng_hci_iso_buffers(struct ng_hci_iso_state *state, uint16_t length, uint16_t count)
{
	unsigned int pending = 0;

	if (length > NG_HCI_ISO_PKT_SIZE || (length == 0) != (count == 0))
		return (EINVAL);
	for (unsigned int i = 0; i < NG_HCI_ISO_MAX_STREAMS; i++)
		pending += state->streams[i].pending;
	if (pending > count)
		return (EBUSY);
	state->packet_length = length;
	state->total = count;
	state->free = count - pending;
	return (0);
}

static inline int
ng_hci_iso_established(struct ng_hci_iso_state *state, uint16_t handle)
{
	if (handle > 0x0eff)
		return (EINVAL);
	if (ng_hci_iso_find(state, handle) != NULL)
		return (EALREADY);
	for (unsigned int i = 0; i < NG_HCI_ISO_MAX_STREAMS; i++) {
		if (state->streams[i].used)
			continue;
		state->streams[i] = (struct ng_hci_iso_stream){ .handle = handle, .used = true };
		return (0);
	}
	return (ENOSPC);
}

/* LE CIS Established versions 1 through 3 have a common status and handle. */
static inline int
ng_hci_iso_cis_event(struct ng_hci_iso_state *state, uint8_t subevent,
    const uint8_t *data, size_t len)
{
	size_t expected;

	switch (subevent) {
	case NG_HCI_LEEV_CIS_ESTABLISHED:
		expected = 28;
		break;
	case NG_HCI_LEEV_CIS_ESTABLISHED_V2:
		expected = 42;
		break;
	case NG_HCI_LEEV_CIS_ESTABLISHED_V3:
		expected = 50;
		break;
	default:
		return (EOPNOTSUPP);
	}
	if (len != expected)
		return (EINVAL);
	if (data[0] != 0)
		return (0);
	if (le16dec(data + 1) > 0x0eff)
		return (EINVAL);
	return (ng_hci_iso_established(state, le16dec(data + 1)));
}

static inline int
ng_hci_iso_set_path(struct ng_hci_iso_state *state, uint16_t handle,
    uint8_t directions, bool enable)
{
	struct ng_hci_iso_stream *stream = ng_hci_iso_find(state, handle);

	if (stream == NULL)
		return (ENOENT);
	if (directions == 0 || (directions & ~(NG_HCI_ISO_TX | NG_HCI_ISO_RX)) != 0)
		return (EINVAL);
	if (enable)
		stream->paths |= directions;
	else {
		stream->paths &= ~directions;
		if ((directions & NG_HCI_ISO_TX) != 0) {
			stream->remaining = 0;
			stream->fragmented = false;
		}
	}
	return (0);
}

/* Validate a transmit fragment without consuming a credit until the driver
 * has accepted it. The caller serializes access to the controller state. */
static inline int
ng_hci_iso_tx_prepare(struct ng_hci_iso_state *state, const struct ng_hci_iso_packet *p,
    struct ng_hci_iso_stream *next)
{
	struct ng_hci_iso_stream *stream = ng_hci_iso_find(state, p->handle);

	if (stream == NULL || (stream->paths & NG_HCI_ISO_TX) == 0)
		return (ENOTCONN);
	if (state->packet_length == 0 || p->load_length > state->packet_length)
		return (EMSGSIZE);
	if (state->free == 0)
		return (EAGAIN);
	*next = *stream;
	switch (p->boundary) {
	case NG_HCI_ISO_FIRST:
	case NG_HCI_ISO_COMPLETE:
		if (stream->fragmented)
			return (EPROTO);
		next->remaining = p->sdu_length - p->fragment_length;
		next->fragmented = p->boundary == NG_HCI_ISO_FIRST;
		break;
	case NG_HCI_ISO_CONT:
	case NG_HCI_ISO_LAST:
		if (!stream->fragmented || p->fragment_length > stream->remaining)
			return (EPROTO);
		next->remaining -= p->fragment_length;
		if ((p->boundary == NG_HCI_ISO_LAST) != (next->remaining == 0))
			return (EPROTO);
		next->fragmented = next->remaining != 0;
		break;
	default:
		return (EINVAL);
	}
	return (0);
}

static inline void
ng_hci_iso_tx_commit(struct ng_hci_iso_state *state, struct ng_hci_iso_stream *next)
{
	struct ng_hci_iso_stream *stream = ng_hci_iso_find(state, next->handle);

	*stream = *next;
	stream->pending++;
	state->free--;
}

static inline bool
ng_hci_iso_completed(struct ng_hci_iso_state *state, uint16_t handle, uint16_t count)
{
	struct ng_hci_iso_stream *stream = ng_hci_iso_find(state, handle);

	if (stream == NULL)
		return (false);
	if (count > stream->pending)
		count = stream->pending;
	stream->pending -= count;
	state->free += count;
	return (true);
}

static inline bool
ng_hci_iso_disconnect(struct ng_hci_iso_state *state, uint16_t handle)
{
	struct ng_hci_iso_stream *stream = ng_hci_iso_find(state, handle);

	if (stream == NULL)
		return (false);
	state->free += stream->pending;
	memset(stream, 0, sizeof(*stream));
	return (true);
}

#endif
