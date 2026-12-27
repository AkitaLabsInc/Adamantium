/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#include <sys/types.h>
#include <sys/wait.h>

#include <assert.h>
#include <dev/evdev/input.h>

/* Exercise the production ATT parser over record-oriented local sockets. */
#define main btgatt_main
int btgatt_main(int, char **);
#include "btgatt.c"
#undef main
#include "bond.c"

static void
expect_packet(int fd, const uint8_t *expected, size_t size)
{
	uint8_t packet[ATT_MTU_MAX];
	ssize_t n;

	n = recv(fd, packet, sizeof(packet), 0);
	assert(n == (ssize_t)size);
	assert(memcmp(packet, expected, size) == 0);
}

static void
reply(int fd, const uint8_t *packet, size_t size)
{
	assert(send(fd, packet, size, MSG_EOR) == (ssize_t)size);
}

static void
peer(int fd)
{
	uint8_t long_value[23] = { 0x0b };
	const uint8_t services[] = { 0x11, 6, 1, 0, 5, 0, 0x00, 0x18,
	    6, 0, 0xff, 0xff, 0x0f, 0x18 };
	const uint8_t chars[] = { 0x09, 7, 2, 0, 0x12, 3, 0, 0x19, 0x2a };

	expect_packet(fd, (const uint8_t[]){0x10, 1, 0, 0xff, 0xff, 0, 0x28}, 7);
	reply(fd, services, sizeof(services));
	expect_packet(fd, (const uint8_t[]){0x08, 1, 0, 5, 0, 3, 0x28}, 7);
	reply(fd, chars, sizeof(chars));
	expect_packet(fd, (const uint8_t[]){0x08, 4, 0, 5, 0, 3, 0x28}, 7);
	reply(fd, (const uint8_t[]){0x01, 0x08, 4, 0, ATT_NOT_FOUND}, 5);
	expect_packet(fd, (const uint8_t[]){0x0a, 3, 0}, 3);
	reply(fd, (const uint8_t[]){0x1d, 3, 0, 0x11}, 4);
	expect_packet(fd, (const uint8_t[]){0x1e}, 1);
	for (size_t i = 1; i < sizeof(long_value); i++)
		long_value[i] = i;
	reply(fd, long_value, sizeof(long_value));
	expect_packet(fd, (const uint8_t[]){0x0c, 3, 0, 22, 0}, 5);
	reply(fd, (const uint8_t[]){0x0d, 23, 24}, 3);
	expect_packet(fd, (const uint8_t[]){0x12, 3, 0, 0xab, 0xcd}, 5);
	reply(fd, (const uint8_t[]){0x13}, 1);
	expect_packet(fd, (const uint8_t[]){0x04, 4, 0, 5, 0}, 5);
	reply(fd, (const uint8_t[]){0x05, 1, 4, 0, 1, 0x29, 5, 0, 2, 0x29}, 10);
	expect_packet(fd, (const uint8_t[]){0x08, 5, 0, 5, 0, 2, 0x29}, 7);
	reply(fd, (const uint8_t[]){0x09, 4, 5, 0, 2, 0}, 6);
	expect_packet(fd, (const uint8_t[]){0x12, 5, 0, 3, 0}, 5);
	reply(fd, (const uint8_t[]){0x1b, 3, 0, 0xab}, 4);
	reply(fd, (const uint8_t[]){0x13}, 1);
	reply(fd, (const uint8_t[]){0x23, 3, 0, 2, 0, 1, 2,
	    6, 0, 1, 0, 0x44}, 12);
	reply(fd, (const uint8_t[]){0x1d, 3, 0, 0x55}, 4);
	expect_packet(fd, (const uint8_t[]){0x1e}, 1);
	expect_packet(fd, (const uint8_t[]){0x12, 5, 0, 2, 0}, 5);
	reply(fd, (const uint8_t[]){0x13}, 1);
}

