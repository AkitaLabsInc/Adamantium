/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * GATT client using the native LE ATT fixed L2CAP channel.
 */
#include <sys/param.h>
#include <sys/socket.h>
#include <sys/endian.h>
#include <sys/ioctl.h>

#include <dev/hid/vhid.h>

#include <ctype.h>
#include <err.h>
#include <errno.h>
#include <fcntl.h>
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
#include "bond.h"
#include "gatt_server.h"
#include "bap.h"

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
#define GATT_HID_SERVICE 0x1812
#define GATT_HID_REPORT_MAP 0x2a4b
#define GATT_HID_REPORT 0x2a4d
#define GATT_HID_PROTOCOL_MODE 0x2a4e
#define GATT_REPORT_REFERENCE 0x2908
#define HOGP_MAX_SERVICES 8
#define HOGP_MAX_CHARACTERISTICS 128
#define HOGP_MAX_REPORTS 64

struct hogp_report {
	uint16_t service, handle, cccd, previous;
	uint8_t id;
	int input_fd;
	uint16_t input_size;
};

struct att_session {
	int fd;
	uint16_t mtu, local_mtu;
	unsigned int timeout;
	uint16_t subscribed_handle;
	uint16_t subscribed_events;
	const struct hogp_report *reports;
	size_t nreports;
	int input_error;
	void (*notification)(void *, uint16_t, const uint8_t *, size_t);
	void *notification_arg;
};

static volatile sig_atomic_t stop_requested;

static void
usage(void)
{
	fprintf(stderr, "usage: btgatt [-e] [-r] [-a local-address] [-m mtu] [-t seconds] [-n node] [-b] [-j] "
	    "remote-address services|characteristics [start end]|descriptors [start end]|"
	    "read handle|write handle hex|subscribe handle cccd notify|indicate [seconds]|pair|forget|resolve-bond|controller-add|controller-remove|serve [hex]|hid [seconds]|hid-input [seconds]|audio-info|audio-session\n");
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
emit_event(struct att_session *s, uint16_t handle, bool indication,
    const uint8_t *value, size_t len)
{
	if (s->notification != NULL)
		s->notification(s->notification_arg, handle, value, len);
	if (s->reports != NULL) {
		for (size_t i = 0; i < s->nreports; i++) {
			const struct hogp_report *report = &s->reports[i];

			if (report->handle != handle || indication)
				continue;
			if (report->input_fd >= 0) {
				uint8_t packet[VHID_MAX_REPORT];
				size_t prefix = report->id != 0;
				ssize_t written;

				if (len != report->input_size || len > sizeof(packet) - prefix) {
					s->input_error = EMSGSIZE;
					stop_requested = 1;
					return;
				}
				if (prefix != 0)
					packet[0] = report->id;
				memcpy(packet + prefix, value, len);
				do {
					written = write(report->input_fd, packet, len + prefix);
				} while (written < 0 && errno == EINTR && !stop_requested);
				if (written < 0 && errno == EINTR && stop_requested)
					return;
				if (written < 0 || (size_t)written != len + prefix) {
					s->input_error = written < 0 ? errno : EIO;
					stop_requested = 1;
					return;
				}
				break;
			}
			printf("hid-report 0x%04x %u ", report->service, report->id);
			for (size_t j = 0; j < len; j++)
				printf("%02x", value[j]);
			putchar('\n');
			fflush(stdout);
			break;
		}
		return;
	}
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
    bool encrypted, uint16_t mtu, bool negotiate)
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
	s->local_mtu = mtu;
	if (negotiate && mtu > ATT_MTU_MIN) {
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

typedef void gatt_declaration_handler(void *, uint16_t, uint16_t, uint8_t,
    const uint8_t *, size_t);

static void
walk_declarations(struct att_session *s, bool services, uint16_t start, uint16_t end,
    gatt_declaration_handler *handler, void *arg)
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
				handler(arg, handle, last, 0, response + off + 4, entry_size - 4);
			} else {
				uint16_t value = le16dec(response + off + 3);
				if (value <= handle || value > end)
					errx(1, "invalid characteristic value handle");
				last = value;
				handler(arg, handle, value, response[off + 2], response + off + 5, entry_size - 5);
			}
		}
		if (last == end)
			return;
		start = last + 1;
	}
}

static void
print_declaration(void *arg, uint16_t handle, uint16_t value, uint8_t properties,
    const uint8_t *uuid, size_t length)
{
	if (*(const bool *)arg)
		printf("0x%04x-0x%04x ", handle, value);
	else
		printf("0x%04x value=0x%04x properties=0x%02x ", handle, value, properties);
	print_uuid(uuid, length);
}

static void
discover(struct att_session *s, bool services, uint16_t start, uint16_t end)
{
	walk_declarations(s, services, start, end, print_declaration, &services);
}

typedef void gatt_descriptor_handler(void *, uint16_t, const uint8_t *, size_t);

static void
walk_descriptors(struct att_session *s, uint16_t start, uint16_t end,
    gatt_descriptor_handler *handler, void *arg)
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
			handler(arg, handle, response + off + 2, entry_size - 2);
			last = handle;
		}
		if (last == end)
			return;
		start = last + 1;
	}
}

static void
print_descriptor(void *arg __unused, uint16_t handle, const uint8_t *uuid, size_t length)
{
	printf("0x%04x ", handle);
	print_uuid(uuid, length);
}

