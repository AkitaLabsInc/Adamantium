/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#define _GNU_SOURCE
#include <sys/mman.h>
#include <sys/param.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <assert.h>
#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sysexits.h>
#include <unistd.h>

#include "snapshot_precopy.h"

struct vmctx {
	uint8_t *dst;
	uint64_t base;
	size_t len;
};

static bool fail_create, fail_reclaim;
static atomic_size_t bytes_read;

static int
test_create(pthread_t *thread, const pthread_attr_t *attr,
    void *(*start)(void *), void *arg)
{
	if (fail_create)
		return (EAGAIN);
	assert(pthread_create(thread, attr, start, arg) == 0);
	return (0);
}

static ssize_t
test_read(int fd, void *buf, size_t len, off_t off)
{
	static _Thread_local unsigned int calls;
	ssize_t n;

	if (++calls % 7 == 0) {
		errno = EINTR;
		return (-1);
	}
	n = pread(fd, buf, len < 60023 ? len : 60023, off);
	if (n > 0)
		atomic_fetch_add(&bytes_read, n);
	return (n);
}

static int
vm_reclaim_memory(struct vmctx *ctx, uint64_t gpa, size_t len,
    size_t *discarded, size_t *resident)
{
	assert(gpa >= ctx->base && gpa + len <= ctx->base + ctx->len);
	assert(resident == NULL);
	if (fail_reclaim)
		return (EBUSY);
	*discarded = len;
	memset(ctx->dst + (gpa - ctx->base), 0, len);
	return (0);
}

#ifdef __linux__
#define	PAGE_SIZE	4096
#endif
static atomic_size_t stored, attempts;
static bool fail_store;

static int
vm_restore_ram(struct vmctx *ctx, uint64_t gpa, const void *src, size_t len)
{
	assert(ctx != NULL && gpa >= ctx->base && len <= 4 * 1024 * 1024);
	assert(gpa - ctx->base <= ctx->len - len && (gpa | len) % PAGE_SIZE == 0);
	atomic_fetch_add(&attempts, 1);
	if (fail_store) {
		/* A failed transfer might have overwritten part of the page. */
		memset(ctx->dst + (gpa - ctx->base), 0xde, len / 2);
		return (-1);
	}
	memcpy(ctx->dst + (gpa - ctx->base), src, len);
	atomic_fetch_add(&stored, len);
	return (0);
}

#define	min(a, b)	((a) < (b) ? (a) : (b))
#define	pthread_create	test_create
#define	pread		test_read
#include "restore.inc"

/* Run the actual admission check against fixed host memory counters. */
#ifdef __linux__
#define	MAP_NOCORE	0
#define	timespeccmp(a, b, op)	((a)->tv_sec != (b)->tv_sec ? \
	(a)->tv_sec op (b)->tv_sec : (a)->tv_nsec op (b)->tv_nsec)
#endif
static struct { size_t size; } guest_domains[1];
static int guest_ndomains;

static uint32_t
host_vm_counter(const char *key)
{
	if (strcmp(key, "vm.stats.vm.v_page_size") == 0)
		return (PAGE_SIZE);
	if (strcmp(key, "vm.stats.vm.v_inactive_count") == 0)
		return (0);
	assert(strcmp(key, "vm.stats.vm.v_page_count") == 0 ||
	    strcmp(key, "vm.stats.vm.v_free_count") == 0);
	return (160 * MB / PAGE_SIZE);
}

#define	host_arc_counter(key)			0
#define	get_config_value(key)			NULL
#define	expand_number(value, reserve)		(-1)
#define	flopen(path, flags, mode)		open("/dev/null", O_RDONLY)
#include "prepare.inc"

