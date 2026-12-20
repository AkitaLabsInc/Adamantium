/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#include <assert.h>
#include "le.c"

int timeout = 1;
static uint8_t pending_event[sizeof(ng_hci_event_pkt_t) + NG_HCI_EVENT_PKT_SIZE];
static int event_length, event_reads, expected_ocf, request_length;
static uint8_t expected_request[16];

int64_t
hci_now(void)
{
	return (100);
}

int
hci_recv_until(int fd __unused, char *buf, int *size, int64_t deadline)
{
	assert(deadline == 1100 && *size >= event_length);
	assert(event_reads < 3);
	memcpy(buf, pending_event, event_length);
	*size = event_length;
	if (event_reads++ == 0)
		((uint8_t *)buf)[5] ^= 1;
	return (OK);
}

int
hci_request(int s __unused, int opcode, const char *cp, int cp_size,
    char *rp, int *rp_size)
{
	assert(opcode == NG_HCI_OPCODE(NG_HCI_OGF_LE, expected_ocf));
	assert(cp_size == request_length);
	assert(memcmp(cp, expected_request, cp_size) == 0);
	assert(*rp_size >= 1);
	rp[0] = 0;
	*rp_size = 1;
	return (OK);
}

const char *
hci_status2str(int status __unused)
{
	return ("mock status");
}

const char *
hci_le_features2str(uint8_t *features __unused, char *buf, int size)
{
	assert(size >= 5);
	memcpy(buf, "test", 5);
	return (buf);
}

static void
expect_command(int ocf, const uint8_t *data, size_t size)
{
	expected_ocf = ocf;
	request_length = size;
	memcpy(expected_request, data, size);
}

static void
make_event(uint8_t subevent, const void *payload, size_t size)
{
	ng_hci_event_pkt_t *event = (void *)pending_event;
	ng_hci_le_ep *meta = (void *)(event + 1);

	assert(size + sizeof(*meta) <= NG_HCI_EVENT_PKT_SIZE);
	event->type = NG_HCI_EVENT_PKT;
	event->event = NG_HCI_EVENT_LE;
	event->length = size + sizeof(*meta);
	meta->subevent_code = subevent;
	memcpy(meta + 1, payload, size);
	event_length = sizeof(*event) + event->length;
	event_reads = 0;
}

int
main(void)
{
	ng_hci_le_read_all_remote_features_ep features = {
	    .connection_handle = htole16(0x123), .max_remote_page = 1,
	    .max_valid_page = 1 };
	ng_hci_le_phy_update_complete_ep phy = { .connection_handle = htole16(0x123),
	    .tx_phy = NG_HCI_LE_PHY_HDT, .rx_phy = NG_HCI_LE_PHY_HDT };

	expect_command(NG_HCI_OCF_LE_SET_HDT_DEFAULT_PARAMETERS,
	    (const uint8_t[]){2, 0, 7, 0}, 4);
	assert(le_set_hdt_defaults(0, 3, (char *[]){"128", "auto", "7"}) == OK);
	assert(le_set_hdt_defaults(0, 3, (char *[]){"96", "auto", "7"}) == USAGE);
	expect_command(NG_HCI_OCF_LE_SET_HDT_DEFAULT_PARAMETERS,
	    (const uint8_t[]){1, 2, 0x1f, 0}, 4);
	assert(le_set_hdt_defaults(0, 3, (char *[]){"64", "1", "31"}) == OK);
	assert(le_set_hdt_defaults(0, 3, (char *[]){"128", "auto", "32"}) == USAGE);
	expect_command(NG_HCI_OCF_LE_SET_PHY,
	    (const uint8_t[]){0x23, 1, 0, 16, 16, 0xfc, 2}, 7);
	make_event(NG_HCI_LEEV_PHY_UPDATE_COMPLETE, &phy, sizeof(phy));
	assert(le_set_phy(0, 8, (char *[]){"0x123", "hdt", "--hdt-rates", "31",
	    "--hdt-mic", "64", "--hdt-format", "1"}) == OK);
	assert(event_reads == 2);
	assert(le_set_phy(0, 4, (char *[]){"0x123", "2m", "--hdt-rates", "1"}) == USAGE);
	expect_command(NG_HCI_OCF_LE_READ_ALL_REMOTE_FEATURES,
	    (const uint8_t[]){0x23, 1, 2}, 3);
	features.features[9] = 0x20;
	make_event(NG_HCI_LEEV_READ_ALL_REMOTE_FEATURES_COMPL, &features, sizeof(features));
	assert(le_read_all_remote_features(0, 2, (char *[]){"0x123", "2"}) == OK);
	assert(event_reads == 2);
	features.max_valid_page = 11;
	make_event(NG_HCI_LEEV_READ_ALL_REMOTE_FEATURES_COMPL, &features, sizeof(features));
	assert(le_read_all_remote_features(0, 2, (char *[]){"0x123", "2"}) == ERROR);
	assert(le_read_all_remote_features(0, 2, (char *[]){"0x123", "11"}) == USAGE);
	assert(sizeof(features) == 253);
	puts("Core 7.0 HCI HDT and remote feature-page checks passed");
	return (0);
}
