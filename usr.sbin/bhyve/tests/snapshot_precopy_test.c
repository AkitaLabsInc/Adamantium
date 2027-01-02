/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/stat.h>

#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "../snapshot_precopy.h"

#define	PAGE	4096
#define	LOW	(512 * PAGE)
#define	HIGH	(2 * PAGE + 17)
#define	BATCH	(4096 * PAGE)
#define	LOWLEN	(BATCH + 3 * PAGE)
#define	HIGHLEN	(9 * PAGE)
#define	HIGHBASE	(UINT64_C(1) << 32)

struct restore {
	unsigned char *dst;
	uint64_t base;
	size_t calls;
	struct {
		size_t offset, len;
		bool partial;
	} runs[3];
};

static bool
reclaim_run(void *arg, uint64_t gpa, size_t len)
{
	struct restore *r = arg;
	size_t i, off;

	i = r->calls++;
	assert(i < 3);
	off = r->runs[i].offset;
	assert(gpa == r->base + off && len == r->runs[i].len);
	assert(gpa % PAGE == 0 && len % PAGE == 0 && len >= 4 * PAGE);
	/* A busy page can leave part of the old mapping intact. */
	assert(r->dst[off] == 0xa5 && r->dst[off + len - 1] == 0xa5);
	if (r->runs[i].partial) {
		memset(r->dst + off, 0, len - PAGE);
		return (false);
	}
	/* Model an absent page with a marker to detect a redundant write. */
	memset(r->dst + off, 0, len);
	r->dst[off] = 0xcc;
	return (true);
}

static void
test_restore(void)
{
	const size_t size = 1024 * PAGE;
	unsigned char *src, *dst;
	struct restore r;
	size_t len;

	src = calloc(1, size);
	dst = malloc(size + 1);
	assert(src != NULL && dst != NULL);
	memset(dst, 0xa5, size + 1);
	r = (struct restore){ .dst = dst, .runs = { { 0, size, false } } };
	snapshot_restore_chunk(dst, src, size, 0, reclaim_run, NULL, &r);
	assert(r.calls == 1 && dst[0] == 0xcc);
	dst[0] = 0;
	assert(memcmp(dst, src, size) == 0 && dst[size] == 0xa5);

	/* Only whole pages count. Never reclaim a partial trailing page. */
	len = 4 * PAGE - 1;
	memset(dst, 0xa5, len + 1);
	snapshot_restore_chunk(dst, src, len, 0, reclaim_run, NULL, &r);
	assert(r.calls == 1 && memcmp(dst, src, len) == 0 && dst[len] == 0xa5);

	/* A lone byte anywhere in a page must keep it out of a zero run. */
	len = 19 * PAGE + 17;
	src[4 * PAGE] = 1;
	src[9 * PAGE - 1] = 2;
	src[14 * PAGE + 37] = 3;
	src[len - 1] = 4;
	r = (struct restore){
		.dst = dst, .base = HIGHBASE + 23 * PAGE,
		.runs = {
			{ 0, 4 * PAGE, false },
			{ 9 * PAGE, 5 * PAGE, true },
			{ 15 * PAGE, 4 * PAGE, false },
		},
	};
	memset(dst, 0xa5, len + 1);
	snapshot_restore_chunk(dst, src, len, r.base, reclaim_run, NULL, &r);
	assert(r.calls == 3 && dst[0] == 0xcc && dst[15 * PAGE] == 0xcc);
	dst[0] = dst[15 * PAGE] = 0;
	assert(memcmp(dst, src, len) == 0 && dst[len] == 0xa5);

	/* Unsupported reclaim and unaligned GPAs both require a full copy. */
	memset(dst, 0xa5, len + 1);
	snapshot_restore_chunk(dst, src, len, r.base, NULL, NULL, NULL);
	assert(memcmp(dst, src, len) == 0 && dst[len] == 0xa5);
	memset(dst, 0xa5, len + 1);
	snapshot_restore_chunk(dst, src, len, r.base + 1, reclaim_run, NULL, &r);
	assert(r.calls == 3 && memcmp(dst, src, len) == 0 && dst[len] == 0xa5);
	memset(dst, 0xa5, len + 1);
	snapshot_restore_chunk(dst, src, len, UINT64_MAX - PAGE + 1,
	    reclaim_run, NULL, &r);
	assert(r.calls == 3 && memcmp(dst, src, len) == 0 && dst[len] == 0xa5);

	memset(src, 0x55, size);
	memset(dst, 0xa5, size + 1);
	snapshot_restore_chunk(dst, src, size, r.base, reclaim_run, NULL, &r);
	assert(r.calls == 3 && memcmp(dst, src, size) == 0 && dst[size] == 0xa5);
	free(dst);
	free(src);
}

