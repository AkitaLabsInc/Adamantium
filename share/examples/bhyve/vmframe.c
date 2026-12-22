/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#define _POSIX_C_SOURCE 200809L
#include <sys/mman.h>
#include <sys/stat.h>

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "vmframe.h"

#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error "vmframe requires a little-endian host"
#endif
_Static_assert(__atomic_always_lock_free(8, 0), "64-bit atomic loads required");

#define FRAME_MAGIC	UINT64_C(0x314d5246564d5342)
#define PROBE_MAGIC	UINT64_C(0x31425250564d5342)
#define VERSION		1
#define HEADER_SIZE	4096
#define SLOT_HEADER	64
#define NS_PER_SECOND	UINT64_C(1000000000)

struct frame_header {
	uint64_t magic;
	uint64_t epoch;
	uint64_t published;
	uint64_t region_size;
	uint32_t version;
	uint32_t reserved;
};

struct frame_slot {
	uint64_t stamp;
	uint64_t capture_ns;
	uint32_t width;
	uint32_t height;
};

struct frame_probe {
	uint64_t magic;
	uint64_t epoch;
	uint64_t request;
	uint8_t pad[40];
	uint64_t ready;
	uint64_t response;
};

_Static_assert(sizeof(struct frame_header) <= HEADER_SIZE, "region header");
_Static_assert(sizeof(struct frame_slot) <= SLOT_HEADER, "slot header");
_Static_assert(offsetof(struct frame_probe, ready) == 64, "probe cache line");

struct vmframe_reader {
	const struct frame_header *header;
	char *path;
	struct stat identity;
	size_t size;
	uint64_t epoch;
	uint64_t sequence;
};

#define LOAD(p)		__atomic_load_n((p), __ATOMIC_ACQUIRE)
#define STORE(p, v)	__atomic_store_n((p), (v), __ATOMIC_RELEASE)

/*
 * In addition to CPU/compiler ordering, fence writes to a guest BAR
 * mapped write-combining. No read-modify-write operations are performed
 * on PCI memory. Each field has exactly one writer.
 */
static void
barrier(void)
{
#if defined(__x86_64__) || defined(__i386__)
	__asm__ volatile("mfence" ::: "memory");
#else
	__atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
}

static int
valid_size(size_t size)
{
	return (size >= VMFRAME_MIN_SIZE && size <= VMFRAME_MAX_SIZE &&
	    (size & (size - 1)) == 0);
}

static size_t
slot_span(size_t size)
{
	return (((size - HEADER_SIZE) / 2) & ~(size_t)63);
}

size_t
vmframe_capacity(size_t size, uint32_t width, uint32_t height)
{
	size_t bytes;

	if (!valid_size(size) || width == 0 || width > VMFRAME_MAX_WIDTH ||
	    height == 0 || height > VMFRAME_MAX_HEIGHT)
		return (0);
	bytes = (size_t)width * height * 4;
	return (bytes <= slot_span(size) - SLOT_HEADER ? bytes : 0);
}

int
vmframe_writer_init(struct vmframe_writer *writer, void *mapping, size_t size,
    uint64_t epoch)
{
	struct frame_header *header = mapping;
	struct frame_slot *slot;
	int i;

	if (mapping == NULL || mapping == MAP_FAILED ||
	    ((uintptr_t)mapping & 7) != 0 || !valid_size(size) || epoch == 0) {
		errno = EINVAL;
		return (-1);
	}
	writer->mapping = mapping;
	writer->size = size;
	writer->sequence = 0;
	STORE(&header->magic, 0);
	barrier();
	STORE(&header->epoch, epoch);
	STORE(&header->published, 0);
	STORE(&header->region_size, size);
	STORE(&header->version, VERSION);
	for (i = 0; i < 2; i++) {
		slot = (void *)((uint8_t *)header + HEADER_SIZE + i * slot_span(size));
		STORE(&slot->stamp, 0);
	}
	barrier();
	STORE(&header->magic, FRAME_MAGIC);
	barrier();
	return (0);
}

