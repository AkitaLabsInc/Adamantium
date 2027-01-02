/* SPDX-License-Identifier: BSD-2-Clause */
/*
 * From the source root, build with
 * cc -O2 tools/regression/vmm/snapshot-precopy/ram_bench.c \
 *     usr.sbin/bhyve/snapshot_precopy.c -o /tmp/ram_bench
 * Run from a private scratch directory on the filesystem under test.
 * Times include fsync. The byte counts measure submitted writes.
 */
#undef NDEBUG
#include <sys/mman.h>
#include <sys/stat.h>

#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "../../../../usr.sbin/bhyve/snapshot_precopy.h"

#define	PAGE	4096
#define	SIZE	(128 * 1024 * 1024)
#define	LOW	(3 * SIZE / 4)

static double
milliseconds(void)
{
	struct timespec ts;

	assert(clock_gettime(CLOCK_MONOTONIC, &ts) == 0);
	return (ts.tv_sec * 1000.0 + ts.tv_nsec / 1e6);
}

int
main(void)
{
	const char *patterns[] = {
		"zero", "sparse", "mostly-dense", "dense", "sparse-chunks"
	};
	char path[] = "ram-bench.XXXXXX";
	unsigned char *ram, *image;
	double start, seed_ms, final_ms;
	size_t seed, delta, i;
	int fd, run, pattern;

	fd = mkstemp(path);
	ram = malloc(SIZE);
	assert(fd >= 0 && ram != NULL);
	puts("pattern,run,seed_bytes,seed_ms,delta_bytes,delta_ms");
	for (run = 1; run <= 5; run++) {
		for (pattern = 0; pattern < 5; pattern++) {
			assert(ftruncate(fd, 0) == 0);
			memset(ram, pattern < 2 ? 0 : 0xa5, SIZE);
			/* Leave three of every four consecutive MiB empty. */
			if (pattern == 4) {
				for (i = 0; i < SIZE; i += 1024 * PAGE)
					memset(ram + i, 0, 768 * PAGE);
			}
			for (i = 0; i < SIZE; i += 16 * PAGE) {
				if (pattern == 1)
					memset(ram + i, 0xa5, PAGE);
				if (pattern == 2)
					memset(ram + i + 7 * PAGE, 0, PAGE);
			}
			start = milliseconds();
			assert(snapshot_precopy(fd, ram, LOW, ram + LOW,
			    SIZE - LOW, false, &seed) == 0);
			seed_ms = milliseconds() - start;

			/* Change two adjacent pages per 256 KiB in every case. */
			for (i = 0; i < SIZE; i += 64 * PAGE) {
				memset(ram + i, ram[i] == 0 ? 0xa5 : 0, PAGE);
				ram[i + PAGE] ^= 1;
			}
			start = milliseconds();
			assert(snapshot_precopy(fd, ram, LOW, ram + LOW,
			    SIZE - LOW, true, &delta) == 0);
			final_ms = milliseconds() - start;
			assert(delta == SIZE / 32);
			image = mmap(NULL, SIZE, PROT_READ, MAP_PRIVATE, fd, 0);
			assert(image != MAP_FAILED && memcmp(image, ram, SIZE) == 0);
			assert(munmap(image, SIZE) == 0);
			printf("%s,%d,%zu,%.3f,%zu,%.3f\n", patterns[pattern],
			    run, seed, seed_ms, delta, final_ms);
		}
	}
	free(ram);
	assert(close(fd) == 0 && unlink(path) == 0);
	return (0);
}