struct hints {
	int calls;
	int fail;
	bool empty;
};

static int
query_hints(void *arg, uint64_t gpa, size_t len, uint8_t *bits)
{
	struct hints *hints = arg;
	size_t i;

	for (i = 0; i < (len / PAGE + 7) / 8; i++)
		assert(bits[i] == 0);
	hints->calls++;
	if (hints->fail == hints->calls)
		return (EAGAIN);
	if (hints->empty)
		return (0);
	if (gpa == 0 && len == 3 * PAGE) {
		bits[0] = 7;
		return (0);
	}
	switch (hints->calls) {
	case 1:
		assert(gpa == 0 && len == BATCH);
		bits[0] = 0x85;		/* Pages 0, 2 and 7. */
		bits[1] = 1;
		bits[31] = 0x80;	/* Either side of 1 MiB. */
		bits[32] = 1;
		bits[511] = 0x80;
		break;
	case 2:
		assert(gpa == BATCH && len == LOWLEN - BATCH);
		bits[0] = 5;
		break;
	case 3:
		assert(gpa == HIGHBASE && len == HIGHLEN);
		bits[0] = bits[1] = 1;
		break;
	default:
		assert(0);
	}
	return (0);
}

static void
test_refresh(int fd)
{
	const size_t size = LOWLEN + HIGHLEN;
	struct hints hints = { 0 };
	unsigned char *low, *high, *data;
	size_t n, candidates;

	low = calloc(1, size);
	data = malloc(size);
	assert(low != NULL && data != NULL);
	high = low + LOWLEN;
	assert(snapshot_precopy_refresh(fd, low, LOWLEN, high, HIGHLEN,
	    HIGHBASE, query_hints, &hints, &candidates, &n) == EINVAL);
	low[0] = 1;
	assert(snapshot_precopy(fd, low, LOWLEN, high, HIGHLEN, false,
	    &n) == 0);
	assert(n == PAGE);
	assert(snapshot_precopy_refresh(fd, low, LOWLEN - 1, high, HIGHLEN + 1,
	    HIGHBASE, query_hints, &hints, &candidates, &n) == EINVAL);
	assert(snapshot_precopy_refresh(fd, low, LOWLEN, high, HIGHLEN,
	    HIGHBASE + 1, query_hints, &hints, &candidates, &n) == EINVAL);
	assert(snapshot_precopy_refresh(fd, low, LOWLEN, high, HIGHLEN,
	    LOWLEN - PAGE, query_hints, &hints, &candidates, &n) == EINVAL);
	assert(snapshot_precopy_refresh(fd, low, LOWLEN, high, HIGHLEN,
	    UINT64_MAX - PAGE + 1, query_hints, &hints, &candidates, &n) ==
	    EINVAL);
	assert(snapshot_precopy_refresh(fd, low, LOWLEN, high, HIGHLEN,
	    HIGHBASE, NULL, NULL, &candidates, &n) == EINVAL);
	assert(fchmod(fd, 0644) == 0);
	assert(snapshot_precopy_refresh(fd, low, LOWLEN, high, HIGHLEN,
	    HIGHBASE, query_hints, &hints, &candidates, &n) == EINVAL);
	assert(fchmod(fd, 0600) == 0);
	assert(hints.calls == 0 && candidates == 0 && n == 0);

	/* The seed page becomes zero. Some hints overstate the changes. */
	low[0] = 0;
	low[2 * PAGE] = low[8 * PAGE] = 1;
	low[256 * PAGE - 1] = low[256 * PAGE] = 2;
	low[BATCH - 1] = low[BATCH] = 3;
	high[0] = high[HIGHLEN - 1] = 4;
	/* Missing DMA hints inside a read span, outside it and above 4 GiB. */
	low[PAGE] = low[BATCH / 2] = high[PAGE] = 5;
	hints.fail = 2;
	assert(snapshot_precopy_refresh(fd, low, LOWLEN, high, HIGHLEN,
	    HIGHBASE, query_hints, &hints, &candidates, &n) == EAGAIN);
	assert(hints.calls == 2 && candidates == 7 * PAGE && n == 6 * PAGE);

	/* Retrying compares all eleven candidates but changes only three. */
	hints = (struct hints){ 0 };
	assert(snapshot_precopy_refresh(fd, low, LOWLEN, high, HIGHLEN,
	    HIGHBASE, query_hints, &hints, &candidates, &n) == 0);
	assert(hints.calls == 3 && candidates == 11 * PAGE && n == 3 * PAGE);
	assert(pread(fd, data, size, 0) == (ssize_t)size);
	assert(data[PAGE] == 0 && data[BATCH / 2] == 0 &&
	    data[LOWLEN + PAGE] == 0);
	data[PAGE] = data[BATCH / 2] = data[LOWLEN + PAGE] = 5;
	assert(memcmp(data, low, size) == 0);

	/* Even an empty final hint set cannot suppress the paused pass. */
	hints = (struct hints){ .empty = true };
	assert(snapshot_precopy_refresh(fd, low, LOWLEN, high, HIGHLEN,
	    HIGHBASE, query_hints, &hints, &candidates, &n) == 0);
	assert(hints.calls == 3 && candidates == 0 && n == 0);
	assert(snapshot_precopy(fd, low, LOWLEN, high, HIGHLEN, true, &n) == 0);
	assert(n == 3 * PAGE);
	assert(pread(fd, data, size, 0) == (ssize_t)size);
	assert(memcmp(data, low, size) == 0);

	/* A dense low-only hint set still skips the unchanged first page. */
	assert(ftruncate(fd, 3 * PAGE) == 0);
	memset(low, 0, 3 * PAGE);
	hints = (struct hints){ 0 };
	assert(snapshot_precopy_refresh(fd, low, 3 * PAGE, NULL, 0, 0,
	    query_hints, &hints, &candidates, &n) == 0);
	assert(hints.calls == 1 && candidates == 3 * PAGE && n == 2 * PAGE);
	assert(pread(fd, data, 3 * PAGE, 0) == 3 * PAGE);
	assert(memcmp(data, low, 3 * PAGE) == 0);
	assert(ftruncate(fd, 0) == 0);
	free(data);
	free(low);
}

