/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * The main thread holds the restore while two new vCPUs register. The
 * controller must get an error rather than a PID during this interval.
 */

#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

static pthread_mutex_t vcpu_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t vcpus_can_run = PTHREAD_COND_INITIALIZER;
static pthread_cond_t registered = PTHREAD_COND_INITIALIZER;
static unsigned vcpus_active, vcpus_suspended;
static bool checkpoint_active;
static atomic_int ran;

#undef CPU_SET
#undef CPU_CLR
#define CPU_SET(id, set)	(*(set) |= 1u << (id))
#define CPU_CLR(id, set)	(*(set) &= ~(1u << (id)))

static int
wait_for_release(pthread_cond_t *cond, pthread_mutex_t *lock)
{
	assert(cond == &vcpus_can_run && lock == &vcpu_lock);
	pthread_cond_signal(&registered);
	return (pthread_cond_wait(cond, lock));
}

typedef struct { const char *cmd, *error; } nvlist_t;
struct vmctx { int dispatched; };
static nvlist_t busy, ready;

static nvlist_t *
dispatch(struct vmctx *ctx, const nvlist_t *request)
{
	assert(strcmp(request->cmd, "get_vm_pid") == 0);
	ctx->dispatched++;
	return (&ready);
}

static struct ipc_command {
	const char *name;
	nvlist_t *(*handler)(struct vmctx *, const nvlist_t *);
} pid_cmd = { "get_vm_pid", dispatch };
static struct ipc_command *commands[] = { &pid_cmd, NULL };

#define IPC_COMMAND_FOREACH(p, set)	for ((p) = commands; *(p); (p)++)
#define nvlist_get_string(n, key)	((n)->cmd)
#define nvlist_create(flags)		(&busy)
#define nvlist_add_string(n, key, value)	((n)->error = (value))
#define pthread_cond_wait		wait_for_release
#include "startup.inc"
#undef pthread_cond_wait

static void *
worker(void *arg)
{
	checkpoint_cpu_add(*(int *)arg);
	atomic_fetch_add(&ran, 1);
	return (NULL);
}

int
main(void)
{
	nvlist_t getpid_req = { .cmd = "get_vm_pid" };
	struct vmctx ctx = { 0 };
	int ids[] = { 0, 1 };
	pthread_t threads[2];

	alarm(10);
	checkpoint_restore_hold(true);
	for (int i = 0; i < 2; i++)
		assert(pthread_create(&threads[i], NULL, worker, &ids[i]) == 0);
	pthread_mutex_lock(&vcpu_lock);
	while (vcpus_suspended != 3)
		pthread_cond_wait(&registered, &vcpu_lock);
	assert(vcpus_active == 3 && atomic_load(&ran) == 0);
	pthread_mutex_unlock(&vcpu_lock);
	assert(handle_message(&ctx, &getpid_req) == &busy);
	assert(busy.error != NULL && ctx.dispatched == 0);

	checkpoint_restore_hold(false);
	ipc_enable();
	assert(handle_message(&ctx, &getpid_req) == &ready);
	assert(ctx.dispatched == 1);
	for (int i = 0; i < 2; i++)
		assert(pthread_join(threads[i], NULL) == 0);
	assert(vcpus_suspended == 0 && atomic_load(&ran) == 2);
	/* A late registration must not depend on seeing the broadcast. */
	checkpoint_cpu_add(2);
	assert(vcpus_active == 7 && vcpus_suspended == 0);
	puts("Restore hold, late registration and IPC readiness passed");
	return (0);
}
