/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Exercise the native HCI and L2CAP event paths with an isolated Netgraph
 * controller and the public raw HCI link-state ioctl.
 */
#include <sys/param.h>
#include <sys/endian.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/time.h>
#define L2CAP_SOCKET_CHECKED 1
#include <bluetooth.h>
#include <err.h>
#include <errno.h>
#include <netgraph.h>
#include <netgraph/ng_message.h>
#include <netgraph/bluetooth/include/ng_hci.h>
#include <netgraph/bluetooth/include/ng_l2cap.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define CHECK(expr) do { \
	if (!(expr)) \
		errx(1, "line %d: %s (errno %d)", __LINE__, #expr, errno); \
} while (0)

static int cs, ds, hci;
static char path[NG_PATHSIZ];

static void
make_peer(const char *source, const char *type, const char *ours, const char *peer)
{
	struct ngm_mkpeer mp = {0};

	strlcpy(mp.type, type, sizeof(mp.type));
	strlcpy(mp.ourhook, ours, sizeof(mp.ourhook));
	strlcpy(mp.peerhook, peer, sizeof(mp.peerhook));
	CHECK(NgSendMsg(cs, source, NGM_GENERIC_COOKIE, NGM_MKPEER, &mp, sizeof(mp)) >= 0);
}

static int
inject_event(uint8_t event, const void *data, size_t len)
{
	uint8_t buf[sizeof(ng_hci_event_pkt_t) + NG_HCI_EVENT_PKT_SIZE];
	ng_hci_event_pkt_t header = { .type = NG_HCI_EVENT_PKT, .event = event,
	    .length = len };

	CHECK(len <= NG_HCI_EVENT_PKT_SIZE);
	memcpy(buf, &header, sizeof(header));
	memcpy(buf + sizeof(header), data, len);
	return (NgSendData(ds, "controller", buf, sizeof(header) + len));
}

static void
send_event(uint8_t event, const void *data, size_t len)
{
	CHECK(inject_event(event, data, len) >= 0);
}

static void
send_le(uint8_t subevent, const void *data, size_t len)
{
	uint8_t payload[NG_HCI_EVENT_PKT_SIZE];

	CHECK(len < sizeof(payload));
	payload[0] = subevent;
	memcpy(payload + 1, data, len);
	send_event(NG_HCI_EVENT_LE, payload, len + 1);
}

static void
command_complete(uint16_t opcode, const void *result, size_t len)
{
	ng_hci_command_compl_ep ep = { .num_cmd_pkts = 1, .opcode = htole16(opcode) };
	uint8_t payload[NG_HCI_EVENT_PKT_SIZE];

	CHECK(len <= sizeof(payload) - sizeof(ep));
	memcpy(payload, &ep, sizeof(ep));
	memcpy(payload + sizeof(ep), result, len);
	send_event(NG_HCI_EVENT_COMMAND_COMPL, payload, sizeof(ep) + len);
}

static void
expect_command(uint16_t opcode, const void *params, size_t len)
{
	uint8_t buf[256];
	char hook[NG_HOOKSIZ];
	ng_hci_cmd_pkt_t header;
	int n = NgRecvData(ds, buf, sizeof(buf), hook);

	CHECK(n == (int)(sizeof(header) + len) && strcmp(hook, "controller") == 0);
	memcpy(&header, buf, sizeof(header));
	CHECK(header.type == NG_HCI_CMD_PKT && le16toh(header.opcode) == opcode &&
	    header.length == len && memcmp(buf + sizeof(header), params, len) == 0);
}

static struct ng_hci_le_link_info
get_link(uint16_t handle, uint16_t required)
{
	struct ng_hci_le_link_info info;

	for (int i = 0; i < 100; i++) {
		memset(&info, 0, sizeof(info));
		info.connection_handle = handle;
		if (ioctl(hci, SIOC_HCI_RAW_NODE_GET_LE_LINK_INFO, &info) == 0 &&
		    (info.valid & required) == required)
			return (info);
		usleep(10000);
	}
	errx(1, "link %u did not report requested state %#x", handle, required);
}

