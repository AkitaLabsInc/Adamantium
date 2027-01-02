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

int
main(void)
{
	char path[] = "precopy.XXXXXX";
	unsigned char *low, *high, *data;
	size_t n;
	int fd, ro;

	low = malloc(LOW);
	high = calloc(1, HIGH);
	data = malloc(LOW + HIGH);
	assert(low != NULL && high != NULL && data != NULL);
	memset(low, 0xa5, LOW);
	fd = mkstemp(path);
	assert(fd >= 0);
	assert(snapshot_precopy(fd, low, LOW, high, HIGH, true, &n) == EINVAL);
	assert(snapshot_precopy(fd, low, LOW, high, HIGH, false, &n) == 0);
	assert(n == LOW + HIGH);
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
	printf("seed=%u delta=%zu\n", LOW + HIGH, n);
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
