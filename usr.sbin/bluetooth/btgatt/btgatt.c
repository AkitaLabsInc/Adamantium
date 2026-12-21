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
#include <limits.h>
#include <poll.h>
#include <signal.h>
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
#define ATT_NOTIFY 0x1b
#define ATT_INDICATE 0x1d
#define ATT_CONFIRM 0x1e
#define ATT_MULT_NOTIFY 0x23
#define GATT_CCCD 0x2902

struct att_session {
	int fd;
	uint16_t mtu;
	unsigned int timeout;
	uint16_t subscribed_handle;
	uint16_t subscribed_events;
};

static volatile sig_atomic_t stop_requested;

static void
usage(void)
{
	fprintf(stderr, "usage: btgatt [-e] [-r] [-a local-address] [-m mtu] [-t seconds] "
	    "remote-address services|characteristics [start end]|descriptors [start end]|"
	    "read handle|write handle hex|subscribe handle cccd notify|indicate [seconds]\n");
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

static bool
wait_ready_until(int fd, short events, int64_t deadline, bool interruptible)
{
	struct pollfd pfd = { .fd = fd, .events = events };
	int n;
	int64_t remaining;

	for (;;) {
		if (interruptible && stop_requested)
			return (false);
		remaining = deadline - now_ms();
		if (remaining <= 0)
			return (false);
		/*
		 * Bound the cancellation wait even if a signal arrives between
		 * the flag check and poll().
		 */
		n = poll(&pfd, 1, (int)MIN(remaining,
		    interruptible ? 100 : INT_MAX));
		if (n == 0)
			continue;
		if (n < 0 && errno == EINTR)
			continue;
		if (n < 0)
			err(1, "poll");
		if ((pfd.revents & events) != 0)
			return (true);
		errx(1, "Bluetooth connection closed");
	}
}

static void
wait_ready(int fd, short events, int64_t deadline)
{
	if (!wait_ready_until(fd, events, deadline, false))
		errx(1, "ATT operation timed out");
}

static void
send_pdu(struct att_session *s, const uint8_t *pdu, size_t len, int64_t deadline)
{
	ssize_t n;

	if (len == 0 || len > s->mtu)
		errx(1, "ATT packet exceeds negotiated MTU");
	for (;;) {
		wait_ready(s->fd, POLLOUT, deadline);
		n = send(s->fd, pdu, len, MSG_NOSIGNAL | MSG_EOR);
		if (n < 0 && (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK))
			continue;
		if (n != (ssize_t)len)
			err(1, "send ATT packet");
		return;
	}
}

static size_t
receive_pdu(struct att_session *s, uint8_t response[ATT_MTU_MAX],
    int64_t deadline, bool interruptible)
{
	struct iovec iov = { response, ATT_MTU_MAX };
	struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1 };
	ssize_t n;

	for (;;) {
		if (!wait_ready_until(s->fd, POLLIN, deadline, interruptible))
			return (0);
		msg.msg_flags = 0;
		n = recvmsg(s->fd, &msg, 0);
		if (n < 0 && (errno == EINTR || errno == EAGAIN ||
		    errno == EWOULDBLOCK))
			continue;
		if (n < 0)
			err(1, "receive ATT packet");
		if (n == 0 || n > s->mtu || (msg.msg_flags & MSG_TRUNC) != 0)
			errx(1, "invalid ATT packet length");
		return (n);
	}
}

static void
emit_event(const struct att_session *s, uint16_t handle, bool indication,
    const uint8_t *value, size_t len)
{
	if (s->subscribed_handle != handle ||
	    (s->subscribed_events & (indication ? 2 : 1)) == 0)
		return;
	printf("%s 0x%04x ", indication ? "indication" : "notification", handle);
	for (size_t i = 0; i < len; i++)
		printf("%02x", value[i]);
	putchar('\n');
	fflush(stdout);
}

