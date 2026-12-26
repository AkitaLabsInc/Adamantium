/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Linux ABI regression for an unprivileged disposable FreeBSD test account.
 * Build as a static Linux binary. No root privileges or mounts are needed.
 */
#define _GNU_SOURCE
#include <sys/mman.h>
#include <sys/syscall.h>
#include <sys/wait.h>

#include <err.h>
#include <errno.h>
#include <linux/sched.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <unistd.h>

static void *
thread_main(void *arg)
{

	return (arg);
}

static void
check(int version, uint64_t flags)
{
	struct clone_args args = { .flags = flags, .exit_signal = SIGCHLD };
	int status;
	pid_t child;

	if (version == 3)
		child = syscall(SYS_clone3, &args, sizeof(args));
	else
		child = syscall(SYS_clone, (unsigned long)flags | SIGCHLD,
		    0, 0, 0, 0);
	if (child == 0)
		_exit(0);
	if (child < 0) {
		if (flags != 0 && errno == EINVAL)
			return;
		err(1, "clone v%d flags %#llx", version,
		    (unsigned long long)flags);
	}
	if (waitpid(child, &status, 0) != child || !WIFEXITED(status) ||
	    WEXITSTATUS(status) != 0)
		errx(1, "clone v%d child did not exit cleanly", version);
	if (flags != 0)
		errx(1, "clone v%d accepted unsupported flags %#llx", version,
		    (unsigned long long)flags);
}

int
main(void)
{
	static const uint64_t flags[] = {
		0, CLONE_NEWNS, CLONE_NEWCGROUP, CLONE_NEWUTS, CLONE_NEWIPC,
		CLONE_NEWUSER, CLONE_NEWPID, CLONE_NEWNET,
		CLONE_NEWUSER | CLONE_NEWNS | CLONE_NEWPID
	};
	pthread_t thread;
	void *result;
	int token;

	if (geteuid() == 0)
		errx(1, "run as the test user");
	if (pthread_create(&thread, NULL, thread_main, &token) != 0 ||
	    pthread_join(thread, &result) != 0 || result != &token)
		errx(1, "ordinary thread failed");
	if (syscall(SYS_unshare, CLONE_NEWUSER) != -1 || errno != ENOSYS)
		errx(1, "unexpected unshare(CLONE_NEWUSER) result");
#if defined(MADV_GUARD_INSTALL) && defined(MADV_GUARD_REMOVE)
	if (madvise(NULL, 0, MADV_GUARD_INSTALL) != -1 || errno != EINVAL ||
	    madvise(NULL, 0, MADV_GUARD_REMOVE) != -1 || errno != EINVAL)
		errx(1, "unexpected guard page advice result");
#endif
	for (size_t i = 0; i < sizeof(flags) / sizeof(flags[0]); i++) {
		check(2, flags[i]);
		check(3, flags[i]);
	}
	check(3, CLONE_NEWTIME);
	printf("LINUX_NAMESPACE_CHECKS_PASSED bits=%zu\n", sizeof(void *) * 8);
	return (0);
}
