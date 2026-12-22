/* SPDX-License-Identifier: BSD-2-Clause */
/* Build on Linux. Run the same static executable natively and in LinuxBox. */
#define _GNU_SOURCE
#include <sys/mman.h>

#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#define CHECK(expr) do {                                               \
	if (!(expr))                                                   \
		errx(1, "line %d: %s (errno %d)", __LINE__, #expr, errno); \
} while (0)

int
main(void)
{
	char buf[8];
	int fd, p[2];

	fd = memfd_create("linuxbox", MFD_CLOEXEC | MFD_ALLOW_SEALING);
	CHECK(fd >= 0);
	CHECK(write(fd, "sample", 6) == 6);
	CHECK(pread(fd, buf, 3, 2) == 3 && memcmp(buf, "mpl", 3) == 0);
	CHECK(pread(fd, buf, sizeof(buf), 6) == 0);
	CHECK(lseek(fd, 0, SEEK_CUR) == 6);
	CHECK(fcntl(fd, F_ADD_SEALS, 0x40000000 | F_SEAL_GROW) == -1 &&
	    errno == EINVAL);
	CHECK(fcntl(fd, F_GET_SEALS) == 0);
	CHECK(fcntl(fd, F_ADD_SEALS, F_SEAL_WRITE) == 0);
	CHECK(fcntl(fd, F_GET_SEALS) == F_SEAL_WRITE);
	CHECK(write(fd, "x", 1) == -1 && errno == EPERM);
	CHECK(pread(fd, buf, sizeof(buf), 0) == 6 &&
	    memcmp(buf, "sample", 6) == 0);
	CHECK(close(fd) == 0);
	CHECK(pread(fd, buf, 1, 0) == -1 && errno == EBADF);
	CHECK(pipe(p) == 0);
	CHECK(pread(p[0], buf, 1, 0) == -1 && errno == ESPIPE);
	CHECK(close(p[0]) == 0 && close(p[1]) == 0);
	fd = open("/", O_RDONLY | O_DIRECTORY);
	CHECK(fd >= 0);
	CHECK(pread(fd, buf, 0, 0) == -1 && errno == EISDIR);
	CHECK(pread(fd, buf, 1, 0) == -1 && errno == EISDIR);
	CHECK(close(fd) == 0);
	puts("Linux memfd reads, seals and pread errors passed");
	return (0);
}
