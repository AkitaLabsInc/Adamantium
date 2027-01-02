/* SPDX-License-Identifier: BSD-2-Clause */
#define _GNU_SOURCE
#include <sys/wait.h>
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <paths.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

extern char **environ;
static int basl_verbose_iasl;
static char *compiler;
#define BHYVE_ASL_COMPILER compiler
#include "iasl.inc"

int
main(int argc, char **argv)
{
	char input[] = "input file.asl", output[] = "output file.aml";
	int fd;

	if (argc > 1) {
		assert(argc == 4 && strcmp(argv[1], "-p") == 0);
		assert(strcmp(argv[2], output) == 0);
		assert(fcntl(63, F_GETFD) == -1 && errno == EBADF);
		if (strcmp(argv[3], "fail") == 0)
			return (1);
		if (strcmp(argv[3], "signal") == 0)
			raise(SIGKILL);
		assert(strcmp(argv[3], input) == 0);
		puts("verbose output");
		return (0);
	}
	compiler = argv[0];
	fd = open(_PATH_DEVNULL, O_RDONLY);
	assert(fd != -1 && dup2(fd, 63) == 63);
	assert(basl_run_iasl(input, output) == 0);
	assert(basl_run_iasl("fail", output) == EIO);
	assert(basl_run_iasl("signal", output) == EIO);
	basl_verbose_iasl = 1;
	assert(basl_run_iasl(input, output) == 0);
	assert(fcntl(63, F_GETFD) != -1);
	close(63);
	close(fd);
	return (0);
}