/* The caller fills the packed BGRA buffer before committing this slot. */
void *
vmframe_writer_begin(struct vmframe_writer *writer, uint32_t width,
    uint32_t height, uint64_t capture_ns)
{
	struct frame_slot *slot;
	uint64_t sequence;

	if (writer->sequence >= UINT64_MAX / 2 ||
	    vmframe_capacity(writer->size, width, height) == 0)
		return (NULL);
	sequence = ++writer->sequence;
	slot = (void *)((uint8_t *)writer->mapping + HEADER_SIZE +
	    (sequence & 1) * slot_span(writer->size));
	STORE(&slot->stamp, sequence * 2 + 1);
	barrier();
	STORE(&slot->width, width);
	STORE(&slot->height, height);
	STORE(&slot->capture_ns, capture_ns);
	return ((uint8_t *)slot + SLOT_HEADER);
}

void
vmframe_writer_end(struct vmframe_writer *writer)
{
	struct frame_header *header = writer->mapping;
	struct frame_slot *slot;
	uint64_t sequence = writer->sequence;

	slot = (void *)((uint8_t *)header + HEADER_SIZE +
	    (sequence & 1) * slot_span(writer->size));
	barrier();
	STORE(&slot->stamp, sequence * 2);
	barrier();
	STORE(&header->published, sequence);
	barrier();
}

/* Invalidate both slots while keeping the next publication sequence unique. */
void
vmframe_writer_clear(struct vmframe_writer *writer)
{
	struct frame_header *header = writer->mapping;
	struct frame_slot *slot;
	unsigned int i;

	STORE(&header->published, 0);
	barrier();
	for (i = 0; i < 2; i++) {
		slot = (void *)((uint8_t *)header + HEADER_SIZE + i * slot_span(writer->size));
		STORE(&slot->stamp, 0);
	}
	barrier();
}

static void *
map_region(const char *path, size_t size, int writable, struct stat *identity)
{
	struct stat st;
	void *mapping;
	int fd, saved;

	if (!valid_size(size)) {
		errno = EINVAL;
		return (MAP_FAILED);
	}
	fd = open(path, (writable ? O_RDWR : O_RDONLY) | O_CLOEXEC | O_NOFOLLOW);
	if (fd == -1)
		return (MAP_FAILED);
	if (fstat(fd, &st) == -1) {
		saved = errno;
		close(fd);
		errno = saved;
		return (MAP_FAILED);
	}
	/* Linux exposes the PCI BAR as a sized sysfs file. */
	if ((!S_ISREG(st.st_mode) && !S_ISCHR(st.st_mode)) ||
	    (S_ISREG(st.st_mode) && (uint64_t)st.st_size != size)) {
		close(fd);
		errno = EINVAL;
		return (MAP_FAILED);
	}
	mapping = mmap(NULL, size, PROT_READ | (writable ? PROT_WRITE : 0),
	    MAP_SHARED, fd, 0);
	saved = errno;
	close(fd);
	if (identity != NULL)
		*identity = st;
	errno = saved;
	return (mapping);
}

struct vmframe_reader *
vmframe_open(const char *path, size_t size)
{
	struct vmframe_reader *reader;

	reader = calloc(1, sizeof(*reader));
	if (reader == NULL)
		return (NULL);
	reader->size = size;
	reader->path = strdup(path);
	if (reader->path == NULL) {
		free(reader);
		return (NULL);
	}
	reader->header = map_region(path, size, 0, &reader->identity);
	if (reader->header == MAP_FAILED) {
		free(reader->path);
		free(reader);
		return (NULL);
	}
	return (reader);
}

void
vmframe_close(struct vmframe_reader *reader)
{
	munmap((void *)(uintptr_t)reader->header, reader->size);
	free(reader->path);
	free(reader);
}