static unsigned int
l2cap_connections(void)
{
	struct ng_mesg *msg;
	ng_l2cap_node_con_list_ep *list;
	unsigned int count;
	int token;

	token = NgSendMsg(cs, ".:controller.acl", NGM_L2CAP_COOKIE,
	    NGM_L2CAP_NODE_GET_CON_LIST, NULL, 0);
	CHECK(token >= 0);
	CHECK(NgAllocRecvMsg(cs, &msg, NULL) >= 0);
	CHECK(msg->header.token == (uint32_t)token &&
	    msg->header.arglen >= sizeof(*list));
	list = (void *)msg->data;
	count = list->num_connections;
	if (count != 0) {
		const ng_l2cap_node_con_ep *con = (const void *)(list + 1);

		CHECK(count == 1 && msg->header.arglen == sizeof(*list) + sizeof(*con));
		CHECK(con->state == NG_L2CAP_CON_OPEN && con->con_handle == 0x42);
	}
	free(msg);
	return (count);
}

int
main(void)
{
	struct sockaddr_hci addr = { .hci_len = sizeof(addr), .hci_family = AF_BLUETOOTH };
	struct ngm_connect raw = { .path = "btsock_hci_raw:", .ourhook = "raw" };
	struct timeval timeout = { .tv_sec = 3 };
	struct ng_hci_le_link_info info;
	ng_hci_le_connection_complete_ep connection = { .handle = htole16(0x42),
	    .role = 1, .address = {{1, 2, 3, 4, 5, 6}}, .interval = htole16(8),
	    .supervision_timeout = htole16(100) };
	ng_hci_le_phy_update_complete_ep phy = { .connection_handle = htole16(0x42),
	    .tx_phy = NG_HCI_LE_PHY_HDT, .rx_phy = NG_HCI_LE_PHY_HDT };
	ng_hci_le_data_length_change_ep_v2 limits = { .v1 = {
	    .connection_handle = htole16(0x42), .max_tx_octets = htole16(100),
	    .max_tx_time = htole16(1000), .max_rx_octets = htole16(200),
	    .max_rx_time = htole16(2000) }, .phys = 1 };
	ng_hci_le_remote_conn_param_ep request = { .connection_handle = htole16(0x42),
	    .interval_min = htole16(6), .interval_max = htole16(12),
	    .timeout = htole16(100) };
	ng_hci_le_remote_conn_param_reply_cp accepted = { .connection_handle = htole16(0x42),
	    .interval_min = htole16(6), .interval_max = htole16(12), .timeout = htole16(100) };
	ng_hci_le_remote_conn_param_neg_reply_cp rejected = {
	    .connection_handle = htole16(0x42), .reason = 0x3b };
	ng_hci_discon_compl_ep disconnect = { .con_handle = htole16(0x42), .reason = 0x13 };
	uint16_t opcode;
	const uint8_t success[] = {0, 0x42, 0};
	bool disconnected = false;

	CHECK(NgMkSockNode(NULL, &cs, &ds) == 0);
	CHECK(setsockopt(cs, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) == 0);
	CHECK(setsockopt(ds, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) == 0);
	make_peer(".", NG_HCI_NODE_TYPE, "controller", "drv");
	CHECK(NgNameNode(cs, ".:controller", "le_link_test_%d", getpid()) >= 0);
	make_peer(".:controller", NG_L2CAP_NODE_TYPE, "acl", NG_L2CAP_HOOK_HCI);
	snprintf(addr.hci_node, sizeof(addr.hci_node), "le_link_test_%d", getpid());
	snprintf(path, sizeof(path), "%s:", addr.hci_node);
	strlcpy(raw.peerhook, addr.hci_node, sizeof(raw.peerhook));
	CHECK(NgSendMsg(cs, path, NGM_GENERIC_COOKIE, NGM_CONNECT, &raw, sizeof(raw)) >= 0);
	hci = socket(PF_BLUETOOTH, SOCK_RAW, BLUETOOTH_PROTO_HCI);
	CHECK(hci >= 0);
	CHECK(setsockopt(hci, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) == 0);
	CHECK(bind(hci, (struct sockaddr *)&addr, sizeof(addr)) == 0);
	CHECK(connect(hci, (struct sockaddr *)&addr, sizeof(addr)) == 0);

	/* An incoming link is established by the controller before notification. */
	send_le(NG_HCI_LEEV_CON_COMPL, &connection, sizeof(connection));
	info = get_link(0x42, NG_HCI_LE_LINK_PARAMS);
	CHECK(info.interval == 8 && info.supervision_timeout == 100);
	for (int i = 0; i < 100 && l2cap_connections() == 0; i++)
		usleep(10000);
	CHECK(l2cap_connections() == 1);

	struct ng_btsocket_hci_raw_filter filter = {0}, observed = {0};
	socklen_t filter_len;
	size_t old_len = offsetof(struct ng_btsocket_hci_raw_filter, event_mask) +
	    NG_HCI_EVENT_MASK_SIZE;
	bit_set(filter.packet_mask, NG_HCI_EVENT_PKT - 1);
	bit_set(filter.event_mask, NG_HCI_EVENT_ENCRYPTION_CHANGE - 1);
	CHECK(setsockopt(hci, SOL_HCI_RAW, SO_HCI_RAW_FILTER, &filter, old_len) == 0);
	filter_len = sizeof(observed);
	CHECK(getsockopt(hci, SOL_HCI_RAW, SO_HCI_RAW_FILTER, &observed, &filter_len) == 0);
	CHECK(filter_len == sizeof(observed) && !bit_test(observed.event_mask, 0x5a - 1));
	bit_set(filter.event_mask, NG_HCI_EVENT_ENCRYPTION_CHANGE_V3 - 1);
	CHECK(setsockopt(hci, SOL_HCI_RAW, SO_HCI_RAW_FILTER, &filter, sizeof(filter)) == 0);
	const uint8_t unknown[] = {0, 0x99, 0, 1, 16, 8, 1, 0};
	const uint8_t encryption[] = {0, 0x42, 0, 1, 16, 8, 1, 0};
	CHECK(inject_event(NG_HCI_EVENT_ENCRYPTION_CHANGE_V3, unknown, sizeof(unknown)) >= 0 ||
	    errno == ENOENT);
	send_event(NG_HCI_EVENT_ENCRYPTION_CHANGE_V3, encryption, sizeof(encryption));
	info = get_link(0x42, NG_HCI_LE_LINK_ENCRYPTION);
	CHECK(info.encryption_mode == 1 && info.encryption_event_version == 3 &&
	    info.mic_length == 8 && info.key_schedule_enabled == 1);
	uint8_t event[16];
	ssize_t event_len = recv(hci, event, sizeof(event), 0);
	CHECK(event_len == 11 && event[1] == NG_HCI_EVENT_ENCRYPTION_CHANGE_V3);
	info.connection_handle = 0x42;
	CHECK(ioctl(hci, SIOC_HCI_RAW_NODE_GET_LE_LINK_INFO_V1, &info) == 0);
	CHECK((info.valid & NG_HCI_LE_LINK_ENCRYPTION) == 0);

	send_le(NG_HCI_LEEV_PHY_UPDATE_COMPLETE, &phy, sizeof(phy));
	send_le(NG_HCI_LEEV_DATA_LENGTH_CHANGE_V2, &limits, sizeof(limits));
	info = get_link(0x42, NG_HCI_LE_LINK_PHY | NG_HCI_LE_LINK_HDT);
	CHECK(info.tx_phy == NG_HCI_LE_PHY_HDT && info.hdt.tx_octets == 100 &&
	    info.hdt.rx_time == 2000);

	send_le(NG_HCI_LEEV_REMOTE_CONN_PARAM_REQUEST, &request, sizeof(request));
	opcode = NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_REMOTE_CONN_PARAM_REPLY);
	expect_command(opcode, &accepted, sizeof(accepted));
	command_complete(opcode, success, sizeof(success));
	request.interval_min = htole16(1);
	send_le(NG_HCI_LEEV_REMOTE_CONN_PARAM_REQUEST, &request, sizeof(request));
	opcode = NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_REMOTE_CONN_PARAM_NEG_REPLY);
	expect_command(opcode, &rejected, sizeof(rejected));
	command_complete(opcode, success, sizeof(success));

	send_event(NG_HCI_EVENT_DISCON_COMPL, &disconnect, sizeof(disconnect));
	for (int i = 0; i < 100; i++) {
		info.connection_handle = 0x42;
		if (ioctl(hci, SIOC_HCI_RAW_NODE_GET_LE_LINK_INFO, &info) != 0 &&
		    errno == ENOENT && l2cap_connections() == 0) {
			disconnected = true;
			break;
		}
		usleep(10000);
	}
	CHECK(disconnected);
	close(hci);
	CHECK(NgSendMsg(cs, path, NGM_GENERIC_COOKIE, NGM_SHUTDOWN, NULL, 0) >= 0);
	close(ds);
	close(cs);
	puts("Native LE HCI/L2CAP connection lifecycle, HDT link state and parameter replies passed");
	return (0);
}