static void
test_native_reports(int fd)
{
	struct pollfd input[2];
	struct input_event events[32];
	char path[64], serial[80];
	bool seen[2] = {false, false};
	ssize_t bytes;
	unsigned int count = 0;
	int evfd;

	for (int retry = 0; retry < 50 && count < nitems(input); retry++) {
		for (unsigned int i = 0; i < 64 && count < nitems(input); i++) {
			snprintf(path, sizeof(path), "/dev/input/event%u", i);
			evfd = open(path, O_RDONLY | O_NONBLOCK);
			if (evfd < 0)
				continue;
			if (ioctl(evfd, EVIOCGUNIQ(sizeof(serial)), serial) >= 0 &&
			    strcmp(serial, "native-test-0001") == 0)
				input[count++] = (struct pollfd){ .fd = evfd, .events = POLLIN };
			else
				close(evfd);
		}
		if (count != nitems(input)) {
			for (unsigned int i = 0; i < count; i++)
				close(input[i].fd);
			count = 0;
			usleep(100000);
		}
	}
	assert(count == nitems(input));
	/* Report IDs are carried in the GATT Report Reference, rather than
	 * in the value. Both reports must reach the corresponding HID driver. */
	reply(fd, (const uint8_t[]){0x1b, 5, 0, 0, 11, 3}, 6);
	reply(fd, (const uint8_t[]){0x1b, 9, 0, 0, 22, 4}, 6);
	for (int retry = 0; retry < 30 && !(seen[0] && seen[1]); retry++) {
		assert(poll(input, nitems(input), 100) >= 0);
		for (size_t i = 0; i < nitems(input); i++) {
			if ((input[i].revents & POLLIN) == 0)
				continue;
			bytes = read(input[i].fd, events, sizeof(events));
			assert(bytes > 0 && bytes % sizeof(events[0]) == 0);
			for (size_t j = 0; j < (size_t)bytes / sizeof(events[0]); j++) {
				if (events[j].type == EV_REL && events[j].code == REL_X) {
					seen[0] |= events[j].value == 11;
					seen[1] |= events[j].value == 22;
				}
			}
		}
	}
	assert(seen[0] && seen[1]);
	for (size_t i = 0; i < nitems(input); i++)
		close(input[i].fd);
}

static void
hogp_peer(int fd, bool fail_second, bool native)
{
	const uint8_t services[] = { 0x11, 6, 1, 0, 12, 0, 0x12, 0x18 };
	const uint8_t chars[] = { 0x09, 7, 2, 0, 0x02, 3, 0, 0x4b, 0x2a,
	    4, 0, 0x12, 5, 0, 0x4d, 0x2a, 8, 0, 0x12, 9, 0, 0x4d, 0x2a };

	expect_packet(fd, (const uint8_t[]){0x10, 1, 0, 0xff, 0xff, 0, 0x28}, 7);
	reply(fd, services, sizeof(services));
	expect_packet(fd, (const uint8_t[]){0x10, 13, 0, 0xff, 0xff, 0, 0x28}, 7);
	reply(fd, (const uint8_t[]){0x01, 0x10, 13, 0, ATT_NOT_FOUND}, 5);
	expect_packet(fd, (const uint8_t[]){0x08, 1, 0, 12, 0, 3, 0x28}, 7);
	reply(fd, chars, sizeof(chars));
	expect_packet(fd, (const uint8_t[]){0x08, 10, 0, 12, 0, 3, 0x28}, 7);
	reply(fd, (const uint8_t[]){0x01, 0x08, 10, 0, ATT_NOT_FOUND}, 5);
	expect_packet(fd, (const uint8_t[]){0x0a, 3, 0}, 3);
	if (native) {
		/* Two independently addressed standard HID mouse collections. */
		uint8_t mouse[] = {0x05, 1, 0x09, 2, 0xa1, 1, 0x85, 1,
		    0x09, 1, 0xa1, 0, 0x05, 9, 0x19, 1, 0x29, 3,
		    0x15, 0, 0x25, 1, 0x75, 1, 0x95, 3, 0x81, 2,
		    0x75, 5, 0x95, 1, 0x81, 3, 0x05, 1, 0x09, 0x30,
		    0x09, 0x31, 0x15, 0x81, 0x25, 0x7f, 0x75, 8,
		    0x95, 2, 0x81, 6, 0xc0, 0xc0};
		uint8_t map[1 + 2 * sizeof(mouse)] = {0x0b};

		memcpy(map + 1, mouse, sizeof(mouse));
		mouse[7] = 2;
		memcpy(map + 1 + sizeof(mouse), mouse, sizeof(mouse));
		reply(fd, map, sizeof(map));
	} else
		reply(fd, (const uint8_t[]){0x0b, 0x05, 1, 0x09, 2, 0xa1, 1,
		    0x85, 1, 0x75, 8, 0x95, 2, 0x81, 2, 0x85, 2, 0x81, 2, 0xc0}, 20);
	expect_packet(fd, (const uint8_t[]){0x04, 6, 0, 7, 0}, 5);
	reply(fd, (const uint8_t[]){0x05, 1, 6, 0, 8, 0x29, 7, 0, 2, 0x29}, 10);
	expect_packet(fd, (const uint8_t[]){0x0a, 6, 0}, 3);
	reply(fd, (const uint8_t[]){0x0b, 1, 1}, 3);
	expect_packet(fd, (const uint8_t[]){0x04, 10, 0, 12, 0}, 5);
	reply(fd, (const uint8_t[]){0x05, 1, 10, 0, 8, 0x29, 11, 0, 2, 0x29}, 10);
	expect_packet(fd, (const uint8_t[]){0x04, 12, 0, 12, 0}, 5);
	reply(fd, (const uint8_t[]){0x01, 0x04, 12, 0, ATT_NOT_FOUND}, 5);
	expect_packet(fd, (const uint8_t[]){0x0a, 10, 0}, 3);
	reply(fd, (const uint8_t[]){0x0b, 2, 1}, 3);
	expect_packet(fd, (const uint8_t[]){0x08, 7, 0, 7, 0, 2, 0x29}, 7);
	reply(fd, (const uint8_t[]){0x09, 4, 7, 0, 0, 0}, 6);
	expect_packet(fd, (const uint8_t[]){0x08, 11, 0, 11, 0, 2, 0x29}, 7);
	reply(fd, (const uint8_t[]){0x09, 4, 11, 0, fail_second ? 0 : 1, 0}, 6);
	expect_packet(fd, (const uint8_t[]){0x12, 7, 0, 1, 0}, 5);
	reply(fd, (const uint8_t[]){0x13}, 1);
	if (fail_second) {
		expect_packet(fd, (const uint8_t[]){0x12, 11, 0, 1, 0}, 5);
		reply(fd, (const uint8_t[]){0x01, 0x12, 11, 0, 3}, 5);
		expect_packet(fd, (const uint8_t[]){0x12, 7, 0, 0, 0}, 5);
		reply(fd, (const uint8_t[]){0x13}, 1);
		return;
	}
	if (native)
		test_native_reports(fd);
	else {
		reply(fd, (const uint8_t[]){0x1b, 5, 0, 0x21, 0x22}, 5);
		reply(fd, (const uint8_t[]){0x23, 9, 0, 2, 0, 0x31, 0x32,
		    6, 0, 1, 0, 0x44}, 12);
	}
	expect_packet(fd, (const uint8_t[]){0x12, 7, 0, 0, 0}, 5);
	reply(fd, (const uint8_t[]){0x13}, 1);
}