int
vmframe_alive(struct vmframe_reader *reader)
{
	struct stat st;

	return (lstat(reader->path, &st) == 0 &&
	    st.st_dev == reader->identity.st_dev &&
	    st.st_ino == reader->identity.st_ino &&
	    st.st_rdev == reader->identity.st_rdev &&
	    (!S_ISREG(st.st_mode) || st.st_size == reader->identity.st_size));
}

static int
vmframe_unavailable(struct vmframe_reader *reader)
{
	if (reader->sequence == 0)
		return (0);
	reader->sequence = reader->epoch = 0;
	return (3);
}

int
vmframe_read(struct vmframe_reader *reader, struct vmframe_info *info,
    void *pixels, size_t capacity)
{
	const struct frame_header *header = reader->header;
	const struct frame_slot *slot;
	struct vmframe_info current;
	uint64_t magic, stamp;
	size_t bytes;

	magic = LOAD(&header->magic);
	if (magic == 0 || magic == PROBE_MAGIC)
		return (vmframe_unavailable(reader));
	if (magic != FRAME_MAGIC || LOAD(&header->version) != VERSION ||
	    LOAD(&header->region_size) != reader->size) {
		errno = EPROTO;
		return (-1);
	}
	current.epoch = LOAD(&header->epoch);
	current.sequence = LOAD(&header->published);
	if (current.epoch == 0 || current.sequence == 0)
		return (vmframe_unavailable(reader));
	if (current.sequence > UINT64_MAX / 2 ||
	    (current.epoch == reader->epoch &&
	    current.sequence == reader->sequence))
		return (0);
	slot = (const void *)((const uint8_t *)header + HEADER_SIZE +
	    (current.sequence & 1) * slot_span(reader->size));
	stamp = LOAD(&slot->stamp);
	if (stamp != current.sequence * 2)
		return (0);
	current.width = LOAD(&slot->width);
	current.height = LOAD(&slot->height);
	current.capture_ns = LOAD(&slot->capture_ns);
	bytes = vmframe_capacity(reader->size, current.width, current.height);
	if (bytes != 0 && pixels != NULL && capacity >= bytes)
		memcpy(pixels, (const uint8_t *)slot + SLOT_HEADER, bytes);
	/*
	 * The producer may have wrapped to this slot while we copied. Do
	 * not present a partially overwritten frame or one from an old
	 * producer session. The newer completed slot will be read next.
	 */
	barrier();
	if (LOAD(&header->published) == 0)
		return (vmframe_unavailable(reader));
	if (LOAD(&slot->stamp) != stamp || LOAD(&header->epoch) != current.epoch ||
	    LOAD(&header->magic) != FRAME_MAGIC)
		return (0);
	if (bytes == 0) {
		errno = EPROTO;
		return (-1);
	}
	*info = current;
	if (pixels == NULL || capacity < bytes)
		return (2);
	reader->epoch = current.epoch;
	reader->sequence = current.sequence;
	return (1);
}

#ifndef VMFRAME_LIBRARY
static uint64_t
now_ns(void)
{
	struct timespec ts;

	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
		perror("clock_gettime");
		exit(1);
	}
	return ((uint64_t)ts.tv_sec * NS_PER_SECOND + ts.tv_nsec);
}

static uint64_t
new_epoch(void)
{
	uint64_t epoch;
	int fd;
	ssize_t count;

	fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
	if (fd == -1) {
		perror("/dev/urandom");
		exit(1);
	}
	count = read(fd, &epoch, sizeof(epoch));
	close(fd);
	if (count != sizeof(epoch) || epoch == 0) {
		fprintf(stderr, "Could not generate a session identifier\n");
		exit(1);
	}
	return (epoch);
}

static void
pause_ns(uint64_t ns)
{
	struct timespec ts = { .tv_sec = ns / NS_PER_SECOND,
	    .tv_nsec = ns % NS_PER_SECOND };

	(void)nanosleep(&ts, NULL);
}

