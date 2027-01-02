/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * One TCP connection for the isolated migration lab. The observer sends
 * a run ID and a one-based record number. The guest echoes the request
 * only after syncing the record. Number zero requests a full readback.
 */
#define _GNU_SOURCE
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#ifdef __linux__
#include <sys/ioctl.h>
#include <linux/fs.h>
#include <sched.h>
#endif

#include <netinet/in.h>
#ifdef __FreeBSD__
#include <netinet/tcp.h>
#endif
#include <arpa/inet.h>
#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define	BLOCK		4096
#define	RECORDS		1024
#define	READY		5
#define	AFTER		8
#define	SECOND		1000000000ULL
#define	OBSERVER	"192.0.2.2"
#define	GUEST		"192.0.2.3"

static uint64_t
now(void)
{
	struct timespec ts;

	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		err(1, "clock_gettime");
	return (ts.tv_sec * SECOND + ts.tv_nsec);
}

static int
connection(bool observer)
{
	struct sockaddr_in local = { .sin_family = AF_INET };
	struct sockaddr_in peer = { .sin_family = AF_INET }, from;
	struct timeval timeout = { .tv_sec = 60 };
	struct pollfd pfd = { .events = POLLIN };
	socklen_t len = sizeof(from);
	int fd, one = 1;

	if (inet_pton(AF_INET, observer ? OBSERVER : GUEST, &local.sin_addr) != 1 ||
	    inet_pton(AF_INET, observer ? GUEST : OBSERVER, &peer.sin_addr) != 1)
		errx(1, "invalid lab address");
	if (observer)
		local.sin_port = htons(45000);
	else
		peer.sin_port = htons(45000);
	fd = socket(AF_INET, SOCK_STREAM, 0);
	if (fd < 0 ||
	    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one)) != 0 ||
	    bind(fd, (struct sockaddr *)&local, sizeof(local)) != 0)
		err(1, "bind lab socket");
	if (observer) {
		pfd.fd = fd;
		if (listen(fd, 1) != 0)
			err(1, "listen");
		if (poll(&pfd, 1, 60000) != 1 || !(pfd.revents & POLLIN))
			errx(1, "no guest connection");
		fd = accept(pfd.fd, (struct sockaddr *)&from, &len);
		if (fd < 0)
			err(1, "accept");
		close(pfd.fd);
		if (from.sin_addr.s_addr != peer.sin_addr.s_addr)
			errx(1, "unexpected guest address");
	}
	if (setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) ||
	    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)))
		err(1, "socket timeout");
	if (!observer && connect(fd, (struct sockaddr *)&peer, sizeof(peer)) != 0)
		err(1, "connect");
	return (fd);
}

struct request_info {
	uint64_t start;
	unsigned seq;
};

/* Inspect the still-open observer socket before err(3) drops the evidence. */
static void
report_failure(int fd, const struct request_info *req, const char *op,
    size_t left)
{
	int saved = errno;
#ifdef __FreeBSD__
	struct tcp_info info;
	socklen_t len = sizeof(info);
#else
	(void)fd;
#endif

	fprintf(stderr, "APP FAILURE record=%u op=%s remaining=%zu "
	    "elapsed_ms=%.3f", req->seq, op, left,
	    (now() - req->start) / 1000000.0);
#ifdef __FreeBSD__
	if (getsockopt(fd, IPPROTO_TCP, TCP_INFO, &info, &len) == 0 &&
	    len >= offsetof(struct tcp_info, tcpi_snd_max) +
	    sizeof(info.tcpi_snd_max))
		fprintf(stderr, " unacked_bytes=%u retransmits=%u rto_us=%u",
		    info.tcpi_snd_max - info.tcpi_snd_una,
		    info.tcpi_snd_rexmitpack, info.tcpi_rto);
#endif
	fputc('\n', stderr);
	errno = saved;
}

static void
message(int fd, uint32_t words[3], bool transmit, const struct request_info *req)
{
	char *p = (char *)words;
	size_t left = 3 * sizeof(*words);
	ssize_t n;

	while (left != 0) {
		n = transmit ? write(fd, p, left) : read(fd, p, left);
		if (n < 0 && errno == EINTR)
			continue;
		if (n <= 0 && req != NULL)
			report_failure(fd, req, transmit ? "write" : "read", left);
		if (n < 0)
			err(1, "TCP %s", transmit ? "write" : "read");
		if (n == 0)
			errx(1, "connection closed before acknowledgement");
		p += n;
		left -= n;
	}
}