static void
hogp_test(void)
{
	struct att_session session = { .mtu = 23, .timeout = 2 };
	int fd[2], status;
	pid_t pid;

	assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, fd) == 0);
	pid = fork();
	assert(pid >= 0);
	if (pid == 0) {
		close(fd[0]);
		hogp_peer(fd[1], false, false);
		_exit(0);
	}
	close(fd[1]);
	session.fd = fd[0];
	hogp_capture(&session, 1, NULL);
	assert(session.reports == NULL && session.nreports == 0);
	close(fd[0]);
	assert(waitpid(pid, &status, 0) == pid);
	assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
	fflush(stdout);
	assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, fd) == 0);
	pid = fork();
	assert(pid >= 0);
	if (pid == 0) {
		close(fd[0]);
		session.fd = fd[1];
		hogp_capture(&session, 1, NULL);
		_exit(0);
	}
	close(fd[1]);
	hogp_peer(fd[0], true, false);
	assert(waitpid(pid, &status, 0) == pid);
	assert(WIFEXITED(status) && WEXITSTATUS(status) == 1);
	close(fd[0]);
	puts("HID-over-GATT report discovery, multiple input reports, CCCD restoration and partial failure passed");
}

static void
hogp_native_test(void)
{
	struct att_session session = { .mtu = ATT_MTU_MAX, .timeout = 10 };
	int fd[2], status;
	pid_t pid;

	assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, fd) == 0);
	pid = fork();
	assert(pid >= 0);
	if (pid == 0) {
		close(fd[0]);
		hogp_peer(fd[1], false, true);
		_exit(0);
	}
	close(fd[1]);
	session.fd = fd[0];
	hogp_capture(&session, 9, "native-test");
	close(fd[0]);
	assert(waitpid(pid, &status, 0) == pid);
	assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
	puts("Native HID-over-GATT reports reached two FreeBSD evdev devices");
}

static int resolution_step;
static uint8_t resolution_status[3];
static uint8_t expected_irk[16];

