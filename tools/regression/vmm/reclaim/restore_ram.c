/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/param.h>
#include <sys/ioctl.h>
#include <sys/mman.h>

#include <dev/vmm/vmm_mem.h>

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
	vm_destroy(ctx);
}

static void
reject(uint64_t gpa, const void *source, size_t size, int error,
    const char *test)
{
	if (vm_restore_ram(ctx, gpa, source, size) != -1)
		errx(1, "%s succeeded", test);
	if (errno != error)
		err(1, "%s (expected errno %d)", test, error);
}

int
main(void)
{
	const int rw = PROT_READ | PROT_WRITE;
	const size_t page = getpagesize(), chunk = VM_RESTORE_RAM_MAX;
	const size_t size = chunk + 2 * page;
	struct vm_restore_ram req;
	uint8_t *ram, *dev, *source, *expected, *buffer, *partial;
	char name[64], path[128];
	uint64_t high;
	size_t i;
	int fd;

	/* No vCPU ever runs. Fail on a name collision. */
	snprintf(name, sizeof(name), "restore-ram-%d-%08x", getpid(),
	    arc4random());
	if (vm_create(name) != 0)
		err(1, "create %s", name);
	ctx = vm_open(name);
	if (ctx == NULL)
		err(1, "open %s", name);
	atexit(cleanup);
	if (vm_setup_memory(ctx, size, VM_MMAP_ALL) != 0)
		err(1, "allocate guest RAM");
	ram = vm_map_gpa(ctx, 0, size);
	expected = malloc(size);
	buffer = malloc(size + 1);
	if (ram == NULL || expected == NULL || buffer == NULL)
		errx(1, "allocate test buffers");
	source = buffer + 1;	/* Only the guest range needs page alignment. */

	/* Alias two adjacent spans above 4 GiB without allocating 4 GiB. */
	high = vm_get_highmem_base(ctx) + page;
	if (vm_mmap_memseg(ctx, high, VM_SYSMEM, 3 * page, 2 * page,
	    rw) != 0 || vm_mmap_memseg(ctx, high + 2 * page, VM_SYSMEM,
	    5 * page, page, rw) != 0 || vm_mmap_memseg(ctx,
	    high + 3 * page, VM_SYSMEM, 6 * page, page, PROT_READ) != 0)
		err(1, "map high aliases");
	dev = vm_create_devmem(ctx, VM_FRAMEBUFFER, "screen", page);
	if (dev == MAP_FAILED || vm_mmap_memseg(ctx, high + 4 * page,
	    VM_FRAMEBUFFER, 0, page, rw) != 0)
		err(1, "map device memory");
	memset(dev, 0xa5, page);
	if (vm_limit_rights(ctx) != 0)
		err(1, "limit VMM rights");

	/* Keep the destination untouched until the first restore. */
	memset(ram, 0xa5, page);
	memset(ram + page + chunk, 0xa5, page);
	memset(expected, 0xa5, size);
	for (i = 0; i < chunk; i++)
		source[i] = (uint8_t)(i + i / page);
	memcpy(expected + page, source, chunk);
	if (vm_restore_ram(ctx, page, source, chunk) != 0)
		err(1, "restore maximum chunk");
	if (memcmp(ram, expected, size) != 0)
		errx(1, "initial restore or guard mismatch");

	/* Overwrite resident data with zeros through a nonzero segment offset. */
	memset(source, 0, 2 * page);
	if (vm_restore_ram(ctx, high, source, 2 * page) != 0)
		err(1, "restore high alias");
	memset(expected + 3 * page, 0, 2 * page);
	if (memcmp(ram, expected, size) != 0)
		errx(1, "stale bytes or incorrect high address translation");

	memset(source, 0x6d, size);
	reject(0, source, 0, EINVAL, "empty restore");
	reject(1, source, page, EINVAL, "unaligned GPA");
	reject(0, source, page - 1, EINVAL, "unaligned length");
	reject(0, source, chunk + page, EINVAL, "oversized restore");
	reject(UINT64_MAX - page + 1, source, page, EINVAL, "GPA overflow");
	reject(size, source, page, EINVAL, "unmapped GPA");
	reject(size - page, source, 2 * page, EINVAL, "partial RAM range");
	reject(high + page, source, 2 * page, EINVAL, "crossing mappings");
	reject(high + 3 * page, source, page, EACCES, "read-only RAM");
	reject(high + 4 * page, source, page, EINVAL, "device memory");
	snprintf(path, sizeof(path), "/dev/vmm/%s", name);
	fd = open(path, O_RDONLY);
	if (fd < 0)
		err(1, "open read-only VM descriptor");
	req = (struct vm_restore_ram){ .len = page, .src = (uintptr_t)source };
	if (ioctl(fd, VM_RESTORE_RAM, &req) != -1 || errno != EBADF)
		errx(1, "expected EBADF on read-only VM descriptor");
	close(fd);
	if (memcmp(ram, expected, size) != 0 || memcmp(dev, expected, page) != 0)
		errx(1, "rejected range changed RAM or device memory");

	/* A copy fault may leave a prefix. Repair the whole span before use. */
	partial = mmap(NULL, 2 * page, rw, MAP_ANON | MAP_PRIVATE, -1, 0);
	if (partial == MAP_FAILED || mprotect(partial + page, page,
	    PROT_NONE) != 0)
		err(1, "protect second source page");
	memset(partial, 0x79, page);
	reject(0, partial, 2 * page, EFAULT, "fault on second page");
	munmap(partial, 2 * page);
	if (vm_restore_ram(ctx, 0, source, 2 * page) != 0)
		err(1, "retry after source fault");
	memcpy(expected, source, 2 * page);
	vm_set_memflags(ctx, VM_MEM_F_WIRED);
	if (vm_mmap_memseg(ctx, high + 5 * page, VM_SYSMEM, 2 * page, page,
	    rw) != 0)
		err(1, "map wired alias");
	reject(high + 5 * page, source, page, EBUSY, "wired mapping");
	if (memcmp(ram, expected, size) != 0)
		errx(1, "fault recovery or wired mapping mismatch");
	free(buffer);
	free(expected);
	puts("Guest RAM restore, bounds, high aliases and protections passed");
	return (0);
}