static void
record(uint32_t *data, uint64_t id, unsigned seq)
{
	for (unsigned i = 0; i < BLOCK / sizeof(*data); i += 4) {
		data[i] = htonl(id >> 32);
		data[i + 1] = htonl((uint32_t)id);
		data[i + 2] = htonl(seq);
		data[i + 3] = htonl(i);
	}
}

static void
verify(int fd, uint64_t id, unsigned count)
{
	_Alignas(BLOCK) uint32_t actual[BLOCK / sizeof(uint32_t)];
	uint32_t expected[BLOCK / sizeof(uint32_t)];

	for (unsigned i = 1; i <= count; i++) {
		record(expected, id, i);
		if (pread(fd, actual, BLOCK, (i - 1) * BLOCK) != BLOCK)
			errx(1, "cannot read record %u", i);
		if (memcmp(actual, expected, BLOCK) != 0)
			errx(1, "record %u differs", i);
	}
}

#ifdef __linux__
static void
guest(void)
{
	_Alignas(BLOCK) uint32_t data[BLOCK / sizeof(uint32_t)];
	cpu_set_t cpuset;
	uint32_t msg[3];
	uint64_t size, run, id = 0;
	unsigned seq, count = 0;
	int disk, fd;
	long cpus;

	cpus = sysconf(_SC_NPROCESSORS_ONLN);
	if (cpus != 1 && cpus != 2)
		errx(1, "expected one or two lab CPUs");
	disk = open("/dev/vdb", O_RDWR | O_EXCL | O_DIRECT | O_NOFOLLOW);
	if (disk < 0 || ioctl(disk, BLKGETSIZE64, &size) < 0 ||
	    size != BLOCK * RECORDS)
		errx(1, "requires a dedicated 4 MiB /dev/vdb");
	fd = connection(false);
	for (;;) {
		message(fd, msg, false, NULL);
		run = ((uint64_t)ntohl(msg[0]) << 32) | ntohl(msg[1]);
		seq = ntohl(msg[2]);
		if (run == 0 || (count != 0 && run != id))
			errx(1, "wrong run ID");
		id = run;
		if (seq == 0)
			break;
		if (seq != count + 1 || seq > RECORDS)
			errx(1, "unexpected record %u after %u", seq, count);
		/* Each consecutive pair of replies must run on both vCPUs. */
		if (cpus == 2) {
			CPU_ZERO(&cpuset);
			CPU_SET(count % 2, &cpuset);
			if (sched_setaffinity(0, sizeof(cpuset), &cpuset) != 0 ||
			    sched_getcpu() != (int)(count % 2))
				errx(1, "cannot run record %u on CPU %u", seq,
				    count % 2);
		}
		record(data, id, seq);
		if (pwrite(disk, data, BLOCK, count * BLOCK) != BLOCK ||
		    fsync(disk) != 0)
			err(1, "sync record %u", seq);
		count++;
		message(fd, msg, true, NULL);
	}
	if (count < READY + AFTER)
		errx(1, "premature readback");
	verify(disk, id, count);
	if (close(disk) != 0)
		err(1, "close /dev/vdb");
	if (cpus == 2)
		fprintf(stderr, "BHYVE_MIGRATION_SMP count=%u run=%016" PRIx64
		    "\n", count, id);
	message(fd, msg, true, NULL);
	close(fd);
	for (;;)
		pause();
}
#endif

static bool
exists(const char *path)
{
	struct stat st;

	if (lstat(path, &st) == 0) {
		if (!S_ISREG(st.st_mode))
			errx(1, "invalid marker %s", path);
		return (true);
	}
	if (errno != ENOENT)
		err(1, "%s", path);
	return (false);
}

static void
publish(const char *path, const char *text)
{
	char tmp[] = "/tmp/app.XXXXXX";
	int fd;

	fd = mkstemp(tmp);
	if (fd < 0 || dprintf(fd, "%s\n", text) < 0 || close(fd) != 0 ||
	    rename(tmp, path) < 0)
		err(1, "publish %s", path);
}