static int
mock_resolution(int fd, struct bt_devreq *req, time_t timeout)
{
	uint8_t *p = req->cparam;

	assert(fd == 42 && timeout == 3 && req->event == 0);
	assert(resolution_step >= 0 && resolution_step < 3);
	switch (req->opcode) {
	case 0x2027:
		assert(resolution_step == 0 && req->clen == 39);
		assert(memcmp(p + 7, expected_irk, 16) == 0);
		assert(memcmp(p + 23, (uint8_t[16]){0}, 16) == 0);
		break;
	case 0x2028:
		assert(resolution_step == 2 && req->clen == 7);
		break;
	case 0x202d:
		assert(resolution_step == 1 && req->clen == 1 && p[0] == 1);
		break;
	default:
		abort();
	}
	if (req->clen > 1)
		assert(memcmp(p, (uint8_t[]){1, 6, 5, 4, 3, 2, 0xca}, 7) == 0);
	*(uint8_t *)req->rparam = resolution_status[resolution_step++];
	req->rlen = 1;
	return (0);
}

static void
test_resolution(int dir, const struct bond_record *peer)
{
	struct bond_record missing = *peer;
	struct stat st;
	const char *marker = "test.controller";

	memcpy(expected_irk, peer->irk, 16);
	memset(missing.irk, 0, 16);
	assert(controller_bond(42, dir, marker, &missing, true, 3,
	    mock_resolution) < 0 && errno == ENOATTR);
	assert(controller_bond(42, dir, marker, peer, true, 3, mock_resolution) == 0);
	assert(controller_bond(42, dir, marker, peer, true, 3, mock_resolution) < 0 &&
	    errno == EEXIST);
	assert(controller_bond(42, dir, marker, peer, false, 3, mock_resolution) == 0);
	assert(resolution_step == 3);
	resolution_step = 0;
	resolution_status[0] = 7;
	assert(controller_bond(42, dir, marker, peer, true, 3, mock_resolution) < 0 &&
	    errno == ENOSPC && resolution_step == 1);
	resolution_step = 0;
	resolution_status[0] = 0;
	resolution_status[1] = 0x0c;
	assert(controller_bond(42, dir, marker, peer, true, 3, mock_resolution) < 0 &&
	    errno == EBUSY && resolution_step == 3);
	assert(fstatat(dir, marker, &st, 0) < 0 && errno == ENOENT);
	resolution_step = 0;
	resolution_status[2] = 0x0c;
	assert(controller_bond(42, dir, marker, peer, true, 3, mock_resolution) < 0);
	assert(fstatat(dir, marker, &st, 0) == 0);
	resolution_step = 2;
	resolution_status[2] = 2;
	assert(controller_bond(42, dir, marker, peer, false, 3, mock_resolution) == 0);
	puts("LE controller resolving list commands and recovery passed");
}

static void
bond_test(void)
{
	char path[] = "/tmp/btgatt-bond-test.XXXXXX", name[48], second[48], lookup[48];
	const uint8_t rpa[] = {1, 0x41, 0x23, 0x45, 0xc4, 0xd0, 0xdf};
	struct bond_record source = { .magic = "FBLESC2", .local = {0, 1, 2, 3, 4, 5, 6},
	    .remote = {1, 0xca, 2, 3, 4, 5, 6}, .authenticated = 1, .ltk = {0x12, 0x34},
	    .irk = {0x9b,0x7d,0x39,0x0a,0xa6,0x10,0x10,0x34,
	        0x05,0xad,0xc8,0x57,0xa3,0x34,0x02,0xec} };
	struct bond_record result, replacement = source;
	int dir, fd;

	if (geteuid() != 0)
		return;
	assert(mkdtemp(path) != NULL);
	dir = open(path, O_DIRECTORY | O_RDONLY | O_CLOEXEC);
	assert(dir >= 0);
	test_resolution(dir, &source);
	bond_name(name, &source);
	assert(save_bond(dir, name, &source) == 0);
	result = source;
	memset(result.ltk, 0, sizeof(result.ltk));
	assert(load_bond(dir, name, &result, false) == 0);
	assert(memcmp(&source, &result, sizeof(source)) == 0);
	replacement.ltk[0] = 0x99;
	assert(save_bond(dir, name, &replacement) != 0 && errno == EEXIST);
	assert(load_bond(dir, name, &result, false) == 0 && result.ltk[0] == 0x12);
	result.remote[6] ^= 1;
	assert(load_bond(dir, name, &result, false) != 0 && errno == EACCES);
	assert(fchmodat(dir, name, 0644, 0) == 0);
	result = source;
	assert(load_bond(dir, name, &result, false) != 0 && errno == EPERM);
	assert(fchmodat(dir, name, 0600, 0) == 0);
	assert(symlinkat(name, dir, "symlink") == 0);
	assert(load_bond(dir, "symlink", &result, false) != 0);

	memcpy(result.remote, rpa, sizeof(rpa));
	bond_name(lookup, &result);
	assert(find_private_bond(dir, lookup, &result, rpa) == 0);
	assert(strcmp(lookup, name) == 0 && memcmp(&source, &result, sizeof(source)) == 0);

	replacement.remote[6]++;
	replacement.authenticated = 0;
	bond_name(second, &replacement);
	assert(save_bond(dir, second, &replacement) == 0);
	result = replacement;
	assert(load_bond(dir, second, &result, false) != 0 && errno == EACCES);
	assert(load_bond(dir, second, &result, true) == 0 && result.authenticated == 0);
	assert(find_private_bond(dir, lookup, &result, rpa) != 0 && errno == EEXIST);
	assert(unlinkat(dir, second, 0) == 0);

	/* Existing v1 records retain their LTK and authentication policy. */
	memcpy(replacement.magic, "FBLESC1", 8);
	fd = openat(dir, second, O_WRONLY | O_CREAT | O_EXCL, 0600);
	assert(fd >= 0 && write(fd, &replacement, BOND_V1_SIZE) == BOND_V1_SIZE);
	assert(close(fd) == 0);
	result = replacement;
	assert(load_bond(dir, second, &result, false) != 0 && errno == EACCES);
	assert(load_bond(dir, second, &result, true) == 0);
	assert(memcmp(result.ltk, replacement.ltk, 16) == 0 &&
	    memcmp(result.irk, (uint8_t[16]){0}, 16) == 0);
	assert(unlinkat(dir, name, 0) == 0 && unlinkat(dir, "symlink", 0) == 0 &&
	    unlinkat(dir, second, 0) == 0);
	close(dir);
	assert(rmdir(path) == 0);
	puts("LE bond persistence, privacy, previous-format compatibility and authenticated reuse passed");
}

