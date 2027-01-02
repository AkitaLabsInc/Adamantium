/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <assert.h>
#include <err.h>
#include <errno.h>
#include <pthread.h>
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

static bool fail_create;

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

	if (++calls % 7 == 0) {
		errno = EINTR;
		return (-1);
	}
	return (pread(fd, buf, len < 60023 ? len : 60023, off));
}

static int
vm_reclaim_memory(struct vmctx *ctx, uint64_t gpa, size_t len,
    size_t *discarded, size_t *resident)
{
	assert(gpa >= ctx->base && gpa + len <= ctx->base + ctx->len);
	assert(resident == NULL);
	*discarded = len;
	memset(ctx->dst + (gpa - ctx->base), 0, len);
	return (0);
}

#define	min(a, b)	((a) < (b) ? (a) : (b))
#define	pthread_create	test_create
#define	pread		test_read
#include "restore.inc"

int
main(void)
{
	const size_t len = 7 * SNAPSHOT_CHUNK + 62047;
	const size_t offset = 1111;
	struct vmctx ctx = { .base = UINT64_C(1) << 32, .len = len };
	uint8_t *buf, *src;
	FILE *file;
	size_t i;
	int fd;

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
		    len, buf) == 0);
		assert(memcmp(ctx.dst, src, len) == 0 && ctx.dst[len] == 0xa6);
		assert(lseek(fd, 0, SEEK_CUR) == 0);
	}

	/* Truncate in the second worker's last chunk, then the first's. */
	fail_create = false;
	for (i = 0; i < 2; i++) {
		assert(ftruncate(fd, offset + len - i * SNAPSHOT_CHUNK - 1) == 0);
		assert(vm_restore_part(&ctx, fd, offset, ctx.base, ctx.dst,
		    len, buf) == -1);
	}
	fclose(file);
	free(ctx.dst);
	free(buf);
	free(src);
	puts("RAM restore workers, fallback, short reads and truncation passed");
	return (0);
}
