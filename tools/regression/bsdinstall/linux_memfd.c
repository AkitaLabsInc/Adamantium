/* SPDX-License-Identifier: BSD-2-Clause */
/* Build on Linux. Run the same static executable natively and in LinuxBox. */
#define _GNU_SOURCE
#include <sys/mman.h>
#include <sys/uio.h>

#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#define CHECK(expr) do {                                               \
	if (!(expr))                                                   \
		errx(1, "line %d: %s (errno %d)", __LINE__, #expr, errno); \
} while (0)

struct descriptor_swap {
	int shared;
	int memfd;
	int directory;
	atomic_bool stop;
};

static void *
swap_descriptor(void *argument)
{
	struct descriptor_swap *swap = argument;

	while (!atomic_load(&swap->stop)) {
		CHECK(dup2(swap->memfd, swap->shared) == swap->shared);
		CHECK(dup2(swap->directory, swap->shared) == swap->shared);
	}
	return (NULL);
}

static void
check_descriptor_replacement(int directory)
{
	struct descriptor_swap swap = { .directory = directory };
	pthread_t other;
	char byte;
	ssize_t result;

	swap.memfd = memfd_create("pread-concurrent", MFD_CLOEXEC);
	CHECK(swap.memfd >= 0);
	CHECK(write(swap.memfd, "x", 1) == 1);
	swap.shared = dup(swap.memfd);
	CHECK(swap.shared >= 0);
	atomic_init(&swap.stop, false);
	CHECK(pthread_create(&other, NULL, swap_descriptor, &swap) == 0);
	for (unsigned int i = 0; i < 20000; i++) {
		byte = 0;
		result = pread(swap.shared, &byte, 1, 0);
		CHECK((result == 1 && byte == 'x') ||
		    (result == -1 && errno == EISDIR && byte == 0));
	}
	atomic_store(&swap.stop, true);
	CHECK(pthread_join(other, NULL) == 0);
	CHECK(close(swap.shared) == 0 && close(swap.memfd) == 0);
}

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
	struct iovec empty = {buf, 0}, full = {buf, 1};
	CHECK(preadv(fd, &empty, 1, 0) == 0);
	CHECK(preadv(fd, &full, 1, 0) == -1 && errno == EISDIR);
	CHECK(pread(fd, buf, 1, -1) == -1 && errno == EINVAL);
	check_descriptor_replacement(fd);
	CHECK(close(fd) == 0);
	puts("Linux memfd reads, seals and pread errors passed");
	return (0);
}
