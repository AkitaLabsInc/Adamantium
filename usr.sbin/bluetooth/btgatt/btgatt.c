/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * GATT client using the native LE ATT fixed L2CAP channel.
 */
#include <sys/param.h>
#include <sys/socket.h>
#include <sys/endian.h>

#include <ctype.h>
#include <err.h>
#include <errno.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define L2CAP_SOCKET_CHECKED
#include <bluetooth.h>

#define ATT_MTU_MIN 23
#define ATT_MTU_MAX 517
#define ATT_VALUE_MAX 512
#define ATT_ERROR 0x01
#define ATT_NOT_FOUND 0x0a
#define ATT_INVALID_OFFSET 0x07
#define ATT_NOT_LONG 0x0b

struct att_session {
	int fd;
	uint16_t mtu;
	unsigned int timeout;
};

static void
usage(void)
{
	fprintf(stderr, "usage: btgatt [-e] [-r] [-a local-address] [-m mtu] [-t seconds] "
	    "remote-address services|characteristics [start end]|read handle|write handle hex\n");
	exit(1);
}

static uint16_t
number(const char *s, uint16_t min, uint16_t max)
{
	const char *error;
	long long value;
	char *end;

	if (s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) {
		errno = 0;
		value = strtoll(s, &end, 16);
		if (errno != 0 || *end != '\0' || end == s || value < min || value > max)
			usage();
	} else {
		value = strtonum(s, min, max, &error);
		if (error != NULL)
			usage();
	}
	return ((uint16_t)value);
}

static int64_t
now_ms(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		err(1, "clock_gettime");
	return ((int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000);
}

static void
wait_ready(int fd, short events, int64_t deadline)
{
	struct pollfd pfd = { .fd = fd, .events = events };
	int n;
	int64_t remaining;

	for (;;) {
		remaining = deadline - now_ms();
		if (remaining <= 0)
			errx(1, "ATT operation timed out");
		n = poll(&pfd, 1, (int)remaining);
		if (n == 0)
			errx(1, "ATT operation timed out");
		if (n < 0 && errno == EINTR)
			continue;
		if (n < 0)
			err(1, "poll");
		if ((pfd.revents & events) != 0)
			return;
		errx(1, "Bluetooth connection closed");
	}
}

static void
send_pdu(struct att_session *s, const uint8_t *pdu, size_t len, int64_t deadline)
{
	ssize_t n;

	if (len == 0 || len > s->mtu)
		errx(1, "ATT packet exceeds negotiated MTU");
	for (;;) {
		wait_ready(s->fd, POLLOUT, deadline);
		n = send(s->fd, pdu, len, MSG_NOSIGNAL);
		if (n < 0 && (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK))
			continue;
		if (n != (ssize_t)len)
			err(1, "send ATT packet");
		return;
	}
}

/* Return an ATT error code, or zero and the complete matching response. */
static uint8_t
request(struct att_session *s, const uint8_t *pdu, size_t size, uint8_t opcode,
    uint8_t response[ATT_MTU_MAX], size_t *length)
{
	int64_t deadline = now_ms() + s->timeout * 1000;
	struct iovec iov = { response, ATT_MTU_MAX };
	struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1 };
	ssize_t n;
	uint8_t confirmation = 0x1e;

	send_pdu(s, pdu, size, deadline);
	for (;;) {
		wait_ready(s->fd, POLLIN, deadline);
		msg.msg_flags = 0;
		n = recvmsg(s->fd, &msg, 0);
		if (n < 0 && (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK))
			continue;
		if (n < 0)
			err(1, "receive ATT packet");
		if (n == 0 || n > s->mtu || (msg.msg_flags & MSG_TRUNC) != 0)
			errx(1, "invalid ATT packet length");
		if (response[0] == 0x1b || response[0] == 0x1d) {
			if (n < 3)
				errx(1, "truncated ATT notification or indication");
			if (response[0] == 0x1d)
				send_pdu(s, &confirmation, 1, deadline);
			continue;
		}
		if (response[0] == ATT_ERROR) {
			if (n != 5 || response[1] != pdu[0] || response[4] == 0)
				errx(1, "invalid ATT error response");
			return (response[4]);
		}
		if (response[0] != opcode)
			errx(1, "unexpected ATT response 0x%02x", response[0]);
		*length = n;
		return (0);
	}
}