int
main(int argc, char **argv)
{
	const size_t len = 7 * SNAPSHOT_CHUNK + 62047;
	const size_t offset = 1111;
	const size_t high = (UINT64_C(1) << 32) + offset;
	struct vmctx ctx = { .base = UINT64_C(1) << 32, .len = len };
	uint8_t *buf, *src, *holes, *scratch;
	FILE *file;
	size_t i, skipped;
	int fd;

	if (argc == 2)
		return (prepare_memory(argv[1]));
	file = tmpfile();
	assert(file != NULL);
	fd = fileno(file);
	src = calloc(1, len);
	buf = malloc(2 * SNAPSHOT_CHUNK);
	ctx.dst = malloc(len + 1);
	assert(src != NULL && buf != NULL && ctx.dst != NULL);
	for (i = 0; i < len; i += 72581)
		src[i] = i % 241 + 1;
	src[len - 1] = 7;
	assert(pwrite(fd, src, len, offset) == (ssize_t)len);
	for (i = 0; i < 2; i++) {
		fail_create = i != 0;
		memset(ctx.dst, 0xa6, len + 1);
		assert(vm_restore_part(&ctx, fd, offset, ctx.base, ctx.dst,
		    len, buf, NULL) == 0);
		assert(memcmp(ctx.dst, src, len) == 0 && ctx.dst[len] == 0xa6);
		assert(lseek(fd, 0, SEEK_CUR) == 0);
	}

	/* A packed file offset is not a guest address. Exercise both workers
	 * and serial fallback with a high GPA and an unaligned file offset. */
	for (i = 0; i < 4; i++) {
		struct restore_bulk bulk = { 0 };

		fail_create = (i & 1) != 0;
		fail_store = (i & 2) != 0;
		atomic_store(&stored, 0);
		atomic_store(&attempts, 0);
		memset(ctx.dst, 0xa6, len + 1);
		assert(vm_restore_part(&ctx, fd, offset, ctx.base, ctx.dst,
		    len, buf, &bulk) == 0);
		assert(memcmp(ctx.dst, src, len) == 0 && ctx.dst[len] == 0xa6);
		assert(bulk.copied == atomic_load(&stored));
		assert(bulk.copied + bulk.fallback < len);
		if (fail_store)
			assert(bulk.copied == 0 && bulk.fallback > 0 &&
			    atomic_load(&attempts) == 2);
		else
			assert(bulk.copied > 0 && bulk.fallback > 0 &&
			    atomic_load(&attempts) > 2);
	}
	fail_store = false;

	/* Holes spanning both workers, a partial tail and a nonzero offset. */
	assert(ftruncate(fd, 0) == 0);
	assert(ftruncate(fd, offset + len) == 0);
	memset(src, 0, len);
	i = 3 * SNAPSHOT_CHUNK + 500;
	src[i] = 19;
	assert(pwrite(fd, src + i, 1, offset + i) == 1);
	holes = snapshot_holes(fd, offset, len, SNAPSHOT_CHUNK);
	skipped = 0;
	if (holes != NULL) {
		assert(holes[3] == 0);
		for (i = 0; i < len / SNAPSHOT_CHUNK; i++)
			skipped += holes[i] * SNAPSHOT_CHUNK;
		free(holes);
	}
	for (i = 0; i < 4; i++) {
		fail_create = (i & 1) != 0;
		fail_reclaim = (i & 2) != 0;
		atomic_store(&bytes_read, 0);
		memset(ctx.dst, 0xa6, len + 1);
		assert(vm_restore_part(&ctx, fd, offset, ctx.base, ctx.dst,
		    len, buf, NULL) == 0);
		assert(memcmp(ctx.dst, src, len) == 0 && ctx.dst[len] == 0xa6);
		assert(atomic_load(&bytes_read) ==
		    (fail_reclaim ? len : len - skipped));
		assert(lseek(fd, 0, SEEK_CUR) == 0);
	}
	fail_reclaim = false;
	/* The rehearsal must produce the complete image even without a VMM. */
	assert(ftruncate(fd, 0) == 0);
	assert(pwrite(fd, src, len, 0) == (ssize_t)len);
	for (i = 0; i < 3; i++) {
		size_t n = i == 0 ? PAGE_SIZE : len;
		fail_create = i == 2;
		scratch = calloc(1, n + 2 * SNAPSHOT_CHUNK);
		assert(scratch != NULL && restore_seed(fd, n, scratch) == 0);
		assert(memcmp(scratch, src, n) == 0);
		free(scratch);
	}
	/* Packed high RAM can begin beyond the 32-bit file offset limit. */
	assert(ftruncate(fd, high + len) == 0);
	i = 3 * SNAPSHOT_CHUNK + 500;
	assert(pwrite(fd, src + i, 1, high + i) == 1);
	memset(ctx.dst, 0xa6, len);
	assert(vm_restore_part(&ctx, fd, high, ctx.base, ctx.dst, len, buf, NULL) == 0);
	assert(memcmp(ctx.dst, src, len) == 0);
	printf("Skipped %zu bytes of sparse checkpoint reads\n", skipped);
	/* Truncate in the second worker's last chunk, then the first's. */
	fail_create = false;
	for (i = 0; i < 2; i++) {
		assert(ftruncate(fd, offset + len - i * SNAPSHOT_CHUNK - 1) == 0);
		assert(vm_restore_part(&ctx, fd, offset, ctx.base, ctx.dst,
		    len, buf, NULL) == -1);
	}
	fclose(file);
	free(ctx.dst);
	free(buf);
	free(src);
	puts("RAM restore workers, fallback, short reads and truncation passed");
	return (0);
}