static void
request(int fd, uint64_t id, unsigned seq)
{
	const struct request_info req = { .start = now(), .seq = seq };
	uint32_t msg[] = { htonl(id >> 32), htonl((uint32_t)id), htonl(seq) };
	uint32_t ack[3];

	message(fd, msg, true, &req);
	message(fd, ack, false, &req);
	if (memcmp(msg, ack, sizeof(msg)) != 0) {
		report_failure(fd, &req, "mismatch", 0);
		errx(1, "incorrect acknowledgement for record %u", seq);
	}
}

static void
observer(void)
{
#ifdef __FreeBSD__
	struct tcp_info info;
	socklen_t len = sizeof(info);
#endif
	char hex[17], number[16];
	uint64_t id, start, ack, prev = 0, gap = 0, last = 0, issued = 0;
	unsigned count = 0, late = 0, restored = 0;
	int fd;

	if (exists("/tmp/app-ready") || exists("/tmp/app-restored") ||
	    exists("/tmp/app-count") || exists("/tmp/app-id"))
		errx(1, "stale application markers");
	if (getentropy(&id, sizeof(id)) != 0 || id == 0)
		errx(1, "could not generate run ID");
	fd = connection(true);
	for (;;) {
		/* Only count requests issued after restore was confirmed. */
		if (restored == 0 && exists("/tmp/app-restored")) {
			if (count < READY)
				errx(1, "premature restore marker");
			restored = count;
		}
		if (count == RECORDS)
			errx(1, "ran out of scratch space before completion");
		start = now();
		request(fd, id, ++count);
		ack = now();
		if (prev != 0 && ack - prev > gap) {
			gap = ack - prev;
			last = prev;
			issued = start;
		}
		if (ack - start > SECOND)
			late++;
		prev = ack;
		if (count == READY)
			publish("/tmp/app-ready", "ready");
		if (restored != 0 && count - restored == AFTER)
			break;
		if (ack - start < SECOND / 10)
			usleep((SECOND / 10 - (ack - start)) / 1000);
	}
#ifdef __FreeBSD__
	/* Sample the observer's TCP stack before the separate readback. */
	if (getsockopt(fd, IPPROTO_TCP, TCP_INFO, &info, &len) == 0 &&
	    len >= offsetof(struct tcp_info, tcpi_snd_rexmitpack) +
	    sizeof(info.tcpi_snd_rexmitpack))
		printf("APP TCP retransmits=%u\n", info.tcpi_snd_rexmitpack);
#endif
	request(fd, id, 0);
	close(fd);
	snprintf(hex, sizeof(hex), "%016" PRIx64, id);
	snprintf(number, sizeof(number), "%u", count);
	publish("/tmp/app-id", hex);
	publish("/tmp/app-count", number);
	printf("APP GAP %" PRIu64 " %" PRIu64 " %" PRIu64 "\n",
	    last, issued, last + gap);
	printf("APP PASS count=%u max_gap_ms=%.3f late=%u post_restore=%u "
	    "run=%s\n", count, gap / 1000000.0, late, count - restored, hex);
}

int
main(int argc, char **argv)
{
	struct stat st;
	uint64_t count, id;
	int fd;

	signal(SIGPIPE, SIG_IGN);
	if (argc == 2 && strcmp(argv[1], "clock") == 0) {
		printf("%" PRIu64 "\n", now());
		return (0);
	}
#ifdef __linux__
	if (argc == 2 && strcmp(argv[1], "guest") == 0)
		guest();
#endif
	if (argc == 2 && strcmp(argv[1], "observer") == 0) {
		observer();
		return (0);
	}
	if (argc != 5 || strcmp(argv[1], "verify") != 0)
		errx(1, "usage: migration guest | observer | clock | verify raw count run_id");
	if (strspn(argv[3], "0123456789") != strlen(argv[3]) ||
	    strlen(argv[4]) != 16 || strspn(argv[4], "0123456789abcdef") != 16)
		errx(1, "invalid record count or run ID");
	count = strtoull(argv[3], NULL, 10);
	id = strtoull(argv[4], NULL, 16);
	if (count < READY + AFTER || count > RECORDS || id == 0)
		errx(1, "invalid record count or run ID");
	fd = open(argv[2], O_RDONLY | O_NOFOLLOW);
	if (fd < 0 || fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) ||
	    st.st_size != BLOCK * RECORDS)
		errx(1, "requires a 4 MiB scratch image");
	verify(fd, id, count);
	close(fd);
	printf("APP VERIFY count=%s run=%s\n", argv[3], argv[4]);
	return (0);
}
