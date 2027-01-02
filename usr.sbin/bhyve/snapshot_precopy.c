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
#define	QUERY_BYTES	(16 * 1024 * 1024)
#define	READ_GAP	(16 * PAGE_BYTES)

_Static_assert(CHUNK % (8 * PAGE_BYTES) == 0, "partial bitmap byte per chunk");
static const uint8_t zero_page[PAGE_BYTES];

/*
 * A checkpoint hole reads as zero, but a reused VM or a device may have
 * populated that range. Skip the copy only after the VMM has discarded
 * every page. Merge short runs and unsuccessful discards into the copy.
 */
void
snapshot_restore_chunk(void *dst, const void *src, size_t len, uint64_t gpa,
    snapshot_reclaim_t reclaim, void *arg)
{
	const uint8_t *from = src;
	uint8_t *to = dst;
	size_t copy, pos, start;

	copy = 0;
	if (reclaim != NULL && gpa % PAGE_BYTES == 0 && len <= UINT64_MAX - gpa) {
		pos = 0;
		while (len - pos >= MIN_HOLE) {
			start = pos;
			while (len - pos >= PAGE_BYTES &&
			    memcmp(from + pos, zero_page, PAGE_BYTES) == 0)
				pos += PAGE_BYTES;
			if (pos - start >= MIN_HOLE &&
			    reclaim(arg, gpa + start, pos - start)) {
				if (start > copy)
					memcpy(to + copy, from + copy, start - copy);
				copy = pos;
			}
			/* The first page after this run is nonzero or partial. */
			if (len - pos < PAGE_BYTES)
				break;
			pos += PAGE_BYTES;
		}
	}
	if (len > copy)
		memcpy(to + copy, from + copy, len - copy);
}

static int
validate_image(int fd, const void *low, size_t lowlen, const void *high,
    size_t highlen, bool existing)
{
	struct stat st;

	if (low == NULL || lowlen == 0 || (highlen != 0 && high == NULL) ||
	    lowlen > INT64_MAX || highlen > INT64_MAX - lowlen)
		return (EINVAL);
	if (fstat(fd, &st) == -1)
		return (errno);
	if (!S_ISREG(st.st_mode) || st.st_nlink != 1 ||
	    (st.st_mode & (S_IRWXG | S_IRWXO)) != 0 ||
	    st.st_size != (off_t)(existing ? lowlen + highlen : 0))
		return (EINVAL);
	return (0);
}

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

static bool
marked(const uint8_t *bits, size_t pos)
{
	size_t page;

	page = pos / PAGE_BYTES;
	return ((bits[page / 8] & (1u << (page % 8))) != 0);
}

/*
 * Read nearby candidates together, even across small gaps. Only marked
 * pages will be compared. Unread bytes of prev may be uninitialized.
 */
static int
read_candidates(int fd, off_t off, uint8_t *prev, size_t len,
    const uint8_t *bits)
{
	size_t start, end, pos;
	int error;

	start = end = 0;
	for (pos = 0; pos < len; pos += PAGE_BYTES) {
		if (!marked(bits, pos))
			continue;
		if (end == 0)
			start = pos;
		else if (pos - end >= READ_GAP) {
			error = copy_io(fd, prev + start, NULL, end - start,
			    off + start, NULL);
			if (error != 0)
				return (error);
			start = pos;
		}
		end = pos + PAGE_BYTES;
	}
	if (end == 0)
		return (0);
	return (copy_io(fd, prev + start, NULL, end - start, off + start,
	    NULL));
}

static int
copy_region(int fd, off_t off, const uint8_t *src, size_t len, uint8_t *prev,
    const uint8_t *bits, size_t *written)
{
	const uint8_t *reference;
	size_t start, end, n, page, pos;
	int error;

	while (len != 0) {
		n = len < CHUNK ? len : CHUNK;
		if (prev != NULL) {
			/* A hole reads as zero. Compare its contents too. */
			if (bits == NULL)
				error = copy_io(fd, prev, NULL, n, off, NULL);
			else
				error = read_candidates(fd, off, prev, n, bits);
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
			if (bits != NULL && !marked(bits, pos))
				continue;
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
		if (bits != NULL)
			bits += n / (8 * PAGE_BYTES);
	}
	return (0);
}

int
snapshot_precopy(int fd, const void *low, size_t lowlen, const void *high,
    size_t highlen, bool final, size_t *written)
{
	uint8_t *prev;
	int error;

	*written = 0;
	error = validate_image(fd, low, lowlen, high, highlen, final);
	if (error != 0)
		return (error);

	/* A zero tail, even the whole high region, still occupies guest RAM. */
	if (!final && ftruncate(fd, (off_t)(lowlen + highlen)) != 0)
		return (errno);
	prev = NULL;
	if (final && (prev = malloc(CHUNK)) == NULL)
		return (ENOMEM);
	error = copy_region(fd, 0, low, lowlen, prev, NULL, written);
	if (error == 0 && highlen != 0)
		error = copy_region(fd, lowlen, high, highlen, prev, NULL,
		    written);
	free(prev);
	if (error == 0 && fsync(fd) != 0)
		return (errno);
	return (error);
}

static int
refresh_region(int fd, off_t off, const uint8_t *src, size_t len,
    uint64_t gpa, snapshot_precopy_query_t query, void *arg, uint8_t *prev,
    size_t *candidates, size_t *written)
{
	uint8_t bits[QUERY_BYTES / (8 * PAGE_BYTES)];
	size_t count, n, pos;
	int error;

	while (len != 0) {
		n = len < QUERY_BYTES ? len : QUERY_BYTES;
		memset(bits, 0, sizeof(bits));
		error = query(arg, gpa, n, bits);
		if (error != 0)
			return (error);
		count = 0;
		for (pos = 0; pos < n; pos += PAGE_BYTES) {
			if (marked(bits, pos))
				count += PAGE_BYTES;
		}
		*candidates += count;
		if (count != 0) {
			error = copy_region(fd, off, src, n, prev,
			    count == n ? NULL : bits, written);
			if (error != 0)
				return (error);
		}
		off += n;
		gpa += n;
		src += n;
		len -= n;
	}
	return (0);
}

int
snapshot_precopy_refresh(int fd, const void *low, size_t lowlen,
    const void *high, size_t highlen, uint64_t highbase,
    snapshot_precopy_query_t query, void *arg, size_t *candidates,
    size_t *written)
{
	uint8_t *prev;
	int error;

	*candidates = *written = 0;
	if (query == NULL || (lowlen | highlen | highbase) % PAGE_BYTES != 0 ||
	    (highlen != 0 && (highbase < lowlen ||
	    highlen > UINT64_MAX - highbase)))
		return (EINVAL);
	error = validate_image(fd, low, lowlen, high, highlen, true);
	if (error != 0)
		return (error);
	if ((prev = malloc(CHUNK)) == NULL)
		return (ENOMEM);
	error = refresh_region(fd, 0, low, lowlen, 0, query, arg, prev,
	    candidates, written);
	if (error == 0 && highlen != 0)
		error = refresh_region(fd, lowlen, high, highlen, highbase,
		    query, arg, prev, candidates, written);
	free(prev);
	if (error == 0 && fsync(fd) != 0)
		return (errno);
	return (error);
}
