/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/param.h>
#include <sys/mman.h>

#include <machine/vmm.h>
#include <machine/vmm_dev.h>
#include <dev/vmm/vmm_dev.h>

#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <vmmapi.h>

static struct vmctx *ctx;

static void
cleanup(void)
{
	if (ctx != NULL)
		vm_destroy(ctx);
}

static void
check(bool condition, const char *message)
{
	if (!condition)
		errx(1, "%s", message);
}

static bool
filled(const uint8_t *bytes, size_t len, uint8_t value)
{
	size_t i;

	for (i = 0; i < len; i++) {
		if (bytes[i] != value)
			return (false);
	}
	return (true);
}

int
main(void)
{
	char name[64];
	uint8_t *ram, *external;
	struct vm_balloon_state balloon;
	struct vm_balloon_stats stats;
	uint64_t sample;
	size_t pagesize, size, discarded, resident;
	int fd;

	pagesize = getpagesize();
	size = 4 * pagesize;
	atexit(cleanup);
	snprintf(name, sizeof(name), "reclaim-%d", getpid());
	ctx = vm_openf(name, VMMAPI_OPEN_CREATE);
	check(ctx != NULL, "create guest");
	check(vm_setup_memory(ctx, size, VM_MMAP_ALL) == 0, "allocate RAM");
	check(vm_limit_rights(ctx) == 0, "limit VMM rights");
	ram = vm_map_gpa(ctx, 0, size);
	check(ram != NULL, "map RAM");

	/* Test an empty object, then a gap bounded by two resident pages. */
	check(vm_reclaim_memory(ctx, 0, size, &discarded, &resident) == 0 &&
	    discarded == size && resident == 0, "discard untouched RAM");
	ram[0] = 0x12;
	ram[3 * pagesize] = 0x34;
	check(vm_reclaim_memory(ctx, pagesize, 2 * pagesize, &discarded,
	    &resident) == 0 && discarded == 2 * pagesize && resident == 0 &&
	    ram[0] == 0x12 && ram[3 * pagesize] == 0x34,
	    "preserve resident pages at both ends of a gap");
	check(vm_reclaim_memory(ctx, pagesize, 3 * pagesize, &discarded,
	    &resident) == 0 && discarded == 3 * pagesize &&
	    resident == pagesize && ram[0] == 0x12 &&
	    filled(ram + pagesize, 3 * pagesize, 0),
	    "reclaim a resident last page after an empty run");

	balloon = (struct vm_balloon_state){ .operation = VM_BALLOON_INIT,
	    .target = pagesize };
	check(vm_balloon_ctl(ctx, &balloon) == 0 && balloon.enabled &&
	    balloon.target == pagesize, "initialize live balloon");
	stats = (struct vm_balloon_stats){ .operation = VM_BALLOON_STATS_GET };
	check(vm_balloon_stats(ctx, &stats) < 0 && errno == ENOENT, "no initial report");
	stats.operation = VM_BALLOON_STATS_REPORT;
	stats.available = pagesize;
	stats.total = size;
	stats.oom_kills = 4;
	check(vm_balloon_stats(ctx, &stats) == 0, "report guest pressure");
	stats = (struct vm_balloon_stats){ .operation = VM_BALLOON_STATS_GET };
	check(vm_balloon_stats(ctx, &stats) == 0 && stats.available == pagesize &&
	    stats.capacity == size && stats.oom_kills == 4 && stats.sample != 0,
	    "read memory report under Capsicum");
	sample = stats.sample;
	stats.operation = VM_BALLOON_STATS_ADJUST;
	stats.target = size;
	check(vm_balloon_stats(ctx, &stats) < 0 && errno == EINVAL,
	    "reject conditional inflation beyond VM limit");
	stats.target = 0;
	check(vm_balloon_stats(ctx, &stats) == 0, "conditional deflation");
	check(vm_balloon_stats(ctx, &stats) < 0 && errno == ESTALE, "reject duplicate adjustment");
	stats.operation = VM_BALLOON_STATS_REPORT;
	check(vm_balloon_stats(ctx, &stats) == 0, "publish next report");
	stats.operation = VM_BALLOON_STATS_GET;
	check(vm_balloon_stats(ctx, &stats) == 0 && stats.sample != sample &&
	    stats.target == 0, "distinct guest reports");
#ifdef __amd64__
	check(vm_assign_pptdev(ctx, 255, 31, 7) == -1 && errno == EBUSY,
	    "reject PCI assignment to balloon-enabled guest before selecting a device");
#endif
	vm_set_memflags(ctx, VM_MEM_F_WIRED);
	check(vm_mmap_memseg(ctx, 2 * size, 0, 0, pagesize, PROT_READ | PROT_WRITE) == -1 &&
	    errno == EBUSY, "reject new wired system memory mapping");
	vm_set_memflags(ctx, 0);
	balloon.operation = VM_BALLOON_SET_TARGET;
	balloon.target = 2 * pagesize;
	check(vm_balloon_ctl(ctx, &balloon) == 0 && balloon.target == 2 * pagesize,
	    "change live balloon target");
	stats.operation = VM_BALLOON_STATS_ADJUST;
	check(vm_balloon_stats(ctx, &stats) < 0 && errno == ESTALE, "manual override wins");
	puts("VMM guest pressure reporting and conditional target updates passed");
	balloon.operation = VM_BALLOON_SET_ACTUAL;
	balloon.actual = pagesize;
	check(vm_balloon_ctl(ctx, &balloon) == 0 && balloon.actual == pagesize,
	    "record actual guest inflation");
	memset(ram, 0x5a, size);
	check(mlock(ram + pagesize, pagesize) == 0, "wire one host mapping");
	check(vm_reclaim_memory(ctx, 0, 3 * pagesize, &discarded, &resident) == 0,
	    "discard unused guest RAM");
	check(discarded == 2 * pagesize && resident == 2 * pagesize,
	    "skip the temporarily wired page");
	balloon.operation = VM_BALLOON_GET;
	check(vm_balloon_ctl(ctx, &balloon) == 0 && balloon.enabled &&
	    balloon.discarded == discarded && balloon.resident == resident &&
	    balloon.target == 2 * pagesize && balloon.actual == pagesize,
	    "query live balloon counters");
	check(filled(ram, pagesize, 0) && filled(ram + pagesize, pagesize, 0x5a) &&
	    filled(ram + 2 * pagesize, pagesize, 0) &&
	    filled(ram + 3 * pagesize, pagesize, 0x5a), "verify zero-filled refault and preserved pages");
	check(munlock(ram + pagesize, pagesize) == 0, "unwire host mapping");
	check(vm_reclaim_memory(ctx, pagesize, pagesize, &discarded, &resident) == 0 &&
	    discarded == pagesize && resident == pagesize && filled(ram + pagesize, pagesize, 0),
	    "reclaim after unwiring");
	check(vm_reclaim_memory(ctx, 3 * pagesize, 2 * pagesize, NULL, NULL) == -1 &&
	    errno == EINVAL && filled(ram + 3 * pagesize, pagesize, 0x5a),
	    "reject a range extending beyond RAM without partial discard");
	check(vm_reclaim_memory(ctx, 1, pagesize, NULL, NULL) == -1 && errno == EINVAL,
	    "reject unaligned range");
	check(vm_reclaim_memory(ctx, UINT64_MAX - pagesize + 1, pagesize, NULL, NULL) == -1 &&
	    errno == EINVAL, "reject overflowing range");
	fd = shm_open(SHM_ANON, O_RDWR, 0600);
	check(fd >= 0 && ftruncate(fd, pagesize) == 0, "create device backing");
	external = mmap(NULL, pagesize, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	check(external != MAP_FAILED, "map device backing");
	memset(external, 0x7c, pagesize);
	check(vm_map_user_mem(ctx, size + pagesize, external, pagesize) == 0,
	    "map device aperture");
	check(vm_reclaim_memory(ctx, size + pagesize, pagesize, NULL, NULL) == -1 &&
	    errno == EINVAL && filled(external, pagesize, 0x7c), "protect external device memory");
	check(vm_unmap_user_mem(ctx, size + pagesize, pagesize) == 0, "unmap device aperture");
	munmap(external, pagesize);
	close(fd);
	check(vm_reinit(ctx) == 0, "reinitialize balloon-enabled guest");
	balloon = (struct vm_balloon_state){ .operation = VM_BALLOON_GET };
	check(vm_balloon_ctl(ctx, &balloon) == 0 && !balloon.enabled &&
	    balloon.target == 0 && balloon.actual == 0 && balloon.discarded == 0 &&
	    balloon.resident == 0, "reset balloon state on VM reinitialization");
	balloon.operation = VM_BALLOON_INIT;
	check(vm_balloon_ctl(ctx, &balloon) == 0 && balloon.enabled,
	    "recreate balloon after VM reset");
	vm_destroy(ctx);
	ctx = NULL;

	snprintf(name, sizeof(name), "reclaim-wired-%d", getpid());
	ctx = vm_openf(name, VMMAPI_OPEN_CREATE);
	check(ctx != NULL, "create wired guest");
	vm_set_memflags(ctx, VM_MEM_F_WIRED);
	check(vm_setup_memory(ctx, size, VM_MMAP_ALL) == 0, "allocate wired RAM");
	balloon = (struct vm_balloon_state){ .operation = VM_BALLOON_INIT };
	check(vm_balloon_ctl(ctx, &balloon) == -1 && errno == EBUSY,
	    "reject balloon on wired guest");
	ram = vm_map_gpa(ctx, 0, size);
	check(ram != NULL, "map wired RAM");
	memset(ram, 0x91, size);
	check(vm_reclaim_memory(ctx, 0, pagesize, NULL, NULL) == -1 && errno == EBUSY &&
	    filled(ram, size, 0x91), "protect wired guest RAM");
	puts("Guest RAM reclaim, refault, wired pages and device protection passed");
	return (0);
}