static void
malformed_response(const uint8_t *packet, size_t length)
{
	struct att_session session = { .mtu = 23, .timeout = 2 };
	int fd[2], status;
	pid_t pid;

	assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, fd) == 0);
	pid = fork();
	assert(pid >= 0);
	if (pid == 0) {
		close(fd[0]);
		session.fd = fd[1];
		read_value(&session, 3);
		_exit(0);
	}
	close(fd[1]);
	expect_packet(fd[0], (const uint8_t[]){0x0a, 3, 0}, 3);
	reply(fd[0], packet, length);
	assert(waitpid(pid, &status, 0) == pid);
	assert(WIFEXITED(status) && WEXITSTATUS(status) == 1);
	close(fd[0]);
}

static void
server_test(void)
{
	struct gatt_server server;
	uint8_t out[GATT_SERVER_MTU_MAX];
	size_t n;

	gatt_server_init(&server, 128, (const uint8_t *)"hello", 5);
	assert(gatt_server_request(&server, (const uint8_t[]){2,64,0}, 3, out) == 3);
	assert(out[0] == 3 && le16dec(out + 1) == 128 && server.mtu == 64);
	n = gatt_server_request(&server, (const uint8_t[]){0x10,1,0,7,0,0,0x28}, 7, out);
	assert(n == 8 && out[0] == 0x11 && out[1] == 6 &&
	    le16dec(out + 2) == 1 && le16dec(out + 4) == 3);
	n = gatt_server_request(&server, (const uint8_t[]){0x10,4,0,7,0,0,0x28}, 7, out);
	assert(n == 22 && out[1] == 20 && le16dec(out + 4) == 7);
	n = gatt_server_request(&server, (const uint8_t[]){4,6,0,7,0}, 5, out);
	assert(n == 20 && out[1] == 2 && le16dec(out + 2) == 6);
	n = gatt_server_request(&server, (const uint8_t[]){4,7,0,7,0}, 5, out);
	assert(n == 6 && out[1] == 1 && le16dec(out + 4) == 0x2902);
	n = gatt_server_request(&server, (const uint8_t[]){0x0a,6,0}, 3, out);
	assert(n == 6 && out[0] == 0x0b && memcmp(out + 1, "hello", 5) == 0);
	n = gatt_server_request(&server, (const uint8_t[]){0x12,7,0,2,0}, 5, out);
	assert(n == 1 && out[0] == 0x13);
	n = gatt_server_request(&server, (const uint8_t[]){0x12,6,0,1,2}, 5, out);
	assert(n == 1 && gatt_server_event(&server, out) == 5 && out[0] == 0x1d);
	assert(gatt_server_request(&server, (const uint8_t[]){0x52,6,0,3}, 4, out) == 0);
	assert(gatt_server_event(&server, out) == 0);
	assert(gatt_server_request(&server, (const uint8_t[]){0x1e}, 1, out) == 0);
	assert(gatt_server_event(&server, out) == 4 && out[3] == 3);
	assert(gatt_server_request(&server, (const uint8_t[]){0x16,6,0,0,0,4,5}, 7, out) == 7);
	assert(gatt_server_request(&server, (const uint8_t[]){0x16,6,0,2,0,6,7}, 7, out) == 7);
	assert(server.value_len == 1 && server.value[0] == 3);
	assert(gatt_server_request(&server, (const uint8_t[]){0x18,0}, 2, out) == 1);
	assert(server.value_len == 1 && server.value[0] == 3);
	assert(gatt_server_request(&server, (const uint8_t[]){0x16,6,0,0,0,4,5}, 7, out) == 7);
	assert(gatt_server_request(&server, (const uint8_t[]){0x16,6,0,2,0,6,7}, 7, out) == 7);
	assert(gatt_server_request(&server, (const uint8_t[]){0x18,1}, 2, out) == 1);
	assert(server.value_len == 4 && memcmp(server.value, (const uint8_t[]){4,5,6,7}, 4) == 0);
	assert(gatt_server_request(&server, (const uint8_t[]){0x0c,6,0,8,0}, 5, out) == 5 && out[4] == 7);
	assert(gatt_server_request(&server, (const uint8_t[]){0x12,3,0,1}, 4, out) == 5 && out[4] == 3);
	assert(gatt_server_request(&server, (const uint8_t[]){0x12,7,0,4,0}, 5, out) == 5 && out[4] == 0x0d);
	gatt_server_init(&server, 64, NULL, 0);
	assert(server.subscription == 0 && !server.indication_pending && !server.preparing);
	puts("GATT server discovery, permissions, subscriptions and transactional writes passed");
}