static void
discover_descriptors(struct att_session *s, uint16_t start, uint16_t end)
{
	walk_descriptors(s, start, end, print_descriptor, NULL);
}

static size_t
read_attribute(struct att_session *s, uint16_t handle, uint8_t value[ATT_VALUE_MAX])
{
	uint8_t pdu[5], response[ATT_MTU_MAX], status;
	size_t size = 3, length, offset = 0;

	pdu[0] = 0x0a;
	le16enc(pdu + 1, handle);
	for (;;) {
		status = request(s, pdu, size, offset == 0 ? 0x0b : 0x0d, response, &length);
		if (offset != 0 && (status == ATT_INVALID_OFFSET || status == ATT_NOT_LONG))
			break;
		if (status != 0)
			errx(1, "GATT read failed (0x%02x)", status);
		if (length - 1 > ATT_VALUE_MAX - offset)
			errx(1, "GATT value exceeds ATT maximum length");
		memcpy(value + offset, response + 1, length - 1);
		offset += length - 1;
		if (length < s->mtu || offset == ATT_VALUE_MAX)
			break;
		pdu[0] = 0x0c;
		le16enc(pdu + 3, offset);
		size = 5;
	}
	return (offset);
}

static void
read_value(struct att_session *s, uint16_t handle)
{
	uint8_t value[ATT_VALUE_MAX];
	size_t length = read_attribute(s, handle, value);

	for (size_t i = 0; i < length; i++)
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

static uint8_t
write_attribute_status(struct att_session *s, uint16_t handle, const uint8_t *value,
    size_t size)
{
	uint8_t pdu[ATT_MTU_MAX] = { 0x12 }, response[ATT_MTU_MAX], status;
	size_t length;

	if (size > s->mtu - 3)
		errx(1, "value exceeds negotiated write MTU");
	le16enc(pdu + 1, handle);
	memcpy(pdu + 3, value, size);
	status = request(s, pdu, size + 3, 0x13, response, &length);
	if (status == 0 && length != 1)
		errx(1, "invalid GATT write response");
	return (status);
}

static void
write_attribute(struct att_session *s, uint16_t handle, const uint8_t *value, size_t size)
{
	uint8_t status = write_attribute_status(s, handle, value, size);

	if (status != 0)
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

struct hogp_service_range {
	uint16_t start, end;
};

struct hogp_services {
	struct hogp_service_range ranges[HOGP_MAX_SERVICES];
	size_t count;
};

struct gatt_characteristic {
	uint16_t declaration, value, uuid;
	uint8_t properties;
};

struct gatt_characteristics {
	struct gatt_characteristic entries[HOGP_MAX_CHARACTERISTICS];
	size_t count;
};

struct hogp_descriptors {
	uint16_t reference, cccd;
};

static uint16_t
uuid16(const uint8_t *uuid, size_t length)
{
	static const uint8_t base[] = { 0xfb, 0x34, 0x9b, 0x5f, 0x80, 0, 0, 0x80,
	    0, 0x10, 0, 0 };

	if (length == 2)
		return (le16dec(uuid));
	if (length == 16 && memcmp(uuid, base, sizeof(base)) == 0 &&
	    uuid[14] == 0 && uuid[15] == 0)
		return (le16dec(uuid + 12));
	return (0);
}

static void
hogp_service(void *arg, uint16_t start, uint16_t end, uint8_t properties __unused,
    const uint8_t *uuid, size_t length)
{
	struct hogp_services *services = arg;

	if (uuid16(uuid, length) != GATT_HID_SERVICE)
		return;
	if (services->count == nitems(services->ranges))
		errx(1, "too many HID services");
	services->ranges[services->count++] = (struct hogp_service_range){ start, end };
}

static void
collect_characteristic(void *arg, uint16_t declaration, uint16_t value, uint8_t properties,
    const uint8_t *uuid, size_t length)
{
	struct gatt_characteristics *chars = arg;

	if (chars->count == nitems(chars->entries))
		errx(1, "too many HID characteristics");
	chars->entries[chars->count++] = (struct gatt_characteristic){
	    declaration, value, uuid16(uuid, length), properties };
}

static void
hogp_descriptor(void *arg, uint16_t handle, const uint8_t *uuid, size_t length)
{
	struct hogp_descriptors *desc = arg;
	uint16_t *slot;

	switch (uuid16(uuid, length)) {
	case GATT_REPORT_REFERENCE:
		slot = &desc->reference;
		break;
	case GATT_CCCD:
		slot = &desc->cccd;
		break;
	default:
		return;
	}
	if (*slot != 0)
		errx(1, "duplicate HID report descriptor");
	*slot = handle;
}

static void
hogp_report_mode(struct att_session *s, const struct gatt_characteristic *ch)
{
	uint8_t value[ATT_VALUE_MAX], pdu[4] = { 0x52, 0, 0, 1 };

	if (read_attribute(s, ch->value, value) != 1 || value[0] > 1)
		errx(1, "invalid HID Protocol Mode");
	if (value[0] == 1)
		return;
	if ((ch->properties & 0x04) == 0)
		errx(1, "HID Protocol Mode is not writable");
	le16enc(pdu + 1, ch->value);
	send_pdu(s, pdu, sizeof(pdu), now_ms() + s->timeout * 1000);
	if (read_attribute(s, ch->value, value) != 1 || value[0] != 1)
		errx(1, "HID device did not enter Report Protocol Mode");
}

static int
hogp_open_input(const char *identity, uint16_t service, const uint8_t *map, size_t length)
{
	struct vhid_create create = {0};
	int fd;

	if (length > sizeof(create.descriptor))
		errx(1, "HID Report Map exceeds the native input transport limit");
	create.descriptor_length = length;
	memcpy(create.descriptor, map, length);
	snprintf(create.name, sizeof(create.name), "Bluetooth LE HID %s", identity);
	snprintf(create.serial, sizeof(create.serial), "%s-%04x", identity, service);
	fd = open("/dev/vhid", O_WRONLY | O_CLOEXEC);
	if (fd < 0)
		err(1, "open /dev/vhid");
	if (ioctl(fd, VHID_CREATE, &create) != 0)
		err(1, "create native HID input device");
	return (fd);
}

static size_t
hogp_discover(struct att_session *s, struct hogp_report reports[HOGP_MAX_REPORTS],
    const char *input_identity)
{
	struct hogp_services services = {0};
	uint8_t value[ATT_VALUE_MAX];
	size_t count = 0, length;

	walk_declarations(s, true, 1, UINT16_MAX, hogp_service, &services);
	if (services.count == 0)
		errx(1, "no HID-over-GATT service found");
	for (size_t i = 0; i < services.count; i++) {
		const struct hogp_service_range *range = &services.ranges[i];
		struct gatt_characteristics chars = {0};
		uint16_t map = 0;
		int input_fd = -1;
		size_t first_report = count;

		walk_declarations(s, false, range->start, range->end, collect_characteristic, &chars);
		for (size_t j = 0; j < chars.count; j++) {
			const struct gatt_characteristic *ch = &chars.entries[j];

			if (ch->uuid == GATT_HID_REPORT_MAP) {
				if (map != 0)
					errx(1, "duplicate HID Report Map");
				map = ch->value;
			} else if (ch->uuid == GATT_HID_PROTOCOL_MODE)
				hogp_report_mode(s, ch);
		}
		if (map == 0 || (length = read_attribute(s, map, value)) == 0)
			errx(1, "missing HID Report Map");
		if (input_identity != NULL)
			input_fd = hogp_open_input(input_identity, range->start, value, length);
		else {
			printf("hid-report-map 0x%04x ", range->start);
			for (size_t j = 0; j < length; j++)
				printf("%02x", value[j]);
			putchar('\n');
		}
		for (size_t j = 0; j < chars.count; j++) {
			const struct gatt_characteristic *ch = &chars.entries[j];
			struct hogp_descriptors desc = {0};
			uint16_t end = j + 1 == chars.count ? range->end : chars.entries[j + 1].declaration - 1;

			if (ch->uuid != GATT_HID_REPORT)
				continue;
			if (ch->value < end)
				walk_descriptors(s, ch->value + 1, end, hogp_descriptor, &desc);
			if (desc.reference == 0 || read_attribute(s, desc.reference, value) != 2 ||
			    value[1] < 1 || value[1] > 3)
				errx(1, "invalid HID Report Reference");
			if (value[1] != 1)
				continue;
			if (desc.cccd == 0 || (ch->properties & 0x10) == 0 || count == HOGP_MAX_REPORTS)
				errx(1, "invalid HID input report configuration");
			for (size_t k = 0; k < count; k++)
				if (reports[k].service == range->start && reports[k].id == value[0])
					errx(1, "duplicate HID input report identifier");
			struct vhid_input_size input = { .report_id = value[0] };

			if (input_fd >= 0 && ioctl(input_fd, VHID_GET_INPUT_SIZE, &input) != 0)
				err(1, "HID Report Reference absent from Report Map");
			reports[count++] = (struct hogp_report){ .service = range->start,
			    .handle = ch->value, .cccd = desc.cccd, .id = value[0],
			    .input_fd = input_fd, .input_size = input.size };
		}
		if (input_fd >= 0) {
			/* Every input report defined by the Report Map must have a
			 * corresponding GATT Report characteristic. */
			for (unsigned int id = 0; id <= UINT8_MAX; id++) {
				struct vhid_input_size input = { .report_id = id };
				bool found = false;

				if (ioctl(input_fd, VHID_GET_INPUT_SIZE, &input) != 0) {
					if (errno != ENOENT)
						err(1, "query native HID input report");
					continue;
				}
				for (size_t j = first_report; j < count; j++)
					found |= reports[j].id == id;
				if (!found)
					errx(1, "missing GATT characteristic for HID input report %u", id);
			}
		}
	}
	fflush(stdout);
	if (count == 0)
		errx(1, "no HID input reports found");
	return (count);
}

static void
hogp_capture(struct att_session *s, unsigned int seconds, const char *input_identity)
{
	struct hogp_report reports[HOGP_MAX_REPORTS];
	struct sigaction action = { .sa_handler = stop_subscription }, oldint, oldterm;
	uint8_t response[ATT_MTU_MAX], value[2];
	uint8_t status = 0, restore_status = 0;
	size_t count, length, configured = 0;
	int64_t deadline;

	count = hogp_discover(s, reports, input_identity);
	for (size_t i = 0; i < count; i++)
		reports[i].previous = read_cccd(s, reports[i].cccd);
	stop_requested = 0;
	sigemptyset(&action.sa_mask);
	if (sigaction(SIGINT, &action, &oldint) != 0 || sigaction(SIGTERM, &action, &oldterm) != 0)
		err(1, "install HID subscription signal handler");
	s->reports = reports;
	s->nreports = count;
	s->input_error = 0;
	while (configured < count && !stop_requested) {
		struct hogp_report *report = &reports[configured];

		if ((report->previous & 1) == 0) {
			le16enc(value, report->previous | 1);
			status = write_attribute_status(s, report->cccd, value, sizeof(value));
			if (status != 0)
				break;
		}
		configured++;
	}
	deadline = seconds == 0 ? INT64_MAX : now_ms() + seconds * 1000LL;
	while (status == 0 && !stop_requested) {
		length = receive_pdu(s, response, deadline, true);
		if (length == 0)
			break;
		if (!handle_event(s, response, length, now_ms() + s->timeout * 1000))
			errx(1, "unexpected HID ATT event 0x%02x", response[0]);
	}
	s->reports = NULL;
	s->nreports = 0;
	for (size_t i = 0; i < configured; i++) {
		if ((reports[i].previous & 1) == 0) {
			uint8_t result;

			le16enc(value, reports[i].previous);
			result = write_attribute_status(s, reports[i].cccd, value, sizeof(value));
			if (result != 0)
				restore_status = result;
		}
	}
	sigaction(SIGINT, &oldint, NULL);
	sigaction(SIGTERM, &oldterm, NULL);
	for (size_t i = 0; i < count; i++)
		if (reports[i].input_fd >= 0 &&
		    (i == 0 || reports[i].service != reports[i - 1].service))
			close(reports[i].input_fd);
	if (restore_status != 0)
		errx(1, "HID subscription restoration failed (0x%02x)", restore_status);
	if (status != 0)
		errx(1, "HID subscription failed (0x%02x)", status);
	if (s->input_error != 0)
		errc(1, s->input_error, "HID input report");
}

struct audio_services {
	uint16_t pacs_start, pacs_end, ascs_start, ascs_end;
};

struct audio_ase {
	uint16_t handle, cccd, previous;
	uint8_t direction, state;
	unsigned int updates;
	bool owned, subscribed;
};

struct audio_session {
	uint16_t control, cccd;
	struct audio_ase ases[256];
	uint8_t expected_opcode, expected_ase, result, reason;
	bool waiting, done, invalid_state;
};

static void
audio_service(void *arg, uint16_t start, uint16_t end, uint8_t properties __unused,
    const uint8_t *uuid, size_t length)
{
	struct audio_services *services = arg;

	switch (uuid16(uuid, length)) {
	case BAP_PACS:
		if (services->pacs_start != 0)
			errx(1, "duplicate PACS");
		services->pacs_start = start;
		services->pacs_end = end;
		break;
	case BAP_ASCS:
		if (services->ascs_start != 0)
			errx(1, "duplicate ASCS");
		services->ascs_start = start;
		services->ascs_end = end;
		break;
	}
}

static void
audio_pac(const void *arg, const uint8_t *codec, const struct bap_lc3_capability *cap)
{
	printf("%s codec=%#x", (const char *)arg, codec[0]);
	if (cap != NULL)
		printf(" LC3 frequencies=%#x durations=%#x channels=%#x octets=%u-%u frames=%u",
		    cap->frequency_mask, cap->duration_mask, cap->channel_mask,
		    cap->min_octets, cap->max_octets, cap->max_frames);
	putchar('\n');
}

static void
audio_preferences(unsigned int ase, const uint8_t *data)
{
	printf("ASE %u preferences framing=%u phy=%u rtn=%u latency=%u "
	    "delay-min=%u delay-max=%u preferred-min=%u preferred-max=%u\n",
	    ase, data[2], data[3], data[4], le16dec(data + 5),
	    bap_le24(data + 7), bap_le24(data + 10),
	    bap_le24(data + 13), bap_le24(data + 16));
}

static void
audio_discover(struct att_session *s, struct audio_session *audio)
{
	struct audio_services services = {0};
	struct gatt_characteristics chars = {0};
	uint8_t value[ATT_VALUE_MAX];
	size_t length;

	walk_declarations(s, true, 1, UINT16_MAX, audio_service, &services);
	if (!services.pacs_start || !services.ascs_start)
		errx(1, "LE Audio PACS and ASCS are required");
	walk_declarations(s, false, services.pacs_start, services.pacs_end,
	    collect_characteristic, &chars);
	for (size_t i = 0; i < chars.count; i++) {
		const struct gatt_characteristic *ch = &chars.entries[i];

		if (ch->uuid == BAP_AVAILABLE_CONTEXTS) {
			length = read_attribute(s, ch->value, value);
			if (length != 4)
				errx(1, "Invalid Available Audio Contexts");
			printf("PACS contexts sink=%#x source=%#x\n",
			    le16dec(value), le16dec(value + 2));
			continue;
		}
		if (ch->uuid == BAP_SINK_LOCATIONS || ch->uuid == BAP_SOURCE_LOCATIONS) {
			length = read_attribute(s, ch->value, value);
			if (length != 4)
				errx(1, "Invalid Audio Locations");
			printf("PACS locations %s=%#x\n",
			    ch->uuid == BAP_SINK_LOCATIONS ? "sink" : "source",
			    le32dec(value));
			continue;
		}
		if (ch->uuid != BAP_SINK_PAC && ch->uuid != BAP_SOURCE_PAC)
			continue;
		length = read_attribute(s, ch->value, value);
		if (!bap_parse_pacs(value, length, NULL, NULL) ||
		    !bap_parse_pacs(value, length, audio_pac,
		    ch->uuid == BAP_SINK_PAC ? "sink" : "source"))
			errx(1, "invalid Published Audio Capabilities record");
	}
	chars.count = 0;
	walk_declarations(s, false, services.ascs_start, services.ascs_end,
	    collect_characteristic, &chars);
	for (size_t i = 0; i < chars.count; i++) {
		const struct gatt_characteristic *ch = &chars.entries[i];

		if (ch->uuid == BAP_CONTROL_POINT) {
			struct hogp_descriptors descriptors = {0};
			uint16_t last = i + 1 < chars.count ?
			    chars.entries[i + 1].declaration - 1 : services.ascs_end;

			if (audio->control != 0 || ch->value >= last ||
			    (ch->properties & 0x18) != 0x18)
				errx(1, "invalid ASE Control Point");
			walk_descriptors(s, ch->value + 1, last, hogp_descriptor, &descriptors);
			audio->control = ch->value;
			audio->cccd = descriptors.cccd;
		} else if (ch->uuid == BAP_SINK_ASE || ch->uuid == BAP_SOURCE_ASE) {
			struct hogp_descriptors descriptors = {0};
			struct audio_ase *ase;
			uint16_t last = i + 1 < chars.count ?
			    chars.entries[i + 1].declaration - 1 : services.ascs_end;

			length = read_attribute(s, ch->value, value);
			if (!bap_ase_valid(value, length) ||
			    audio->ases[value[0]].handle != 0 || ch->value >= last ||
			    (ch->properties & 0x12) != 0x12)
				errx(1, "invalid Audio Stream Endpoint");
			walk_descriptors(s, ch->value + 1, last, hogp_descriptor, &descriptors);
			if (descriptors.cccd == 0)
				errx(1, "ASE state notifications unavailable");
			ase = &audio->ases[value[0]];
			*ase = (struct audio_ase){ .handle = ch->value,
			    .cccd = descriptors.cccd, .state = value[1],
			    .direction = ch->uuid == BAP_SINK_ASE ? BAP_ASE_SINK : BAP_ASE_SOURCE };
			printf("ASE %u %s state=%u handle=%#x\n", value[0],
			    ch->uuid == BAP_SINK_ASE ? "sink" : "source", value[1], ch->value);
			if (value[1] == BAP_ASE_CODEC)
				audio_preferences(value[0], value);
		}
	}
	if (audio->control == 0 || audio->cccd == 0)
		errx(1, "ASE Control Point notification is unavailable");
}

static void
audio_response(void *arg, uint16_t handle, const uint8_t *data, size_t len)
{
	struct audio_session *audio = arg;

	if (handle != audio->control) {
		for (unsigned int i = 1; i <= UINT8_MAX; i++) {
			struct audio_ase *ase = &audio->ases[i];

			if (ase->handle != handle || handle == 0)
				continue;
			if (!bap_ase_valid(data, len) || data[0] != i) {
				audio->invalid_state = true;
				return;
			}
			ase->state = data[1];
			ase->updates++;
			if (ase->state == BAP_ASE_CODEC)
				audio_preferences(i, data);
			else if (ase->state == BAP_ASE_QOS)
				printf("ASE %u qos cig=%u cis=%u interval=%u framing=%u phy=%u "
				    "sdu=%u rtn=%u latency=%u delay=%u\n", i, data[2], data[3],
				    bap_le24(data + 4), data[7], data[8], le16dec(data + 9),
				    data[11], le16dec(data + 12), bap_le24(data + 14));
			printf("ASE %u state=%u\n", i, ase->state);
			fflush(stdout);
			return;
		}
		return;
	}
	if (!audio->waiting)
		return;
	/* Ignore unrelated control point notifications, including another
	 * endpoint's operation. Only the outstanding command can complete. */
	if (len != 0 && data[0] != audio->expected_opcode)
		return;
	if (len >= 3 && data[1] == 1 && data[2] != audio->expected_ase)
		return;
	if (len != 5 || (data[1] != 1 && data[1] != 0xff)) {
		audio->result = 0xff;
	} else {
		audio->result = data[3];
		audio->reason = data[4];
	}
	audio->done = true;
}

static bool
audio_control(struct att_session *s, struct audio_session *audio, uint8_t *pdu,
    size_t len)
{
	uint8_t response[ATT_MTU_MAX], status;
	struct audio_ase *ase;
	unsigned int expected, updates;
	int64_t deadline;
	size_t n;

	if (len < 3 || pdu[2] == 0 || len > s->mtu - 3 || audio->invalid_state)
		return (false);
	ase = &audio->ases[pdu[2]];
	expected = bap_ase_next(ase->direction, ase->state, pdu[0]);
	if (ase->handle == 0 || expected == 0)
		return (false);
	updates = ase->updates;
	audio->expected_opcode = pdu[0];
	audio->expected_ase = pdu[2];
	audio->done = false;
	audio->waiting = true;
	audio->result = audio->reason = 0xff;
	status = write_attribute_status(s, audio->control, pdu, len);
	deadline = now_ms() + s->timeout * 1000LL;
	while (status == 0 && !audio->done && !audio->invalid_state) {
		n = receive_pdu(s, response, deadline, true);
		if (n == 0 || !handle_event(s, response, n, deadline))
			break;
	}
	audio->waiting = false;
	if (!audio->done || audio->result != 0 || status != 0 || audio->invalid_state) {
		fprintf(stderr, "ASCS opcode %#x ASE %u ATT=%#x response=%#x reason=%#x\n",
		    pdu[0], pdu[2], status, audio->result, audio->reason);
		return (false);
	}
	/* A successful control point reply and the corresponding observed
	 * ASE state are separate protocol messages and may arrive in either
	 * order. Re-read an unchanged state after an idempotent command. */
	if (pdu[0] != 8)
		ase->owned = true;
	if ((expected & (1U << ase->state)) != 0 && ase->updates == updates) {
		uint8_t value[ATT_VALUE_MAX];
		size_t length = read_attribute(s, ase->handle, value);

		audio_response(audio, ase->handle, value, length);
	}
	while (!audio->invalid_state && ((expected & (1U << ase->state)) == 0 ||
	    ase->updates == updates)) {
		n = receive_pdu(s, response, deadline, true);
		if (n == 0 || !handle_event(s, response, n, deadline))
			break;
	}
	if (audio->invalid_state || (expected & (1U << ase->state)) == 0 ||
	    ase->updates == updates) {
		fprintf(stderr, "ASE %u did not reach the expected state after opcode %#x\n",
		    pdu[2], pdu[0]);
		return (false);
	}
	if (pdu[0] == 8)
		ase->owned = false;
	printf("ASCS opcode %#x ASE %u accepted\n", pdu[0], pdu[2]);
	fflush(stdout);
	return (true);
}

static bool
audio_number(const char *arg, uint32_t limit, uint32_t *value)
{
	char *end;
	unsigned long n;

	errno = 0;
	n = strtoul(arg, &end, 0);
	if (arg[0] == '-' || end == arg || *end != '\0' || errno != 0 || n > limit)
		return (false);
	*value = n;
	return (true);
}

static size_t
audio_command(char *line, uint8_t *pdu)
{
	char *word, *save, *cmd;
	uint32_t arg[10];
	size_t n = 0;

	cmd = strtok_r(line, " \t\r\n", &save);
	if (cmd == NULL)
		return (0);
	while ((word = strtok_r(NULL, " \t\r\n", &save)) != NULL) {
		if (n == nitems(arg) || !audio_number(word, 0xffffff, &arg[n]))
			return (0);
		n++;
	}
	if (n == 0 || arg[0] == 0 || arg[0] > UINT8_MAX)
		return (0);
	if (strcmp(cmd, "codec") == 0 && (n == 5 || n == 6) && arg[1] <= 8 &&
	    arg[2] <= 1 && arg[3] <= 400 && arg[4] <= 3)
		return (bap_config_codec_channels(pdu, arg[0], arg[1], arg[2],
		    arg[3], arg[4], n == 6 ? arg[5] : 0));
	if (strcmp(cmd, "qos") == 0 && n == 10 && arg[1] <= 0xef && arg[2] <= 0xef &&
	    arg[4] <= 1 && arg[5] <= 7 && arg[6] <= 0xfff && arg[7] <= 15 &&
	    arg[8] <= 4000)
		return (bap_config_qos(pdu, arg[0], arg[1], arg[2], arg[3],
		    arg[4], arg[5], arg[6], arg[7], arg[8], arg[9]));
	pdu[1] = 1;
	pdu[2] = arg[0];
	if (strcmp(cmd, "enable") == 0 && n == 2 && arg[1] <= UINT16_MAX) {
		pdu[0] = 3;
		pdu[3] = 4; /* Streaming Audio Context LTV. */
		pdu[4] = 3;
		pdu[5] = 2;
		le16enc(pdu + 6, arg[1]);
		return (8);
	}
	if (n != 1)
		return (0);
	if (strcmp(cmd, "start") == 0) pdu[0] = 4;
	else if (strcmp(cmd, "disable") == 0) pdu[0] = 5;
	else if (strcmp(cmd, "stop") == 0) pdu[0] = 6;
	else if (strcmp(cmd, "release") == 0) pdu[0] = 8;
	else return (0);
	return (3);
}

static void
audio_capture(struct att_session *s, bool interactive)
{
	struct audio_session audio = {0};
	struct sigaction action = { .sa_handler = stop_subscription }, oldint, oldterm;
	uint8_t value[2], pdu[32], response[ATT_MTU_MAX];
	char line[256];
	uint16_t previous;
	bool failed = false;
	size_t len;

	audio_discover(s, &audio);
	if (!interactive)
		return;
	previous = read_cccd(s, audio.cccd);
	/* Read every previous CCCD before changing any of them. */
	for (unsigned int i = 1; i <= UINT8_MAX; i++)
		if (audio.ases[i].handle != 0)
			audio.ases[i].previous = read_cccd(s, audio.ases[i].cccd);
	s->notification = audio_response;
	s->notification_arg = &audio;
	stop_requested = 0;
	sigemptyset(&action.sa_mask);
	if (sigaction(SIGINT, &action, &oldint) != 0 || sigaction(SIGTERM, &action, &oldterm) != 0)
		err(1, "Audio session signal handler");
	le16enc(value, previous | 1);
	if (!(previous & 1) && write_attribute_status(s, audio.cccd, value, sizeof(value)) != 0) {
		failed = true;
		goto restore;
	}
	for (unsigned int i = 1; i <= UINT8_MAX; i++) {
		struct audio_ase *ase = &audio.ases[i];
		uint8_t state[ATT_VALUE_MAX];

		if (ase->handle == 0)
			continue;
		le16enc(value, ase->previous | 1);
		if (!(ase->previous & 1) &&
		    write_attribute_status(s, ase->cccd, value, sizeof(value)) != 0) {
			failed = true;
			goto restore;
		}
		ase->subscribed = true;
		/* Close the discovery/subscription race by reading the live state. */
		len = read_attribute(s, ase->handle, state);
		audio_response(&audio, ase->handle, state, len);
	}
	if (audio.invalid_state) {
		failed = true;
		goto restore;
	}
	setvbuf(stdin, NULL, _IONBF, 0);
	puts("ASCS ready (codec, qos, enable, start, disable, stop, release, quit)");
	fflush(stdout);
	while (!stop_requested) {
		struct pollfd pollfds[2] = {
		    { .fd = STDIN_FILENO, .events = POLLIN },
		    { .fd = s->fd, .events = POLLIN },
		};
		int n = poll(pollfds, nitems(pollfds), 100);

		if (n < 0 && errno == EINTR)
			continue;
		if (n < 0)
			err(1, "poll audio session");
		if (pollfds[1].revents & POLLIN) {
			int64_t deadline = now_ms() + s->timeout * 1000LL;

			len = receive_pdu(s, response, deadline, true);
			if (len != 0 && !handle_event(s, response, len, deadline))
				errx(1, "unexpected ASCS event");
			if (audio.invalid_state) {
				failed = true;
				break;
			}
		} else if (pollfds[1].revents & (POLLHUP | POLLERR))
			break;
		if (!(pollfds[0].revents & (POLLIN | POLLHUP)))
			continue;
		if (fgets(line, sizeof(line), stdin) == NULL || strcmp(line, "quit\n") == 0)
			break;
		if (strchr(line, '\n') == NULL && !feof(stdin)) {
			fprintf(stderr, "ASCS command too long\n");
			failed = true;
			break;
		}
		len = audio_command(line, pdu);
		if (len == 0 || !audio_control(s, &audio, pdu, len)) {
			fprintf(stderr, "ASCS command failed\n");
			failed = true;
			break;
		}
	}
restore:
	stop_requested = 0;
	for (unsigned int i = 1; i <= UINT8_MAX; i++)
		if (audio.ases[i].owned &&
		    audio.ases[i].state != BAP_ASE_IDLE &&
		    audio.ases[i].state != BAP_ASE_RELEASING) {
			uint8_t release[] = {8, 1, i};

			if (!audio_control(s, &audio, release, sizeof(release)))
				failed = true;
		}
	for (unsigned int i = 1; i <= UINT8_MAX; i++) {
		struct audio_ase *ase = &audio.ases[i];

		if (ase->subscribed && !(ase->previous & 1)) {
			le16enc(value, ase->previous);
			if (write_attribute_status(s, ase->cccd, value, sizeof(value)) != 0)
				failed = true;
		}
	}
	le16enc(value, previous);
	if (!(previous & 1) && write_attribute_status(s, audio.cccd, value, sizeof(value)) != 0)
		failed = true;
	s->notification = NULL;
	s->notification_arg = NULL;
	sigaction(SIGINT, &oldint, NULL);
	sigaction(SIGTERM, &oldterm, NULL);
	if (failed)
		errx(1, "Audio session failed");
}

static void
serve(struct att_session *session, const uint8_t *value, size_t length)
{
	struct gatt_server server;
	struct sigaction action = { .sa_handler = stop_subscription }, oldint, oldterm;
	uint8_t packet[ATT_MTU_MAX], response[ATT_MTU_MAX];
	size_t received, n;
	int64_t indication_deadline = 0;

	gatt_server_init(&server, session->local_mtu, value, length);
	stop_requested = 0;
	sigemptyset(&action.sa_mask);
	if (sigaction(SIGINT, &action, &oldint) != 0 ||
	    sigaction(SIGTERM, &action, &oldterm) != 0)
		err(1, "install server signal handler");
	printf("GATT service f87cb001-32ac-499b-9643-6103a47631b1, value handle 0x0006\n");
	fflush(stdout);
	while (!stop_requested) {
		int64_t deadline = now_ms() + 1000;
		if (server.indication_pending && now_ms() >= indication_deadline)
			errx(1, "GATT indication confirmation timed out");
		received = receive_pdu(session, packet, deadline, true);
		if (received == 0)
			continue;
		n = gatt_server_request(&server, packet, received, response);
		session->mtu = server.mtu;
		if (n != 0)
			send_pdu(session, response, n, now_ms() + session->timeout * 1000);
		n = gatt_server_event(&server, response);
		if (n != 0) {
			send_pdu(session, response, n, now_ms() + session->timeout * 1000);
			if (response[0] == ATT_INDICATE)
				indication_deadline = now_ms() + 30000;
		}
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
	bool encrypted = false, services, chars, descriptors, rd, wr, sub, server, hid, hid_input;
	bool audio_info, audio_session;
	int ch, bond_fd = -1, audio_lock = -1;
	uint16_t acl_handle = UINT16_MAX;
	char identity_name[48];
	const char *node = NULL;
	bool bond = false, just_works = false;

	while ((ch = getopt(argc, argv, "era:m:t:n:bj")) != -1) {
		switch (ch) {
		case 'e': encrypted = true; break;
		case 'r': remote.l2cap_bdaddr_type = BDADDR_LE_RANDOM; break;
		case 'n': node = optarg; break;
		case 'b': bond = true; break;
		case 'j': just_works = true; break;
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
	if (argc == 2 && (strcmp(argv[1], "pair") == 0 || strcmp(argv[1], "forget") == 0)) {
		bool pair = strcmp(argv[1], "pair") == 0;
		if (node == NULL || bond || encrypted || (just_works && !pair))
			usage();
		bond_fd = btgatt_bond(node, &remote, source, pair ? BOND_PAIR : BOND_FORGET,
		    just_works, session.timeout, NULL, NULL);
		if (bond_fd < 0)
			err(1, "%s LE bond", pair ? "create" : "forget");
		if (pair) {
			close(bond_fd);
			printf("LE Secure Connections bond saved (%s)\n",
			    just_works ? "Just Works" : "authenticated");
		}
		return (0);
	}
	if ((bond && node == NULL) || (just_works && !bond))
		usage();
	if (argc == 2 && (strcmp(argv[1], "controller-add") == 0 ||
	    strcmp(argv[1], "controller-remove") == 0)) {
		bool add = strcmp(argv[1], "controller-add") == 0;
		if (!bond || encrypted)
			usage();
		if (btgatt_bond(node, &remote, source, add ? BOND_CONTROLLER_ADD :
		    BOND_CONTROLLER_REMOVE, just_works, session.timeout, NULL, NULL) < 0)
			err(1, "update LE resolving list");
		puts(add ? "Controller address resolution enabled for saved peer" :
		    "Peer removed from controller resolving list");
		return (0);
	}
	if (argc == 2 && strcmp(argv[1], "resolve-bond") == 0) {
		if (!bond || encrypted)
			usage();
		if (btgatt_bond(node, &remote, source, BOND_LOOKUP,
		    just_works, session.timeout, NULL, identity_name) < 0)
			err(1, "resolve saved LE bond");
		printf("Bond identity=%s\n", identity_name);
		return (0);
	}
	if (node != NULL) {
		bdaddr_t adapter;
		if (!bt_devaddr(node, &adapter) ||
		    (source != NULL && bacmp(source, &adapter) != 0))
			errx(1, "Invalid or mismatched Bluetooth controller");
		local = adapter;
		source = &local;
	}
	services = strcmp(argv[1], "services") == 0;
	chars = strcmp(argv[1], "characteristics") == 0;
	descriptors = strcmp(argv[1], "descriptors") == 0;
	rd = strcmp(argv[1], "read") == 0;
	wr = strcmp(argv[1], "write") == 0;
	sub = strcmp(argv[1], "subscribe") == 0;
	server = strcmp(argv[1], "serve") == 0;
	hid = strcmp(argv[1], "hid") == 0;
	hid_input = strcmp(argv[1], "hid-input") == 0;
	audio_info = strcmp(argv[1], "audio-info") == 0;
	audio_session = strcmp(argv[1], "audio-session") == 0;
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
	} else if (server && (argc == 2 || argc == 3)) {
		if (!encrypted && !bond)
			usage();
		if (argc == 3)
			size = parse_hex(argv[2], value);
	} else if ((hid || hid_input) && (argc == 2 || argc == 3)) {
		if (!bond)
			usage();
		if (argc == 3)
			seconds = number(argv[2], 1, UINT16_MAX);
	} else if (audio_info || audio_session) {
		if (!bond || argc != 2)
			usage();
	} else if (!(services || chars || descriptors) || argc != 2)
		usage();
	if (audio_session) {
		audio_lock = btgatt_audio_lock(node);
		if (audio_lock < 0)
			err(1, "claim controller for LE Audio");
	}
	if (bond) {
		bond_fd = btgatt_bond(node, &remote, source, BOND_CONNECT, just_works,
		    session.timeout, audio_session ? &acl_handle : NULL,
		    audio_session ? identity_name : NULL);
		if (bond_fd < 0)
			err(1, "encrypt connection with saved LE bond");
		encrypted = true;
	}
	connect_att(&session, &remote, source, encrypted, mtu, !server);
	if (audio_session) {
		printf("ACL handle=%#x\n", acl_handle);
		printf("Bond identity=%s\n", identity_name);
		fflush(stdout);
	}
	if (server)
		serve(&session, value, size);
	else if (hid || hid_input)
		hogp_capture(&session, seconds, hid_input ? argv[0] : NULL);
	else if (audio_info || audio_session)
		audio_capture(&session, audio_session);
	else if (services || chars)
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
	if (bond_fd >= 0)
		close(bond_fd);
	if (audio_lock >= 0)
		close(audio_lock);
	return (0);
}
