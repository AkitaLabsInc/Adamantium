/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Measure exact page reuse between two immutable, packed bhyve RAM files.
 * This offline diagnostic never writes the images or emits page contents.
 */
#define	_POSIX_C_SOURCE	200809L
#define	_FILE_OFFSET_BITS	64
#include <sys/stat.h>

#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define	PAGE_BYTES	4096
#define	CHUNK		(64 * PAGE_BYTES)
#define	BUCKETS		65536
#define	WAYS		4

/* The end offset is positive for every occupied slot, including page 0. */
static struct entry {
	uint64_t tag;
	off_t end;
} table[BUCKETS][WAYS];
static unsigned char base[CHUNK], final[CHUNK], candidate[PAGE_BYTES];
static const unsigned char zero[PAGE_BYTES];
static uint64_t indexed, evicted, checks, collisions;

static uint64_t
now(clockid_t clock)
{
	struct timespec ts;

	if (clock_gettime(clock, &ts) != 0)
		err(1, "clock_gettime");
	return ((uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec);
}

static int
open_image(const char *path, struct stat *st)
{
	int fd;

	fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
	if (fd < 0 || fstat(fd, st) != 0)
		err(1, "%s", path);
	if (!S_ISREG(st->st_mode) || st->st_size <= 0 ||
	    st->st_size % PAGE_BYTES != 0)
		errx(1, "%s must be a nonempty regular file of whole pages", path);
	return (fd);
}

static void
finish(int fd, const struct stat *before)
{
	struct stat st;

	if (fstat(fd, &st) != 0 || close(fd) != 0)
		err(1, "finish image");
	if (st.st_size != before->st_size ||
	    st.st_mtim.tv_sec != before->st_mtim.tv_sec ||
	    st.st_mtim.tv_nsec != before->st_mtim.tv_nsec ||
	    st.st_ctim.tv_sec != before->st_ctim.tv_sec ||
	    st.st_ctim.tv_nsec != before->st_ctim.tv_nsec)
		errx(1, "image changed during scan");
}

static void
read_at(int fd, unsigned char *dst, size_t len, off_t off)
{
	ssize_t n;

	while (len != 0) {
		n = pread(fd, dst, len, off);
		if (n < 0 && errno == EINTR)
			continue;
		if (n < 0)
			err(1, "pread");
		if (n == 0)
			errx(1, "unexpected end of image");
		off += n;
		dst += n;
		len -= n;
	}
}

/* FNV-1a selects candidates. Only a full comparison establishes a match. */
static uint64_t
tag_page(const unsigned char *page)
{
#ifdef REUSE_TEST_COLLISION
	(void)page;
	return (0);
#else
	uint64_t tag = UINT64_C(14695981039346656037);

	for (size_t i = 0; i < PAGE_BYTES; i++)
		tag = (tag ^ page[i]) * UINT64_C(1099511628211);
	return (tag);
#endif
}

static struct entry *
bucket(uint64_t tag)
{
	return (table[(tag ^ (tag >> 32)) % BUCKETS]);
}

static void
remember(const unsigned char *page, off_t off)
{
	struct entry *row;
	uint64_t tag;

	if (memcmp(page, zero, PAGE_BYTES) == 0)
		return;
	tag = tag_page(page);
	row = bucket(tag);
	if (row[WAYS - 1].end != 0)
		evicted++;
	memmove(row + 1, row, (WAYS - 1) * sizeof(*row));
	row[0] = (struct entry){ tag, off + PAGE_BYTES };
	indexed++;
}

static bool
matches(int fd, const unsigned char *page, off_t off)
{
	const struct entry *row;
	uint64_t tag;

	tag = tag_page(page);
	row = bucket(tag);
	for (int i = 0; i < WAYS && row[i].end != 0; i++) {
		if (row[i].tag != tag || row[i].end == off + PAGE_BYTES)
			continue;
		read_at(fd, candidate, PAGE_BYTES, row[i].end - PAGE_BYTES);
		checks++;
		if (memcmp(candidate, page, PAGE_BYTES) == 0)
			return (true);
		collisions++;
	}
	return (false);
}

int
main(int argc, char **argv)
{
	struct stat a, b;
	uint64_t cpu, elapsed, pages, changed = 0, zeros = 0, matched = 0;
	off_t off;
	size_t len;
	int src, dst;

	if (argc != 3)
		errx(1, "usage: reuse base-file final-file");
	src = open_image(argv[1], &a);
	dst = open_image(argv[2], &b);
	if (a.st_size != b.st_size)
		errx(1, "images must have equal length");
	pages = a.st_size / PAGE_BYTES;
	elapsed = now(CLOCK_MONOTONIC);
	cpu = now(CLOCK_PROCESS_CPUTIME_ID);
	/* Index the entire base first so references can go either way. */
	for (off = 0; off < a.st_size; off += len) {
		len = a.st_size - off < CHUNK ? a.st_size - off : CHUNK;
		read_at(src, base, len, off);
		for (size_t i = 0; i < len; i += PAGE_BYTES)
			remember(base + i, off + i);
	}
	for (off = 0; off < a.st_size; off += len) {
		len = a.st_size - off < CHUNK ? a.st_size - off : CHUNK;
		read_at(src, base, len, off);
		read_at(dst, final, len, off);
		for (size_t i = 0; i < len; i += PAGE_BYTES) {
			if (memcmp(base + i, final + i, PAGE_BYTES) == 0)
				continue;
			changed++;
			if (memcmp(final + i, zero, PAGE_BYTES) == 0)
				zeros++;
			else if (matches(src, final + i, off + i))
				matched++;
		}
	}
	cpu = now(CLOCK_PROCESS_CPUTIME_ID) - cpu;
	elapsed = now(CLOCK_MONOTONIC) - elapsed;
	finish(src, &a);
	finish(dst, &b);
	printf("REUSE v=1 pages=%" PRIu64 " unchanged=%" PRIu64
	    " changed=%" PRIu64 " zero=%" PRIu64 " matched=%" PRIu64
	    " unmatched=%" PRIu64 " matched_bytes=%" PRIu64
	    " indexed=%" PRIu64 " evicted=%" PRIu64 " checks=%" PRIu64
	    " collisions=%" PRIu64 " index_bytes=%zu buffer_bytes=%zu"
	    " cpu_ns=%" PRIu64 " elapsed_ns=%" PRIu64 "\n",
	    pages, pages - changed, changed, zeros, matched,
	    changed - zeros - matched, matched * PAGE_BYTES, indexed, evicted,
	    checks, collisions, sizeof(table),
	    sizeof(base) + sizeof(final) + sizeof(candidate) + sizeof(zero),
	    cpu, elapsed);
	return (0);
}