static void
audio_peer(int fd)
{
	const uint8_t codec[] = {0x12, 9, 0, 1, 1, 1, 1, 2, 6, 0, 0, 0, 0, 13,
	    2, 1, 8, 2, 2, 1, 3, 4, 80, 0, 2, 5, 1};
	uint8_t state[3 + 25 + 13] = {0x1b, 10, 0, 1, BAP_ASE_CODEC};
	uint8_t *ase = state + 3;
	uint8_t command[32] = {0x12, 9, 0};
	size_t n;

	ase[3] = 2;
	le16enc(ase + 5, 20);
	ase[10] = 0xff; ase[11] = 0xff;
	ase[19] = BAP_CODEC_LC3;
	ase[24] = 13;
	memcpy(ase + 25, codec + 14, 13);
	expect_packet(fd, codec, sizeof(codec));
	/* The state and control point notifications can precede the ATT reply. */
	reply(fd, state, sizeof(state));
	reply(fd, (const uint8_t[]){0x1b, 9, 0, 1, 1, 2, 0, 0}, 8);
	reply(fd, (const uint8_t[]){0x1b, 9, 0, 1, 1, 1, 0, 0}, 8);
	reply(fd, (const uint8_t[]){0x13}, 1);
	n = bap_config_qos(command + 3, 1, 0, 0, 10000, 0, 2, 80, 2, 10, 30000);
	expect_packet(fd, command, n + 3);
	reply(fd, (const uint8_t[]){0x13}, 1);
	reply(fd, (const uint8_t[]){0x1b, 9, 0, 2, 1, 1, 0, 0}, 8);
	/* The characteristic value is the ASE ID, state and configured QoS. */
	ase[0] = 1;
	ase[1] = BAP_ASE_QOS;
	memcpy(ase + 2, command + 6, 15);
	reply(fd, state, 3 + 17);
	expect_packet(fd, (const uint8_t[]){0x12, 9, 0, 3, 1, 1, 4, 3, 2, 4, 0}, 11);
	reply(fd, (const uint8_t[]){0x13}, 1);
	reply(fd, (const uint8_t[]){0x1b, 9, 0, 3, 1, 1, 0, 0}, 8);
	reply(fd, (const uint8_t[]){0x1b, 10, 0, 1, BAP_ASE_STREAMING, 0, 0, 0}, 8);
	expect_packet(fd, (const uint8_t[]){0x12, 9, 0, 5, 1, 1}, 6);
	reply(fd, state, 3 + 17);
	reply(fd, (const uint8_t[]){0x13}, 1);
	reply(fd, (const uint8_t[]){0x1b, 9, 0, 5, 1, 1, 0, 0}, 8);
	expect_packet(fd, (const uint8_t[]){0x12, 9, 0, 8, 1, 1}, 6);
	reply(fd, (const uint8_t[]){0x13}, 1);
	reply(fd, (const uint8_t[]){0x1b, 9, 0, 8, 1, 1, 0, 0}, 8);
	reply(fd, (const uint8_t[]){0x1b, 10, 0, 1, BAP_ASE_IDLE}, 5);
}

