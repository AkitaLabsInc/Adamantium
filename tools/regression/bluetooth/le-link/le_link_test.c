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
#include <sys/wait.h>
#include <signal.h>
#define L2CAP_SOCKET_CHECKED 1
#include <bluetooth.h>
#include <err.h>
#include <errno.h>
#include <netgraph.h>
#include <netgraph/ng_message.h>
#include <netgraph/bluetooth/include/ng_hci.h>
#include <netgraph/bluetooth/include/ng_hci_iso.h>
#include <poll.h>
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
	    header.length == len && (len == 0 || memcmp(buf + sizeof(header), params, len) == 0));
}

static void
request_command(uint16_t opcode, const void *params, size_t len,
    const void *reply, size_t reply_len)
{
	uint8_t buf[256];
	ng_hci_cmd_pkt_t header = { .type = NG_HCI_CMD_PKT,
	    .opcode = htole16(opcode), .length = len };

	CHECK(sizeof(header) + len <= sizeof(buf));
	memcpy(buf, &header, sizeof(header));
	if (len != 0)
		memcpy(buf + sizeof(header), params, len);
	CHECK(send(hci, buf, sizeof(header) + len, 0) == (ssize_t)(sizeof(header) + len));
	expect_command(opcode, params, len);
	command_complete(opcode, reply, reply_len);
}

static struct ng_hci_iso_info
iso_info(uint16_t handle)
{
	struct ng_hci_iso_info info;
	struct ng_mesg *msg;
	int token;

	token = NgSendMsg(cs, path, NGM_HCI_COOKIE, NGM_HCI_NODE_GET_ISO_INFO,
	    &handle, sizeof(handle));
	CHECK(token >= 0);
	CHECK(NgAllocRecvMsg(cs, &msg, NULL) >= 0);
	CHECK(msg->header.token == (uint32_t)token && msg->header.arglen == sizeof(info));
	memcpy(&info, msg->data, sizeof(info));
	free(msg);
	CHECK(info.handle == handle);
	return (info);
}

static bool
cig_allocated(uint8_t id)
{
	struct ng_hci_iso_cigs cigs;
	struct ng_mesg *msg;
	int token = NgSendMsg(cs, path, NGM_HCI_COOKIE, NGM_HCI_NODE_GET_ISO_CIGS, NULL, 0);

	CHECK(token >= 0 && NgAllocRecvMsg(cs, &msg, NULL) >= 0);
	CHECK(msg->header.token == (uint32_t)token && msg->header.arglen == sizeof(cigs));
	memcpy(&cigs, msg->data, sizeof(cigs));
	free(msg);
	return ((cigs.allocated[id / 8] & (1U << (id % 8))) != 0);
}

static void
expect_iso(const char *expected_hook, const uint8_t *expected, size_t len)
{
	uint8_t buf[256];
	char hook[NG_HOOKSIZ];
	int n = NgRecvData(ds, buf, sizeof(buf), hook);

	CHECK(n == (int)len && strcmp(hook, expected_hook) == 0 &&
	    memcmp(buf, expected, len) == 0);
}