static void
connect_att(struct att_session *s, const struct sockaddr_l2cap *remote, const bdaddr_t *local,
    bool encrypted, uint16_t mtu)
{
	struct sockaddr_l2cap src = { .l2cap_len = sizeof(src), .l2cap_family = AF_BLUETOOTH };
	uint16_t encrypt = encrypted, l2_mtu;
	socklen_t len = sizeof(l2_mtu);
	int error, n;
	uint8_t pdu[3] = { 0x02 }, response[ATT_MTU_MAX];
	size_t length;

	s->fd = socket(PF_BLUETOOTH, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, BLUETOOTH_PROTO_L2CAP);
	if (s->fd == -1)
		err(1, "L2CAP socket");
	if (local != NULL) {
		src.l2cap_bdaddr = *local;
		if (bind(s->fd, (struct sockaddr *)&src, sizeof(src)) != 0)
			err(1, "bind Bluetooth adapter");
	}
	if (encrypted && setsockopt(s->fd, SOL_L2CAP, SO_L2CAP_ENCRYPTED, &encrypt, sizeof(encrypt)) != 0)
		err(1, "require encrypted Bluetooth link");
	n = connect(s->fd, (const struct sockaddr *)remote, sizeof(*remote));
	if (n != 0) {
		if (errno != EINPROGRESS)
			err(1, "connect ATT channel");
		wait_ready(s->fd, POLLOUT, now_ms() + s->timeout * 1000);
		len = sizeof(error);
		if (getsockopt(s->fd, SOL_SOCKET, SO_ERROR, &error, &len) != 0)
			err(1, "connect ATT channel");
		if (error != 0) {
			errno = error;
			err(1, "connect ATT channel");
		}
	}
	len = sizeof(l2_mtu);
	if (getsockopt(s->fd, SOL_L2CAP, SO_L2CAP_OMTU, &l2_mtu, &len) != 0 || len != sizeof(l2_mtu))
		err(1, "query L2CAP MTU");
	mtu = MIN(mtu, l2_mtu);
	len = sizeof(l2_mtu);
	if (getsockopt(s->fd, SOL_L2CAP, SO_L2CAP_IMTU, &l2_mtu, &len) != 0 || len != sizeof(l2_mtu))
		err(1, "query L2CAP receive MTU");
	mtu = MIN(mtu, l2_mtu);
	if (mtu < ATT_MTU_MIN)
		errx(1, "L2CAP MTU is too small for ATT");
	s->mtu = ATT_MTU_MIN;
	if (mtu > ATT_MTU_MIN) {
		le16enc(pdu + 1, mtu);
		uint8_t status = request(s, pdu, sizeof(pdu), 0x03, response, &length);
		if (status == 0) {
			if (length != 3 || le16dec(response + 1) < ATT_MTU_MIN)
				errx(1, "invalid ATT MTU response");
			s->mtu = MIN(mtu, le16dec(response + 1));
		} else if (status != 0x06)
			errx(1, "ATT MTU exchange failed (0x%02x)", status);
	}
}

static void
print_uuid(const uint8_t *uuid, size_t length)
{
	for (size_t i = length; i > 0; i--) {
		printf("%02x", uuid[i - 1]);
		if (length == 16 && (i == 13 || i == 11 || i == 9 || i == 7))
			putchar('-');
	}
	putchar('\n');
}

static void
discover(struct att_session *s, bool services, uint16_t start, uint16_t end)
{
	uint8_t pdu[7], response[ATT_MTU_MAX], status, entry_size;
	size_t length;
	uint16_t handle, last;

	pdu[0] = services ? 0x10 : 0x08;
	le16enc(pdu + 3, end);
	le16enc(pdu + 5, services ? 0x2800 : 0x2803);
	for (;;) {
		le16enc(pdu + 1, start);
		status = request(s, pdu, sizeof(pdu), services ? 0x11 : 0x09, response, &length);
		if (status == ATT_NOT_FOUND)
			return;
		if (status != 0)
			errx(1, "GATT discovery failed (0x%02x)", status);
		if (length < 2)
			errx(1, "truncated discovery response");
		entry_size = response[1];
		if ((services && entry_size != 6 && entry_size != 20) ||
		    (!services && entry_size != 7 && entry_size != 21) ||
		    length <= 2 || (length - 2) % entry_size != 0)
			errx(1, "invalid discovery response entries");
		last = start - 1;
		for (size_t off = 2; off < length; off += entry_size) {
			handle = le16dec(response + off);
			if (handle <= last || handle > end)
				errx(1, "invalid GATT declaration handle");
			if (services) {
				last = le16dec(response + off + 2);
				if (last < handle || last > end)
					errx(1, "invalid GATT service range");
				printf("0x%04x-0x%04x ", handle, last);
				print_uuid(response + off + 4, entry_size - 4);
			} else {
				uint16_t value = le16dec(response + off + 3);
				if (value <= handle || value > end)
					errx(1, "invalid characteristic value handle");
				last = value;
				printf("0x%04x value=0x%04x properties=0x%02x ", handle, value, response[off + 2]);
				print_uuid(response + off + 5, entry_size - 5);
			}
		}
		if (last == end)
			return;
		start = last + 1;
	}
}

