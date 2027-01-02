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

static int
copy_io(int fd, uint8_t *dst, const uint8_t *src, size_t len, off_t off)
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
		else
			src += n;
		len -= n;
		off += n;
	}
	return (0);
}

static int
copy_region(int fd, off_t off, const uint8_t *src, size_t len, uint8_t *prev,
    size_t *written)
{
	size_t start, end, n, page;
	int error;

	while (len != 0) {
		n = len < CHUNK ? len : CHUNK;
		start = 0;
		if (prev != NULL) {
			error = copy_io(fd, prev, NULL, n, off);
			if (error != 0)
				return (error);
			/* Batch adjacent changed pages into a single write. */
			for (end = 0; end < n; end += page) {
				page = n - end < PAGE_BYTES ? n - end : PAGE_BYTES;
				if (memcmp(src + end, prev + end, page) != 0)
					continue;
				if (end > start) {
					error = copy_io(fd, NULL, src + start,
					    end - start, off + start);
					if (error != 0)
						return (error);
					*written += end - start;
				}
				start = end + page;
			}
		}
		if (start < n) {
			error = copy_io(fd, NULL, src + start, n - start,
			    off + start);
			if (error != 0)
				return (error);
			*written += n - start;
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