static void
iso_regression(void)
{
	struct ng_hci_iso_packet parsed;
	struct ng_hci_iso_state state = {0};
	struct ng_hci_iso_stream next;
	struct ng_hci_iso_info info;
	struct ngm_connect connect = { .ourhook = "audio", .peerhook = NG_HCI_HOOK_ISO };
	ng_hci_read_bdaddr_rp address = { .bdaddr = {{9, 8, 7, 6, 5, 4}} };
	ng_hci_le_read_buffer_size_rp_v2 buffers = {
	    .hc_le_data_packet_length = htole16(64),
	    .hc_total_num_le_data_packets = 4,
	    .hc_iso_data_packet_length = htole16(16),
	    .hc_total_num_iso_data_packets = 2 };
	uint8_t cis[50] = {0, 0x60, 0};
	uint8_t cis_failed[50] = {1, 0xff, 0x0f};
	uint8_t setup[13] = {0x60, 0, 0, 0, 3};
	const uint8_t success[] = {0, 0x60, 0};
	const uint8_t complete[] = {NG_HCI_ISO_DATA_PKT, 0x60, 0x20, 8, 0, 1, 0, 4, 0, 1, 2, 3, 4};
	const uint8_t first[] = {NG_HCI_ISO_DATA_PKT, 0x60, 0, 6, 0, 2, 0, 4, 0, 1, 2};
	const uint8_t last[] = {NG_HCI_ISO_DATA_PKT, 0x60, 0x30, 2, 0, 3, 4};
	const uint8_t lost[] = {NG_HCI_ISO_DATA_PKT, 0x60, 0x20, 4, 0, 3, 0, 0, 0x80};
	const uint8_t completed[] = {1, 0x60, 0, 2, 0};
	struct pollfd pending = { .fd = ds, .events = POLLIN };
	uint8_t cig[24] = {7};
	uint8_t cig_reply[] = {0, 7, 1, 0x60, 0};
	uint8_t remove_cig[] = {7}, remove_reply[] = {0, 7};

	/* Validate fragmentation and isolated credit accounting before native I/O. */
	CHECK(ng_hci_iso_buffers(&state, 16, 2) == 0);
	CHECK(ng_hci_iso_cig_update(&state, 240, true) == EINVAL);
	CHECK(ng_hci_iso_cig_update(&state, 239, true) == 0);
	CHECK((state.cigs.allocated[29] & 0x80) != 0);
	CHECK(ng_hci_iso_cig_update(&state, 239, false) == 0);
	cig[14] = 1;
	CHECK(!cig_allocated(7));
	request_command(NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_SET_CIG_PARAMETERS),
	    cig, sizeof(cig), cig_reply, sizeof(cig_reply));
	CHECK(cig_allocated(7));
	request_command(NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_REMOVE_CIG),
	    remove_cig, sizeof(remove_cig), remove_reply, sizeof(remove_reply));
	CHECK(!cig_allocated(7));
	CHECK(ng_hci_iso_cis_event(&state, NG_HCI_LEEV_CIS_ESTABLISHED_V3,
	    cis, sizeof(cis) - 1) == EINVAL);
	CHECK(ng_hci_iso_cis_event(&state, NG_HCI_LEEV_CIS_ESTABLISHED_V3,
	    cis_failed, sizeof(cis_failed)) == 0);
	CHECK(ng_hci_iso_cis_event(&state, NG_HCI_LEEV_CIS_ESTABLISHED_V3,
	    cis, sizeof(cis)) == 0);
	CHECK(ng_hci_iso_set_path(&state, 0x60, NG_HCI_ISO_TX | NG_HCI_ISO_RX, true) == 0);
	CHECK(ng_hci_iso_decode(first, sizeof(first), sizeof(first), true, &parsed) == 0);
	CHECK(ng_hci_iso_tx_prepare(&state, &parsed, &next) == 0);
	ng_hci_iso_tx_commit(&state, &next);
	CHECK(next.remaining == 2 && state.free == 1);
	CHECK(ng_hci_iso_decode(complete, sizeof(complete), sizeof(complete), true, &parsed) == 0);
	CHECK(ng_hci_iso_tx_prepare(&state, &parsed, &next) == EPROTO);
	CHECK(ng_hci_iso_decode(last, sizeof(last), sizeof(last), true, &parsed) == 0);
	CHECK(ng_hci_iso_tx_prepare(&state, &parsed, &next) == 0);
	ng_hci_iso_tx_commit(&state, &next);
	CHECK(state.free == 0);
	CHECK(ng_hci_iso_completed(&state, 0x60, 3) && state.free == 2);
	CHECK(ng_hci_iso_decode(lost, sizeof(lost), sizeof(lost), true, &parsed) == EINVAL);
	CHECK(ng_hci_iso_decode(lost, sizeof(lost), sizeof(lost), false, &parsed) == 0);
	CHECK(parsed.status == 2 && parsed.sdu_length == 0);
	CHECK(ng_hci_iso_decode(complete, 8, sizeof(complete), true, &parsed) == EMSGSIZE);

	/* Initialize the real HCI node with a mock controller. */
	strlcpy(connect.path, path, sizeof(connect.path));
	CHECK(NgSendMsg(cs, ".", NGM_GENERIC_COOKIE, NGM_CONNECT, &connect, sizeof(connect)) >= 0);
	request_command(NG_HCI_OPCODE(NG_HCI_OGF_INFO, NG_HCI_OCF_READ_BDADDR),
	    NULL, 0, &address, sizeof(address));
	CHECK(NgSendMsg(cs, path, NGM_HCI_COOKIE, NGM_HCI_NODE_INIT, NULL, 0) >= 0);
	request_command(NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_READ_BUFFER_SIZE_V2),
	    NULL, 0, &buffers, sizeof(buffers));
	send_le(NG_HCI_LEEV_CIS_ESTABLISHED_V3, cis, sizeof(cis));
	request_command(NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_SETUP_ISO_DATA_PATH),
	    setup, sizeof(setup), success, sizeof(success));
	setup[2] = 1;
	request_command(NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_SETUP_ISO_DATA_PATH),
	    setup, sizeof(setup), success, sizeof(success));
	info = iso_info(0x60);
	CHECK(info.paths == (NG_HCI_ISO_TX | NG_HCI_ISO_RX) && info.free == 2);
	CHECK(NgSendData(ds, "audio", complete, sizeof(complete)) >= 0);
	expect_iso("controller", complete, sizeof(complete));
	CHECK(NgSendData(ds, "audio", first, sizeof(first)) >= 0);
	expect_iso("controller", first, sizeof(first));
	info = iso_info(0x60);
	CHECK(info.free == 0 && info.pending == 2 && info.fragmented);
	CHECK(NgSendData(ds, "audio", last, sizeof(last)) >= 0 || errno == EAGAIN);
	CHECK(poll(&pending, 1, 50) == 0);
	send_event(NG_HCI_EVENT_NUM_COMPL_PKTS, completed, sizeof(completed));
	CHECK(iso_info(0x60).free == 2);
	CHECK(NgSendData(ds, "audio", last, sizeof(last)) >= 0);
	expect_iso("controller", last, sizeof(last));
	CHECK(!iso_info(0x60).fragmented);
	CHECK(NgSendData(ds, "controller", complete, sizeof(complete)) >= 0);
	expect_iso("audio", complete, sizeof(complete));
	CHECK(NgSendData(ds, "controller", lost, sizeof(lost)) >= 0);
	expect_iso("audio", lost, sizeof(lost));
	uint8_t remove[] = {0x60, 0, NG_HCI_ISO_TX | NG_HCI_ISO_RX};
	request_command(NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_REMOVE_ISO_DATA_PATH),
	    remove, sizeof(remove), success, sizeof(success));
	CHECK(iso_info(0x60).paths == 0);
	CHECK(NgSendData(ds, "audio", complete, sizeof(complete)) >= 0 || errno == ENOTCONN);
	CHECK(poll(&pending, 1, 50) == 0);
	ng_hci_discon_compl_ep disconnect = { .con_handle = htole16(0x60), .reason = 0x13 };
	send_event(NG_HCI_EVENT_DISCON_COMPL, &disconnect, sizeof(disconnect));
	cis[1] = 0x61;
	send_le(NG_HCI_LEEV_CIS_ESTABLISHED_V3, cis, sizeof(cis));
	CHECK(iso_info(0x61).free == 2);
	puts("Native CIS ISO framing, independent credits, loss delivery and teardown passed");
}