/* Notifications can arrive before the response to an outstanding request. */
static bool
handle_event(struct att_session *s, const uint8_t *pdu, size_t len,
    int64_t deadline)
{
	uint8_t confirmation = ATT_CONFIRM;
	uint16_t handle, size;
	size_t off;

	switch (pdu[0]) {
	case ATT_NOTIFY:
	case ATT_INDICATE:
		if (len < 3 || len - 3 > ATT_VALUE_MAX || le16dec(pdu + 1) == 0)
			errx(1, "invalid ATT notification or indication");
		if (pdu[0] == ATT_INDICATE)
			send_pdu(s, &confirmation, 1, deadline);
		emit_event(s, le16dec(pdu + 1), pdu[0] == ATT_INDICATE,
		    pdu + 3, len - 3);
		return (true);
	case ATT_MULT_NOTIFY:
		/* Validate every tuple before delivering the first notification. */
		if (len < 5)
			errx(1, "truncated multiple handle notification");
		for (off = 1; off < len; off += 4 + size) {
			if (len - off < 4 || le16dec(pdu + off) == 0)
				errx(1, "invalid multiple handle notification");
			size = le16dec(pdu + off + 2);
			if (size > len - off - 4 || size > ATT_VALUE_MAX)
				errx(1, "invalid multiple handle value length");
		}
		for (off = 1; off < len; off += 4 + size) {
			handle = le16dec(pdu + off);
			size = le16dec(pdu + off + 2);
			emit_event(s, handle, false, pdu + off + 4, size);
		}
		return (true);
	default:
		return (false);
	}
}

