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

	low = malloc(LOW);
	high = calloc(1, HIGH);
	data = malloc(LOW + HIGH);
	assert(low != NULL && high != NULL && data != NULL);
	memset(low, 0xa5, LOW);
	fd = mkstemp(path);
	assert(fd >= 0);
	test_sparse(fd);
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