static void
test_sparse(int fd)
{
	unsigned char low[12 * PAGE + 11] = { 0 }, high[5 * PAGE + 17] = { 0 };
	unsigned char data[sizeof(low) + sizeof(high)];
	struct stat st;
	size_t n;

	/* All holes, including the low tail and the entire high region. */
	assert(snapshot_precopy(fd, low, sizeof(low), high, sizeof(high),
	    false, &n) == 0 && n == 0);
	assert(fstat(fd, &st) == 0 && st.st_size == sizeof(data));
	assert(pread(fd, data, sizeof(data), 0) == sizeof(data));
	assert(memcmp(data, low, sizeof(low)) == 0);
	assert(memcmp(data + sizeof(low), high, sizeof(high)) == 0);
	assert(snapshot_precopy(fd, low, sizeof(low), high, sizeof(high),
	    true, &n) == 0 && n == 0);

	/* Merge an isolated zero page but skip the long interior gap. */
	assert(ftruncate(fd, 0) == 0);
	low[PAGE] = low[3 * PAGE] = 1;
	low[sizeof(low) - 1] = high[sizeof(high) - 1] = 2;
	assert(snapshot_precopy(fd, low, sizeof(low), high, sizeof(high),
	    false, &n) == 0 && n == 3 * PAGE + 11 + 17);
	assert(pread(fd, data, sizeof(data), 0) == sizeof(data));
	assert(memcmp(data, low, sizeof(low)) == 0);
	assert(memcmp(data + sizeof(low), high, sizeof(high)) == 0);

	/* Clear both tails and separated pages. Dirty a high-memory hole. */
	memset(low, 0, sizeof(low));
	memset(high, 0, sizeof(high));
	high[1] = 3;
	assert(snapshot_precopy(fd, low, sizeof(low), high, sizeof(high),
	    true, &n) == 0 && n == 3 * PAGE + 11 + 17);
	assert(pread(fd, data, sizeof(data), 0) == sizeof(data));
	assert(memcmp(data, low, sizeof(low)) == 0);
	assert(memcmp(data + sizeof(low), high, sizeof(high)) == 0);
	assert(snapshot_precopy(fd, low, sizeof(low), high, sizeof(high),
	    true, &n) == 0 && n == 0);
	assert(ftruncate(fd, 0) == 0);
}