static void
read_value(struct att_session *s, uint16_t handle)
{
	uint8_t pdu[5], response[ATT_MTU_MAX], value[ATT_VALUE_MAX], status;
	size_t size = 3, length, offset = 0;

	pdu[0] = 0x0a;
	le16enc(pdu + 1, handle);
	for (;;) {
		status = request(s, pdu, size, offset == 0 ? 0x0b : 0x0d, response, &length);
		if (offset != 0 && (status == ATT_INVALID_OFFSET || status == ATT_NOT_LONG))
			break;
		if (status != 0)
			errx(1, "GATT read failed (0x%02x)", status);
		if (length - 1 > sizeof(value) - offset)
			errx(1, "GATT value exceeds ATT maximum length");
		memcpy(value + offset, response + 1, length - 1);
		offset += length - 1;
		if (length < s->mtu || offset == sizeof(value))
			break;
		pdu[0] = 0x0c;
		le16enc(pdu + 3, offset);
		size = 5;
	}
	for (size_t i = 0; i < offset; i++)
		printf("%02x", value[i]);
	putchar('\n');
}

static size_t
parse_hex(const char *hex, uint8_t *buf)
{
	size_t n = strlen(hex);
	const char *digits = "0123456789abcdef";

	if (n % 2 != 0 || n / 2 > ATT_VALUE_MAX)
		usage();
	for (size_t i = 0; i < n; i += 2) {
		const char *a = strchr(digits, tolower((unsigned char)hex[i]));
		const char *b = strchr(digits, tolower((unsigned char)hex[i + 1]));
		if (a == NULL || b == NULL)
			usage();
		buf[i / 2] = ((a - digits) << 4) | (b - digits);
	}
	return (n / 2);
}

static void
write_value(struct att_session *s, uint16_t handle, const uint8_t *value, size_t size)
{
	uint8_t pdu[ATT_MTU_MAX] = { 0x12 }, response[ATT_MTU_MAX], status;
	size_t length;

	if (size > s->mtu - 3)
		errx(1, "value exceeds negotiated write MTU");
	le16enc(pdu + 1, handle);
	memcpy(pdu + 3, value, size);
	status = request(s, pdu, size + 3, 0x13, response, &length);
	if (status != 0 || length != 1)
		errx(1, "GATT write failed (0x%02x)", status);
	puts("Written");
}

int
main(int argc, char **argv)
{
	struct att_session session = { .timeout = 10 };
	struct sockaddr_l2cap remote = { .l2cap_len = sizeof(remote), .l2cap_family = AF_BLUETOOTH,
	    .l2cap_cid = NG_L2CAP_ATT_CID, .l2cap_bdaddr_type = BDADDR_LE_PUBLIC };
	bdaddr_t local, *source = NULL;
	uint16_t mtu = ATT_MTU_MAX, start = 1, end = UINT16_MAX;
	uint8_t value[ATT_VALUE_MAX];
	size_t size = 0;
	bool encrypted = false, services, chars, rd, wr;
	int ch;

	while ((ch = getopt(argc, argv, "era:m:t:")) != -1) {
		switch (ch) {
		case 'e': encrypted = true; break;
		case 'r': remote.l2cap_bdaddr_type = BDADDR_LE_RANDOM; break;
		case 'a':
			if (!bt_aton(optarg, &local))
				usage();
			source = &local;
			break;
		case 'm': mtu = number(optarg, ATT_MTU_MIN, ATT_MTU_MAX); break;
		case 't': session.timeout = number(optarg, 1, 600); break;
		default: usage();
		}
	}
	argc -= optind;
	argv += optind;
	if (argc < 2 || !bt_aton(argv[0], &remote.l2cap_bdaddr))
		usage();
	services = strcmp(argv[1], "services") == 0;
	chars = strcmp(argv[1], "characteristics") == 0;
	rd = strcmp(argv[1], "read") == 0;
	wr = strcmp(argv[1], "write") == 0;
	if (chars && argc == 4) {
		start = number(argv[2], 1, UINT16_MAX);
		end = number(argv[3], start, UINT16_MAX);
	} else if ((rd && argc == 3) || (wr && argc == 4)) {
		start = number(argv[2], 1, UINT16_MAX);
		if (wr)
			size = parse_hex(argv[3], value);
	} else if (!(services || chars) || argc != 2)
		usage();
	connect_att(&session, &remote, source, encrypted, mtu);
	if (services || chars)
		discover(&session, services, start, end);
	else if (rd)
		read_value(&session, start);
	else
		write_value(&session, start, value, size);
	close(session.fd);
	return (0);
}