/* Return an ATT error code, or zero and the complete matching response. */
static uint8_t
request(struct att_session *s, const uint8_t *pdu, size_t size, uint8_t opcode,
    uint8_t response[ATT_MTU_MAX], size_t *length)
{
	int64_t deadline = now_ms() + s->timeout * 1000;
	size_t n;

	send_pdu(s, pdu, size, deadline);
	for (;;) {
		n = receive_pdu(s, response, deadline, false);
		if (n == 0)
			errx(1, "ATT operation timed out");
		if (handle_event(s, response, n, deadline))
			continue;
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
discover_descriptors(struct att_session *s, uint16_t start, uint16_t end)
{
	uint8_t pdu[5] = { 0x04 }, response[ATT_MTU_MAX], status;
	size_t length, entry_size;
	uint16_t handle, last;

	le16enc(pdu + 3, end);
	for (;;) {
		le16enc(pdu + 1, start);
		status = request(s, pdu, sizeof(pdu), 0x05, response, &length);
		if (status == ATT_NOT_FOUND)
			return;
		if (status != 0)
			errx(1, "GATT descriptor discovery failed (0x%02x)", status);
		if (length < 2 || (response[1] != 1 && response[1] != 2))
			errx(1, "invalid ATT Find Information format");
		entry_size = response[1] == 1 ? 4 : 18;
		if (length <= 2 || (length - 2) % entry_size != 0)
			errx(1, "invalid ATT Find Information entries");
		last = start - 1;
		for (size_t off = 2; off < length; off += entry_size) {
			handle = le16dec(response + off);
			if (handle <= last || handle > end)
				errx(1, "invalid descriptor handle");
			printf("0x%04x ", handle);
			print_uuid(response + off + 2, entry_size - 2);
			last = handle;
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
write_attribute(struct att_session *s, uint16_t handle, const uint8_t *value,
    size_t size)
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
}

static void
write_value(struct att_session *s, uint16_t handle, const uint8_t *value, size_t size)
{
	write_attribute(s, handle, value, size);
	puts("Written");
}

static uint16_t
read_cccd(struct att_session *s, uint16_t handle)
{
	uint8_t pdu[7] = { 0x08 }, response[ATT_MTU_MAX], status;
	size_t length;

	/* Read by Type on the exact handle also verifies that it is a CCCD. */
	le16enc(pdu + 1, handle);
	le16enc(pdu + 3, handle);
	le16enc(pdu + 5, GATT_CCCD);
	status = request(s, pdu, sizeof(pdu), 0x09, response, &length);
	if (status != 0)
		errx(1, "read client configuration failed (0x%02x)", status);
	if (length != 6 || response[1] != 4 || le16dec(response + 2) != handle ||
	    le16dec(response + 4) > 3)
		errx(1, "invalid client characteristic configuration");
	return (le16dec(response + 4));
}

static void
stop_subscription(int signo __unused)
{
	stop_requested = 1;
}

static void
subscribe(struct att_session *s, uint16_t handle, uint16_t cccd,
    uint16_t events, unsigned int seconds)
{
	struct sigaction action = { .sa_handler = stop_subscription }, oldint,
	    oldterm;
	uint8_t response[ATT_MTU_MAX], value[2];
	uint16_t previous;
	size_t len;
	int64_t deadline;

	previous = read_cccd(s, cccd);
	stop_requested = 0;
	sigemptyset(&action.sa_mask);
	if (sigaction(SIGINT, &action, &oldint) != 0 ||
	    sigaction(SIGTERM, &action, &oldterm) != 0)
		err(1, "install subscription signal handler");
	s->subscribed_handle = handle;
	s->subscribed_events = events;
	if ((previous & events) == 0) {
		le16enc(value, previous | events);
		write_attribute(s, cccd, value, sizeof(value));
	}
	deadline = seconds == 0 ? INT64_MAX : now_ms() + seconds * 1000LL;
	while (!stop_requested) {
		len = receive_pdu(s, response, deadline, true);
		if (len == 0)
			break;
		if (!handle_event(s, response, len, now_ms() + s->timeout * 1000))
			errx(1, "unexpected ATT event 0x%02x", response[0]);
	}
	s->subscribed_handle = 0;
	s->subscribed_events = 0;
	if ((previous & events) == 0) {
		le16enc(value, previous);
		write_attribute(s, cccd, value, sizeof(value));
	}
	sigaction(SIGINT, &oldint, NULL);
	sigaction(SIGTERM, &oldterm, NULL);
}

int
main(int argc, char **argv)
{
	struct att_session session = { .timeout = 10 };
	struct sockaddr_l2cap remote = { .l2cap_len = sizeof(remote), .l2cap_family = AF_BLUETOOTH,
	    .l2cap_cid = NG_L2CAP_ATT_CID, .l2cap_bdaddr_type = BDADDR_LE_PUBLIC };
	bdaddr_t local, *source = NULL;
	uint16_t mtu = ATT_MTU_MAX, start = 1, end = UINT16_MAX, events = 0;
	unsigned int seconds = 0;
	uint8_t value[ATT_VALUE_MAX];
	size_t size = 0;
	bool encrypted = false, services, chars, descriptors, rd, wr, sub;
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
	descriptors = strcmp(argv[1], "descriptors") == 0;
	rd = strcmp(argv[1], "read") == 0;
	wr = strcmp(argv[1], "write") == 0;
	sub = strcmp(argv[1], "subscribe") == 0;
	if ((chars || descriptors) && argc == 4) {
		start = number(argv[2], 1, UINT16_MAX);
		end = number(argv[3], start, UINT16_MAX);
	} else if ((rd && argc == 3) || (wr && argc == 4)) {
		start = number(argv[2], 1, UINT16_MAX);
		if (wr)
			size = parse_hex(argv[3], value);
	} else if (sub && (argc == 5 || argc == 6)) {
		start = number(argv[2], 1, UINT16_MAX - 1);
		end = number(argv[3], start + 1, UINT16_MAX);
		if (strcmp(argv[4], "notify") == 0)
			events = 1;
		else if (strcmp(argv[4], "indicate") == 0)
			events = 2;
		else
			usage();
		if (argc == 6)
			seconds = number(argv[5], 1, UINT16_MAX);
	} else if (!(services || chars || descriptors) || argc != 2)
		usage();
	connect_att(&session, &remote, source, encrypted, mtu);
	if (services || chars)
		discover(&session, services, start, end);
	else if (descriptors)
		discover_descriptors(&session, start, end);
	else if (sub)
		subscribe(&session, start, end, events, seconds);
	else if (rd)
		read_value(&session, start);
	else
		write_value(&session, start, value, size);
	close(session.fd);
	return (0);
}