static int
publish(const char *path, size_t size, uint32_t width, uint32_t height)
{
	struct vmframe_writer writer;
	void *header, *target;
	uint8_t *pixels;
	size_t bytes, count, offset;
	ssize_t n;
	int status = 0;

	bytes = vmframe_capacity(size, width, height);
	if (bytes == 0) {
		fprintf(stderr, "Resolution exceeds shared frame capacity\n");
		return (1);
	}
	header = map_region(path, size, 1, NULL);
	if (header == MAP_FAILED) {
		perror(path);
		return (1);
	}
	pixels = malloc(bytes);
	if (pixels == NULL) {
		perror("malloc");
		munmap(header, size);
		return (1);
	}
	if (vmframe_writer_init(&writer, header, size, new_epoch()) != 0) {
		status = 1;
		goto done;
	}
	for (;;) {
		/* Consume exactly one packed BGRA frame from the capture pipe. */
		for (offset = 0; offset < bytes; offset += count) {
			n = read(STDIN_FILENO, pixels + offset, bytes - offset);
			if (n < 0 && errno == EINTR) {
				count = 0;
				continue;
			}
			if (n <= 0) {
				if (n < 0 || offset != 0) {
					fprintf(stderr, "Incomplete capture frame\n");
					status = 1;
				}
				goto done;
			}
			count = (size_t)n;
		}
		target = vmframe_writer_begin(&writer, width, height, now_ns());
		if (target == NULL) {
			status = 1;
			break;
		}
		memcpy(target, pixels, bytes);
		vmframe_writer_end(&writer);
	}
done:
	/* Leave the final complete frame visible until the next producer. */
	free(pixels);
	munmap(header, size);
	return (status);
}

static int
pong(const char *path, size_t size)
{
	struct frame_probe *probe;
	uint64_t epoch = 0, request, next;

	probe = map_region(path, size, 1, NULL);
	if (probe == MAP_FAILED) {
		perror(path);
		return (1);
	}
	/* The producer and probe use mutually exclusive region protocols. */
	for (;;) {
		if (LOAD(&probe->magic) != PROBE_MAGIC) {
			epoch = 0;
			pause_ns(1000000);
			continue;
		}
		next = LOAD(&probe->epoch);
		if (next != epoch) {
			epoch = next;
			STORE(&probe->response, 0);
			barrier();
			STORE(&probe->ready, epoch);
			barrier();
		}
		request = LOAD(&probe->request);
		if (request != LOAD(&probe->response) &&
		    LOAD(&probe->magic) == PROBE_MAGIC &&
		    LOAD(&probe->epoch) == epoch) {
			STORE(&probe->response, request);
			barrier();
		}
#if defined(__x86_64__) || defined(__i386__)
		__asm__ volatile("pause" ::: "memory");
#endif
	}
}

static int
cmp_ns(const void *a, const void *b)
{
	uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;

	return ((x > y) - (x < y));
}

static double
percentile(const uint64_t *samples, size_t n, unsigned basis_points)
{
	size_t rank;

	if (n == 0)
		return (0);
	rank = ((uint64_t)n * basis_points + 9999) / 10000;
	return (samples[rank - 1] / 1000.0);
}

static void
print_distribution(const char *name, uint64_t *samples, size_t count)
{
	qsort(samples, count, sizeof(*samples), cmp_ns);
	if (count == 0) {
		printf("\"%s\":null", name);
		return;
	}
	printf("\"%s\":{\"p50_us\":%.3f,\"p95_us\":%.3f,"
	    "\"p99_us\":%.3f,\"p999_us\":%.3f,\"p9999_us\":%.3f,"
	    "\"max_us\":%.3f}", name, percentile(samples, count, 5000),
	    percentile(samples, count, 9500), percentile(samples, count, 9900),
	    percentile(samples, count, 9990), percentile(samples, count, 9999),
	    percentile(samples, count, 10000));
}