static bool
iso_hook_connected(void)
{
	struct ng_mesg *msg;
	struct hooklist *list;
	bool found = false;
	int token;

	token = NgSendMsg(cs, path, NGM_GENERIC_COOKIE, NGM_LISTHOOKS, NULL, 0);
	CHECK(token >= 0 && NgAllocRecvMsg(cs, &msg, NULL) >= 0);
	CHECK(msg->header.token == (uint32_t)token && msg->header.arglen >= sizeof(*list));
	list = (void *)msg->data;
	CHECK(list->nodeinfo.hooks <= (msg->header.arglen - sizeof(*list)) / sizeof(list->link[0]));
	for (unsigned int i = 0; i < list->nodeinfo.hooks; i++)
		if (strcmp(list->link[i].ourhook, NG_HCI_HOOK_ISO) == 0)
			found = true;
	free(msg);
	return (found);
}

static void
wait_iso_hook(bool connected)
{
	for (int i = 0; i < 100; i++) {
		if (iso_hook_connected() == connected)
			return;
		usleep(10000);
	}
	errx(1, "ISO hook did not reach expected state");
}

static void
codec_transport_regression(const char *program, const char *node)
{
	struct ngm_rmhook rm = { .ourhook = "audio" };
	struct ng_hci_iso_packet parsed;
	ng_hci_le_read_buffer_size_rp_v2 buffers = {
	    .hc_le_data_packet_length = htole16(64),
	    .hc_total_num_le_data_packets = 4,
	    .hc_iso_data_packet_length = htole16(128),
	    .hc_total_num_iso_data_packets = 4 };
	uint8_t setup[13] = {0x61, 0, 0, 0, 3};
	const uint8_t success[] = {0, 0x61, 0};
	const uint8_t completed[] = {1, 0x61, 0, 1, 0};
	const uint8_t lost[] = {NG_HCI_ISO_DATA_PKT, 0x61, 0x20, 4, 0, 1, 0, 0, 0x80};
	uint8_t pcm[960], decoded[1920], packet[256];
	char hook[NG_HOOKSIZ];
	int pipes[2], status, n;
	pid_t child;

	CHECK(NgSendMsg(cs, ".", NGM_GENERIC_COOKIE, NGM_RMHOOK, &rm, sizeof(rm)) >= 0);
	wait_iso_hook(false);
	request_command(NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_READ_BUFFER_SIZE_V2),
	    NULL, 0, &buffers, sizeof(buffers));
	request_command(NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_SETUP_ISO_DATA_PATH),
	    setup, sizeof(setup), success, sizeof(success));
	setup[2] = 1;
	request_command(NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_SETUP_ISO_DATA_PATH),
	    setup, sizeof(setup), success, sizeof(success));
	CHECK(iso_info(0x61).paths == (NG_HCI_ISO_TX | NG_HCI_ISO_RX));
	CHECK(pipe(pipes) == 0);
	child = fork();
	CHECK(child >= 0);
	if (child == 0) {
		CHECK(dup2(pipes[0], STDIN_FILENO) == STDIN_FILENO);
		close(pipes[0]);
		close(pipes[1]);
		close(cs);
		close(ds);
		close(hci);
		execl(program, program, node, "0x61", "tx", "48000", "10000", "80", NULL);
		_exit(127);
	}
	close(pipes[0]);
	for (unsigned int i = 0; i < sizeof(pcm) / 2; i++)
		le16enc(pcm + 2 * i, (i % 79) * 500 - 19500);
	CHECK(write(pipes[1], pcm, sizeof(pcm)) == sizeof(pcm));
	close(pipes[1]);
	n = NgRecvData(ds, packet, sizeof(packet), hook);
	CHECK(n == 89 && strcmp(hook, "controller") == 0);
	CHECK(ng_hci_iso_decode(packet, n, n, true, &parsed) == 0 &&
	    parsed.handle == 0x61 && parsed.sequence == 0 && parsed.sdu_length == 80);
	send_event(NG_HCI_EVENT_NUM_COMPL_PKTS, completed, sizeof(completed));
	CHECK(waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0);
	wait_iso_hook(false);

	CHECK(pipe(pipes) == 0);
	child = fork();
	CHECK(child >= 0);
	if (child == 0) {
		CHECK(dup2(pipes[1], STDOUT_FILENO) == STDOUT_FILENO);
		close(pipes[0]);
		close(pipes[1]);
		close(cs);
		close(ds);
		close(hci);
		execl(program, program, node, "0x61", "rx", "48000", "10000", "80", NULL);
		_exit(127);
	}
	close(pipes[1]);
	wait_iso_hook(true);
	CHECK(NgSendData(ds, "controller", packet, n) >= 0);
	CHECK(NgSendData(ds, "controller", lost, sizeof(lost)) >= 0);
	size_t received = 0;
	while (received < sizeof(decoded)) {
		struct pollfd pfd = { .fd = pipes[0], .events = POLLIN };

		CHECK(poll(&pfd, 1, 3000) == 1);
		n = read(pipes[0], decoded + received, sizeof(decoded) - received);
		CHECK(n > 0);
		received += n;
	}
	CHECK(kill(child, SIGTERM) == 0);
	CHECK(waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0);
	close(pipes[0]);
	wait_iso_hook(false);
	uint8_t any = 0;
	for (unsigned int i = 0; i < sizeof(decoded); i++)
		any |= decoded[i];
	CHECK(any != 0);
	puts("Native PCM to LC3 to HCI ISO and back to PCM, including lost SDU, passed");

	/* A bidirectional CIS carries stereo in each direction through the
	 * same Netgraph hook. Its 160-byte SDU spans two controller packets. */
	uint8_t stereo[1920], reply[1920], first[256], last[256];
	uint8_t done[] = {1, 0x61, 0, 2, 0};
	int pair[2], first_len, last_len;
	CHECK(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
	child = fork();
	CHECK(child >= 0);
	if (child == 0) {
		CHECK(dup2(pair[1], STDIN_FILENO) == STDIN_FILENO);
		CHECK(dup2(pair[1], STDOUT_FILENO) == STDOUT_FILENO);
		close(pair[0]);
		close(pair[1]);
		close(cs);
		close(ds);
		close(hci);
		execl(program, program, node, "0x61", "duplex", "48000", "10000",
		    "80", "2", "48000", "10000", "80", "2", NULL);
		_exit(127);
	}
	close(pair[1]);
	wait_iso_hook(true);
	for (unsigned int i = 0; i < sizeof(stereo) / 2; i++)
		le16enc(stereo + 2 * i, (i % 83) * 400 - 16400);
	CHECK(write(pair[0], stereo, sizeof(stereo)) == sizeof(stereo));
	first_len = NgRecvData(ds, first, sizeof(first), hook);
	CHECK(first_len > 0 && strcmp(hook, "controller") == 0);
	CHECK(ng_hci_iso_decode(first, first_len, first_len, true, &parsed) == 0 &&
	    parsed.handle == 0x61 && parsed.boundary == NG_HCI_ISO_FIRST && parsed.sdu_length == 160);
	last_len = NgRecvData(ds, last, sizeof(last), hook);
	CHECK(last_len > 0 && ng_hci_iso_decode(last, last_len, last_len, true, &parsed) == 0 &&
	    parsed.boundary == NG_HCI_ISO_LAST);
	send_event(NG_HCI_EVENT_NUM_COMPL_PKTS, done, sizeof(done));
	CHECK(NgSendData(ds, "controller", first, first_len) >= 0);
	CHECK(NgSendData(ds, "controller", last, last_len) >= 0);
	received = 0;
	while (received < sizeof(reply)) {
		struct pollfd pfd = { .fd = pair[0], .events = POLLIN };

		CHECK(poll(&pfd, 1, 3000) == 1);
		n = read(pair[0], reply + received, sizeof(reply) - received);
		CHECK(n > 0);
		received += n;
	}
	CHECK(shutdown(pair[0], SHUT_WR) == 0);
	CHECK(waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0);
	close(pair[0]);
	wait_iso_hook(false);
	any = 0;
	for (unsigned int i = 0; i < sizeof(reply); i++)
		any |= reply[i];
	CHECK(any != 0);
	puts("Native stereo duplex LC3 shared CIS, fragmentation and EOF recovery passed");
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
main(int argc, char **argv)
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
	iso_regression();
	if (argc == 2)
		codec_transport_regression(argv[1], addr.hci_node);
	else
		CHECK(argc == 1);
	close(hci);
	CHECK(NgSendMsg(cs, path, NGM_GENERIC_COOKIE, NGM_SHUTDOWN, NULL, 0) >= 0);
	close(ds);
	close(cs);
	puts("Native LE HCI/L2CAP connection lifecycle, HDT link state and parameter replies passed");
	return (0);
}