static void
test_audio(void)
{
	struct bap_lc3_capability caps;
	struct audio_session audio = { .control = 9,
	    .ases = {[1] = { .handle = 10, .direction = BAP_ASE_SINK }} };
	struct att_session session = { .mtu = 64, .timeout = 3 };
	uint8_t data[32];
	int pair[2], status;
	pid_t pid;
	const uint8_t ltv[] = {3, 1, 0x80, 0, 2, 2, 3, 5, 4, 40, 0, 120, 0};
	uint8_t pac[] = {1, 6, 0, 0, 0, 0, sizeof(ltv),
	    3, 1, 0x80, 0, 2, 2, 3, 5, 4, 40, 0, 120, 0, 0};

	assert(bap_lc3_capability(ltv, sizeof(ltv), &caps));
	assert(caps.frequency_mask == 0x80 && caps.min_octets == 40 &&
	    caps.max_octets == 120 && caps.channel_mask == 1);
	assert(bap_parse_pacs(pac, sizeof(pac), NULL, NULL));
	for (size_t i = 0; i < sizeof(pac); i++)
		assert(!bap_parse_pacs(pac, i, NULL, NULL));
	pac[12] = 1; /* Duplicate sampling frequency LTV type. */
	assert(!bap_parse_pacs(pac, sizeof(pac), NULL, NULL));
	assert(bap_config_qos(data, 1, 0, 0, 10000, 0, 2, 80, 2, 10, 30000) == 18);
	assert(le16dec(data + 5) == 10000 && le16dec(data + 10) == 80 &&
	    le16dec(data + 15) == 30000);
	assert(bap_config_qos(data, 1, 0, 0, 10000, 0, 4, 80, 2, 10, 30000) == 18);
	assert(bap_config_qos(data, 1, 0, 0, 10000, 0, 7, 80, 2, 10, 30000) == 18);
	assert(bap_config_qos(data, 1, 0, 0, 10000, 0, 0, 80, 2, 10, 30000) == 0);
	assert(bap_config_qos(data, 1, 0, 0, 10000, 0, 8, 80, 2, 10, 30000) == 0);
	assert(bap_config_qos(data, 1, 0, 0, 10000, 0, 2, 80, 16, 10, 30000) == 0);
	assert(bap_config_qos(data, 1, 0, 0, 10000, 0, 2, 4096, 2, 10, 30000) == 0);
	assert(bap_config_codec_channels(data, 1, 8, 1, 80, 2, 3) == 30);
	assert(data[10] == 19 && data[24] == 5 && data[25] == 3 && le32dec(data + 26) == 3);
	assert(bap_config_codec_channels(data, 1, 9, 1, 80, 2, 3) == 0);
	assert(bap_config_codec_channels(data, 1, 8, 1, 80, 2, 7) == 0);
	assert(bap_ase_valid((const uint8_t[]){1, BAP_ASE_IDLE}, 2));
	assert(!bap_ase_valid((const uint8_t[]){1, BAP_ASE_CODEC}, 2));
	assert(!bap_ase_valid((const uint8_t[]){1, BAP_ASE_STREAMING, 0, 0, 1}, 5));
	uint8_t qos_state[17] = {1, BAP_ASE_QOS, 0, 0, 0xff, 0, 0, 0, 2, 80, 0, 2, 10, 0, 0, 0, 0};
	assert(bap_ase_valid(qos_state, sizeof(qos_state)));
	qos_state[8] = 4;
	assert(bap_ase_valid(qos_state, sizeof(qos_state)));
	qos_state[8] = 7;
	assert(bap_ase_valid(qos_state, sizeof(qos_state)));
	qos_state[8] = 0;
	assert(!bap_ase_valid(qos_state, sizeof(qos_state)));
	qos_state[8] = 8;
	assert(!bap_ase_valid(qos_state, sizeof(qos_state)));
	qos_state[8] = 2;
	qos_state[11] = 16;
	assert(!bap_ase_valid(qos_state, sizeof(qos_state)));
	uint8_t codec_state[3 + 25 + 13] = {1, BAP_ASE_CODEC};
	uint8_t *codec_ase = codec_state;
	codec_ase[3] = 2;
	le16enc(codec_ase + 5, 20);
	codec_ase[10] = 0xff;
	codec_ase[11] = 0xff;
	codec_ase[19] = BAP_CODEC_LC3;
	codec_ase[24] = 13;
	memcpy(codec_ase + 25, ltv, sizeof(ltv));
	assert(bap_ase_valid(codec_ase, 25 + 13));
	codec_ase[3] = 4;
	assert(bap_ase_valid(codec_ase, 25 + 13));
	codec_ase[3] = 0;
	assert(bap_ase_valid(codec_ase, 25 + 13));
	codec_ase[3] = 8;
	assert(!bap_ase_valid(codec_ase, 25 + 13));
	codec_ase[3] = 2;
	codec_ase[4] = 16;
	assert(!bap_ase_valid(codec_ase, 25 + 13));
	codec_ase[4] = 0;
	codec_ase[13] = 1;
	assert(!bap_ase_valid(codec_ase, 25 + 13));
	assert(bap_ase_next(BAP_ASE_SOURCE, BAP_ASE_ENABLING, 4) == 1U << BAP_ASE_STREAMING);
	assert(bap_ase_next(BAP_ASE_SOURCE, BAP_ASE_DISABLING, 6) == 1U << BAP_ASE_QOS);
	assert(bap_ase_next(BAP_ASE_SINK, BAP_ASE_ENABLING, 4) == 0);

	assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, pair) == 0);
	pid = fork();
	assert(pid >= 0);
	if (pid == 0) {
		close(pair[0]);
		audio_peer(pair[1]);
		close(pair[1]);
		_exit(0);
	}
	close(pair[1]);
	session.fd = pair[0];
	session.notification = audio_response;
	session.notification_arg = &audio;
	size_t len = bap_config_codec(data, 1, 8, 1, 80, 2);
	assert(len == 24 && audio_control(&session, &audio, data, len) &&
	    audio.ases[1].owned && audio.ases[1].state == BAP_ASE_CODEC);
	len = bap_config_qos(data, 1, 0, 0, 10000, 0, 2, 80, 2, 10, 30000);
	assert(audio_control(&session, &audio, data, len) && audio.ases[1].state == BAP_ASE_QOS);
	uint8_t enable[] = {3, 1, 1, 4, 3, 2, 4, 0};
	assert(audio_control(&session, &audio, enable, sizeof(enable)) &&
	    audio.ases[1].state == BAP_ASE_STREAMING);
	uint8_t start[] = {4, 1, 1};
	assert(!audio_control(&session, &audio, start, sizeof(start)));
	uint8_t disable[] = {5, 1, 1};
	assert(audio_control(&session, &audio, disable, sizeof(disable)) &&
	    audio.ases[1].state == BAP_ASE_QOS);
	uint8_t release[] = {8, 1, 1};
	assert(audio_control(&session, &audio, release, sizeof(release)) &&
	    !audio.ases[1].owned && audio.ases[1].state == BAP_ASE_IDLE);
	close(pair[0]);
	assert(waitpid(pid, &status, 0) == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0);
	puts("LE Audio PACS, LC3 codec/QoS framing and verified ASCS state transitions passed");
}