int
main(void)
{
	char path[] = "precopy.XXXXXX";
	unsigned char *low, *high, *data;
	size_t n, seed;
	int fd, ro, wo;

	test_restore();
	low = malloc(LOW);
	high = calloc(1, HIGH);
	data = malloc(LOW + HIGH);
	assert(low != NULL && high != NULL && data != NULL);
	memset(low, 0xa5, LOW);
	fd = mkstemp(path);
	assert(fd >= 0);
	test_sparse(fd);
	test_refresh(fd);
	assert(snapshot_precopy(fd, low, LOW, high, HIGH, true, &n) == EINVAL);
	/* Even an all-zero seed must be able to extend the file. */
	ro = open(path, O_RDONLY);
	assert(ro >= 0);
	assert(snapshot_precopy(ro, high, HIGH, NULL, 0, false, &n) != 0);
	assert(n == 0);
	assert(close(ro) == 0);

	/* bhyve opens the initial seed write-only. */
	wo = open(path, O_WRONLY);
	assert(wo >= 0);
	assert(snapshot_precopy(wo, low, LOW, high, HIGH, false, &seed) == 0);
	assert(seed == LOW);
	assert(close(wo) == 0);
	assert(snapshot_precopy(fd, low, LOW, high, HIGH, false, &n) == EINVAL);
	assert(snapshot_precopy(fd, low, LOW, high, HIGH, true, &n) == 0);
	assert(n == 0);

	/* Zero, adjacent changes straddling a chunk, last page, high tail. */
	memset(low, 0, PAGE);
	low[256 * PAGE - 1]++;
	low[256 * PAGE]++;
	low[LOW - 1]++;
	high[0]++;
	high[HIGH - 1]++;
	assert(snapshot_precopy(fd, low, LOW, high, HIGH, true, &n) == 0);
	assert(n == 5 * PAGE + 17);
	printf("seed=%zu delta=%zu\n", seed, n);
	assert(pread(fd, data, LOW + HIGH, 0) == LOW + HIGH);
	assert(memcmp(data, low, LOW) == 0);
	assert(memcmp(data + LOW, high, HIGH) == 0);

	assert(fchmod(fd, 0644) == 0);
	assert(snapshot_precopy(fd, low, LOW, high, HIGH, true, &n) == EINVAL);
	assert(fchmod(fd, 0600) == 0);
	assert(ftruncate(fd, LOW) == 0);
	assert(snapshot_precopy(fd, low, LOW, high, HIGH, true, &n) == EINVAL);
	assert(snapshot_precopy(fd, low, LOW, NULL, 0, true, &n) == 0);
	assert(n == 0);
	ro = open(path, O_RDONLY);
	assert(ro >= 0);
	memset(low, 0x55, LOW);
	assert(snapshot_precopy(ro, low, LOW, NULL, 0, true, &n) == EBADF);
	assert(close(ro) == 0);
	assert(snapshot_precopy(fd, low, LOW, NULL, 0, true, &n) == 0);
	assert(n == LOW);
	assert(pread(fd, data, LOW, 0) == LOW);
	assert(memcmp(data, low, LOW) == 0);
	assert(close(fd) == 0);
	assert(unlink(path) == 0);
	free(data);
	free(high);
	free(low);
	return (0);
}
