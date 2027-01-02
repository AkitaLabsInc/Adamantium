/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Count seed reads and inject unsupported seeks without requiring a
 * filesystem that exposes holes. Run in a private scratch directory.
 */

#define _GNU_SOURCE
#include <sys/stat.h>

#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define	MIB	(1024 * 1024)
#define	LOW	(3 * MIB + 4096)
#define	HIGH	(3 * MIB + 17)

static enum { NORMAL, UNSUPPORTED, FAILED_DATA, SHORTENED, NATIVE } mode;
static size_t bytes_read;
static unsigned int scans;

static ssize_t
count_read(int fd, void *dst, size_t len, off_t off)
{
	ssize_t n;

	n = pread(fd, dst, len, off);
	if (n > 0)
		bytes_read += n;
	return (n);
}

/* Each region has data only in its middle MiB and a partial tail. */
static off_t
test_seek(int fd, off_t off, int whence)
{
	off_t base;

	if (mode == NATIVE || whence == SEEK_SET || whence == SEEK_CUR)
		return (lseek(fd, off, whence));
	if (mode == UNSUPPORTED) {
		errno = EINVAL;
		return (-1);
	}
	base = off < LOW ? 0 : LOW;
	if (whence == SEEK_HOLE) {
		if (off == base)
			scans++;
		assert(off == base || off == base + 2 * MIB);
	} else {
		assert(whence == SEEK_DATA);
		if (off == base)
			off += MIB;
		else {
			assert(off == base + 2 * MIB);
			if (mode == FAILED_DATA) {
				errno = EIO;
				return (-1);
			}
			if (mode == SHORTENED)
				assert(ftruncate(fd, LOW + HIGH - 1) == 0);
			off += MIB;
		}
	}
	return (lseek(fd, off, SEEK_SET));
}

/* Instrument only production syscalls. Reference reads use the real fd. */
#define	lseek	test_seek
#define	pread	count_read
#include "../../../../usr.sbin/bhyve/snapshot_precopy.c"
#undef pread
#undef lseek

int
main(void)
{
	char path[] = "sparse.XXXXXX";
	unsigned char *data, *low, *high;
	size_t written;
	int fd, error;

	fd = mkstemp(path);
	low = malloc(LOW + HIGH);
	data = malloc(LOW + HIGH);
	assert(fd != -1 && low != NULL && data != NULL);
	high = low + LOW;
	for (mode = NORMAL; mode <= SHORTENED; mode++) {
		scans = 0;
		assert(ftruncate(fd, 0) == 0);
		memset(low, 0, LOW + HIGH);
		low[MIB] = high[2 * MIB - 1] = 7;
		low[LOW - 1] = high[HIGH - 1] = 8;
		assert(snapshot_precopy(fd, low, LOW, high, HIGH, false,
		    &written) == 0 && scans == 0);
		/* Clear existing pages, then dirty disjoint pages in holes. */
		memset(low, 0, LOW + HIGH);
		low[0] = low[2 * PAGE_BYTES] = high[MIB - 1] = 1;
		low[3 * MIB - 1] = high[2 * MIB] = 2;
		assert(lseek(fd, 123, SEEK_SET) == 123);
		bytes_read = 0;
		error = snapshot_precopy(fd, low, LOW, high, HIGH, true,
		    &written);
		assert(lseek(fd, 0, SEEK_CUR) == 123);
		if (mode == SHORTENED) {
			assert(error != 0 && written == 0);
			continue;
		}
		assert(error == 0 && written == 8 * PAGE_BYTES + 17);
		if (mode == NORMAL) {
			assert(scans == 2);
			assert(bytes_read == LOW + HIGH - 4 * MIB);
		} else
			assert(bytes_read == LOW + HIGH);
		assert(pread(fd, data, LOW + HIGH, 0) == LOW + HIGH);
		assert(memcmp(low, data, LOW + HIGH) == 0);
		if (mode == NORMAL) {
			/* A second pass must discover the data in former holes. */
			mode = NATIVE;
			memset(low, 0, LOW + HIGH);
			assert(snapshot_precopy(fd, low, LOW, high, HIGH, true,
			    &written) == 0 && written == 5 * PAGE_BYTES);
			assert(pread(fd, data, LOW + HIGH, 0) == LOW + HIGH);
			assert(memcmp(low, data, LOW + HIGH) == 0);
			mode = NORMAL;
		}
	}
	free(low);
	free(data);
	assert(close(fd) == 0 && unlink(path) == 0);
	puts("Sparse seed comparison, packed regions and seek fallback passed");
	return (0);
}
