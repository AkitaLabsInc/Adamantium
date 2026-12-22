/* SPDX-License-Identifier: BSD-2-Clause */
/* On a disposable host with tap10 configured as 192.0.2.1/24. */
#include <sys/types.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/uio.h>

#include <net/if.h>
#include <net/if_tap.h>
#include <netinet/in.h>
#include <arpa/inet.h>

#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void
check_frame(int fd, int sock, size_t size)
{
	struct sockaddr_in dst = {
		.sin_len = sizeof(dst), .sin_family = AF_INET,
		.sin_port = htons(39393),
		.sin_addr.s_addr = inet_addr("192.0.2.255"),
	};
	struct tap_frame_prefix first, second;
	const struct tap_frame_prefix empty = {0};
	struct pollfd pfd = { .fd = fd, .events = POLLIN };
	unsigned char payload[1200], frame[2048];
	struct iovec iov[] = { { frame, 21 }, { frame + 21, sizeof(frame) - 21 } };
	ssize_t n;
	size_t len;

	arc4random_buf(payload, size);
	if (sendto(sock, payload, size, 0, (struct sockaddr *)&dst,
	    sizeof(dst)) != (ssize_t)size)
		err(1, "sendto");
	for (int i = 0; i < 32; i++) {
		if (poll(&pfd, 1, 1000) != 1)
			errx(1, "no broadcast on TAP");
		memset(&first, 0xa5, sizeof(first));
		if (ioctl(fd, TAPGFRAMEPREFIX, &first) == -1 ||
		    ioctl(fd, TAPGFRAMEPREFIX, &second) == -1)
			err(1, "TAPGFRAMEPREFIX");
		if (memcmp(&first, &second, sizeof(first)) != 0)
			errx(1, "prefix not stable");
		n = readv(fd, iov, 2);
		if (n <= 0 || n != (ssize_t)first.length)
			errx(1, "wrong frame size");
		len = first.length < sizeof(first.data) ? first.length :
		    sizeof(first.data);
		if (memcmp(frame, first.data, len) != 0 ||
		    memcmp(first.data + len, empty.data,
		    sizeof(first.data) - len) != 0)
			errx(1, "incorrect prefix or padding");
		/* Ignore unrelated frames, including IPv6 neighbour discovery. */
		if ((size_t)n >= size && memcmp(frame + n - size, payload,
		    size) == 0)
			return;
	}
	errx(1, "broadcast payload missing");
}

int
main(void)
{
	struct tap_frame_prefix empty = {0}, frame;
	int fd, sock, one = 1, header;

	fd = open("/dev/tap10", O_RDWR | O_NONBLOCK);
	if (fd < 0)
		err(1, "open tap10");
	memset(&frame, 0xff, sizeof(frame));
	if (ioctl(fd, TAPGFRAMEPREFIX, &frame) == -1)
		err(1, "empty TAPGFRAMEPREFIX");
	if (memcmp(&frame, &empty, sizeof(frame)) != 0)
		errx(1, "expected an empty queue");
	sock = socket(AF_INET, SOCK_DGRAM, 0);
	if (sock < 0 || setsockopt(sock, SOL_SOCKET, SO_BROADCAST, &one,
	    sizeof(one)) != 0)
		err(1, "broadcast socket");
	check_frame(fd, sock, 48);
	check_frame(fd, sock, 1200);
	header = 10; /* Legacy VirtIO network header length. */
	if (ioctl(fd, TAPSVNETHDR, &header) == -1)
		err(1, "enable VirtIO header");
	if (ioctl(fd, TAPGFRAMEPREFIX, &frame) != -1 || errno != EOPNOTSUPP)
		errx(1, "expected raw frame inspection to be disabled");
	header = 0;
	if (ioctl(fd, TAPSVNETHDR, &header) == -1)
		err(1, "disable VirtIO header");
	check_frame(fd, sock, 64);
	puts("TAP prefix, header mode and direct scatter receive passed");
	return (0);
}