static int
ping(const char *path, size_t size, unsigned seconds, unsigned rate)
{
	struct frame_probe *probe;
	uint64_t *samples, *roundtrip, epoch, start, due, deadline, now, period, index;
	uint64_t sent;
	size_t total, completed = 0, missed = 0;
	int status = 0;

	total = (size_t)seconds * rate;
	samples = calloc(total * 2, sizeof(*samples));
	if (samples == NULL) {
		perror("calloc");
		return (1);
	}
	roundtrip = samples + total;
	probe = map_region(path, size, 1, NULL);
	if (probe == MAP_FAILED) {
		perror(path);
		free(samples);
		return (1);
	}
	epoch = new_epoch();
	STORE(&probe->magic, 0);
	barrier();
	STORE(&probe->epoch, epoch);
	STORE(&probe->request, 0);
	/* The responder owns ready and response. */
	barrier();
	STORE(&probe->magic, PROBE_MAGIC);
	barrier();
	deadline = now_ns() + 10 * NS_PER_SECOND;
	while (LOAD(&probe->ready) != epoch) {
		if (now_ns() >= deadline) {
			fprintf(stderr, "Probe responder did not become ready\n");
			status = 1;
			goto out;
		}
		pause_ns(1000000);
	}

	period = NS_PER_SECOND / rate;
	start = now_ns() + 1000000;
	for (index = 0; index < total; index++) {
		due = start + index * period;
		deadline = due + period;
		while ((now = now_ns()) < due)
			pause_ns(due - now);
		if (now >= deadline) {
			missed++;
			continue;
		}
		sent = now_ns();
		STORE(&probe->request, index + 1);
		barrier();
		while (LOAD(&probe->response) != index + 1 && now_ns() < deadline) {
#if defined(__x86_64__) || defined(__i386__)
			__asm__ volatile("pause" ::: "memory");
#endif
		}
		now = now_ns();
		if (now >= deadline || LOAD(&probe->response) != index + 1)
			missed++;
		else {
			/* Include sending-thread scheduling delay. */
			samples[completed] = now - due;
			roundtrip[completed++] = now - sent;
		}
	}
	printf("{\"scheduled\":%zu,\"completed\":%zu,\"missed\":%zu,"
	    "\"rate_hz\":%u,", total, completed, missed, rate);
	print_distribution("scheduled_latency", samples, completed);
	printf(",");
	print_distribution("roundtrip", roundtrip, completed);
	printf("}\n");
out:
	STORE(&probe->magic, 0);
	barrier();
	munmap(probe, size);
	free(samples);
	return (status);
}

static unsigned
number(const char *str, unsigned low, unsigned high)
{
	char *end;
	unsigned long n;

	errno = 0;
	n = strtoul(str, &end, 10);
	if (errno != 0 || *str == '\0' || *end != '\0' || *str == '-' ||
	    n < low || n > high) {
		fprintf(stderr, "Invalid numeric argument: %s\n", str);
		exit(2);
	}
	return ((unsigned)n);
}

int
main(int argc, char **argv)
{
	size_t size;
	unsigned seconds, rate;

	if (argc < 4)
		goto usage;
	size = (size_t)number(argv[3], 1, 512) * 1024 * 1024;
	if (!valid_size(size))
		goto usage;
	if (strcmp(argv[1], "publish") == 0 && argc == 6)
		return (publish(argv[2], size, number(argv[4], 1, VMFRAME_MAX_WIDTH),
		    number(argv[5], 1, VMFRAME_MAX_HEIGHT)));
	if (strcmp(argv[1], "pong") == 0 && argc == 4)
		return (pong(argv[2], size));
	if (strcmp(argv[1], "ping") == 0 && argc == 6) {
		seconds = number(argv[4], 1, 300);
		rate = number(argv[5], 1, 10000);
		if ((uint64_t)seconds * rate > 1000000)
			goto usage;
		return (ping(argv[2], size, seconds, rate));
	}
usage:
	fprintf(stderr, "usage: vmframe publish region MiB width height < BGRA\n"
	    "       vmframe pong region MiB\n"
	    "       vmframe ping region MiB seconds rate_hz\n");
	return (2);
}
#endif
