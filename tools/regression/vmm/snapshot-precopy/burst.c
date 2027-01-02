/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Companion for burst.S on a disposable FreeBSD amd64 host.
 */
#include <sys/param.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>

#include <machine/vmm_dev.h>

#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>

#define	MIB		(1024 * 1024)
#define	CONTROL		0x9000
#define	ALIAS		(32 * MIB)
#define	MARKER		0x51a5d00d

static void
invalid(int fd, uint64_t gpa, uint32_t len, uint32_t op)
{
	struct vm_ram_dirty req = { .operation = op, .gpa = gpa, .len = len };

	if (ioctl(fd, VM_RAM_DIRTY, &req) != -1 || errno != EINVAL)
		errx(1, "expected EINVAL for invalid dirty request");
}

static void
trigger(int fd)
{
	volatile uint32_t *control, *alias;
	unsigned int i;

	control = mmap(NULL, PAGE_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, fd,
	    CONTROL);
	alias = mmap(NULL, PAGE_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, fd,
	    ALIAS);
	if (control == MAP_FAILED || alias == MAP_FAILED)
		err(1, "mmap guest");
	if (*control != 1 || *alias != 0)
		errx(1, "expected a fresh burst.S guest");

	/* Model an emulated device writing through a host-only mapping. */
	*alias = MARKER;
	*control = 2;
	for (i = 0; i < 500; i++) {
		if (*control == 3)
			return;
		usleep(10000);
	}
	errx(1, "timed out waiting for guest writes");
}

static void
verify(int fd, bool live)
{
	struct stat st;
	const uint32_t *ram;
	uint32_t word;
	unsigned int i;

	if (fstat(fd, &st) != 0 || st.st_size != 64 * MIB)
		errx(1, "expected a 64 MiB checkpoint");
	ram = mmap(NULL, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
	if (ram == MAP_FAILED)
		err(1, "mmap checkpoint");
	if (ram[CONTROL / 4] != 3 || ram[ALIAS / 4] != (live ? 0 : MARKER))
		errx(1, "unexpected control word or alias value");
	word = 0xabcde123;
	for (i = 8 * MIB / 4; i < 24 * MIB / 4; i++) {
		if (ram[i] != word)
			errx(1, "wrong burst data at GPA %#x", i * 4);
		word += 0x9e3779b9;
	}
}

int
main(int argc, char **argv)
{
	int fd;

	if (argc != 3)
		errx(1, "usage: burst trigger|bounds|live|final path");
	if (strcmp(argv[1], "trigger") == 0 || strcmp(argv[1], "bounds") == 0) {
		if (strncmp(argv[2], "/dev/vmm/", 9) != 0)
			errx(1, "expected a lab VM device");
		fd = open(argv[2], O_RDWR | O_NOFOLLOW);
		if (fd == -1)
			err(1, "open VM");
		if (strcmp(argv[1], "trigger") == 0)
			trigger(fd);
		else {
			invalid(fd, 1, PAGE_SIZE, VM_RAM_DIRTY_QUERY);
			invalid(fd, 0, 0, VM_RAM_DIRTY_RESET);
			invalid(fd, 0, VM_RAM_DIRTY_MAX + PAGE_SIZE,
			    VM_RAM_DIRTY_QUERY);
			invalid(fd, 64 * MIB - PAGE_SIZE, 2 * PAGE_SIZE,
			    VM_RAM_DIRTY_RESET);
			invalid(fd, UINT64_MAX - PAGE_MASK, PAGE_SIZE,
			    VM_RAM_DIRTY_QUERY);
			invalid(fd, 0xffff0000, PAGE_SIZE, VM_RAM_DIRTY_RESET);
			invalid(fd, 0, PAGE_SIZE, UINT32_MAX);
		}
	} else if (strcmp(argv[1], "live") == 0 ||
	    strcmp(argv[1], "final") == 0) {
		fd = open(argv[2], O_RDONLY | O_NOFOLLOW);
		if (fd == -1)
			err(1, "open checkpoint");
		verify(fd, strcmp(argv[1], "live") == 0);
	} else
		errx(1, "unknown operation");
	return (0);
}