int
main(int argc, char **argv)
{
	struct att_session session = { .mtu = 23, .timeout = 2 };
	uint8_t value[ATT_VALUE_MAX], oversized[24] = { 0x0b };
	pid_t pid;
	int fd[2], status;

	if (argc == 2 && strcmp(argv[1], "--audio") == 0) {
		test_audio();
		return (0);
	}
	if (argc == 2 && strcmp(argv[1], "--native-input") == 0) {
		alarm(35);
		hogp_native_test();
		return (0);
	}
	assert(argc == 1);
	server_test();
	alarm(20);
	bond_test();
	hogp_test();
	assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, fd) == 0);
	pid = fork();
	assert(pid >= 0);
	if (pid == 0) {
		close(fd[0]);
		peer(fd[1]);
		_exit(0);
	}
	close(fd[1]);
	session.fd = fd[0];
	discover(&session, true, 1, UINT16_MAX);
	discover(&session, false, 1, 5);
	read_value(&session, 3);
	assert(parse_hex("aBcD", value) == 2);
	write_value(&session, 3, value, 2);
	discover_descriptors(&session, 4, 5);
	subscribe(&session, 3, 5, 1, 1);
	assert(session.subscribed_handle == 0);
	close(fd[0]);
	assert(waitpid(pid, &status, 0) == pid);
	assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
	fflush(stdout);
	malformed_response(oversized, sizeof(oversized));
	malformed_response((const uint8_t[]){0x01, 0x12, 3, 0, 1}, 5);
	malformed_response((const uint8_t[]){0x1d, 3}, 2);
	malformed_response((const uint8_t[]){0x23, 3, 0, 3, 0, 1}, 6);
	malformed_response((const uint8_t[]){0x1b, 0, 0, 1}, 4);
	puts("ATT discovery, read/write, subscription, indication and malformed packet checks passed");
	return (0);
}
