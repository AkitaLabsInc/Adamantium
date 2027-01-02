/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Pre-copy the packed low and high RAM regions of a bhyve checkpoint.
 * The first pass can tear arbitrarily.  Only the final pass, with all
 * vCPUs and devices paused, produces restorable memory.  Compare every
 * byte, including DMA writes and pages that have since become zero.
 */

#include <sys/stat.h>

#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "snapshot_precopy.h"

#define	CHUNK	(1024 * 1024)
#define	PAGE_BYTES	4096
#define	MIN_HOLE	(4 * PAGE_BYTES)

static const uint8_t zero_page[PAGE_BYTES];

static int
copy_io(int fd, uint8_t *dst, const uint8_t *src, size_t len, off_t off,
    size_t *written)
{
	ssize_t n;

	while (len != 0) {
		if (dst != NULL)
			n = pread(fd, dst, len, off);
		else
			n = pwrite(fd, src, len, off);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			return (errno);
		}
		if (n == 0)
			return (EIO);
		if (dst != NULL)
			dst += n;
		else {
			src += n;
			*written += n;
		}
		len -= n;
		off += n;
	}
	return (0);
}

static int
copy_region(int fd, off_t off, const uint8_t *src, size_t len, uint8_t *prev,
    size_t *written)
{
	const uint8_t *reference;
	size_t start, end, n, page, pos;
	int error;

	while (len != 0) {
		n = len < CHUNK ? len : CHUNK;
		if (prev != NULL) {
			/* A hole reads as zero. Compare its contents too. */
			error = copy_io(fd, prev, NULL, n, off, written);
			if (error != 0)
				return (error);
		}
		/*
		 * The empty seed already reads as zero. Bridge short internal
		 * gaps on this pass to avoid fragmenting nearly dense writes.
		 * During suspension, write only adjacent changed pages.
		 */
		start = end = 0;
		for (pos = 0; pos < n; pos += page) {
			page = n - pos < PAGE_BYTES ? n - pos : PAGE_BYTES;
			reference = prev != NULL ? prev + pos : zero_page;
			if (memcmp(src + pos, reference, page) == 0)
				continue;
			if (end == 0)
				start = pos;
			else if (pos > end &&
			    (prev != NULL || pos - end >= MIN_HOLE)) {
				error = copy_io(fd, NULL, src + start,
				    end - start, off + start, written);
				if (error != 0)
					return (error);
				start = pos;
			}
			end = pos + page;
		}
		if (end != 0) {
			error = copy_io(fd, NULL, src + start, end - start,
			    off + start, written);
			if (error != 0)
				return (error);
		}
		src += n;
		off += n;
		len -= n;
	}
	return (0);
}

int
snapshot_precopy(int fd, const void *low, size_t lowlen, const void *high,
    size_t highlen, bool final, size_t *written)
{
	struct stat st;
	uint8_t *prev;
	int error;

	*written = 0;
	if (low == NULL || lowlen == 0 || (highlen != 0 && high == NULL) ||
	    lowlen > INT64_MAX || highlen > INT64_MAX - lowlen)
		return (EINVAL);
	if (fstat(fd, &st) == -1)
		return (errno);
	if (!S_ISREG(st.st_mode) || st.st_nlink != 1 ||
	    (st.st_mode & (S_IRWXG | S_IRWXO)) != 0 ||
	    st.st_size != (off_t)(final ? lowlen + highlen : 0))
		return (EINVAL);

	/* A zero tail, even the entire high region, still occupies guest RAM. */
	if (!final && ftruncate(fd, (off_t)(lowlen + highlen)) != 0)
		return (errno);
	prev = NULL;
	if (final && (prev = malloc(CHUNK)) == NULL)
		return (ENOMEM);
	error = copy_region(fd, 0, low, lowlen, prev, written);
	if (error == 0 && highlen != 0)
		error = copy_region(fd, lowlen, high, highlen, prev, written);
	free(prev);
	if (error == 0 && fsync(fd) != 0)
		return (errno);
	return (error);
}
