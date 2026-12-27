/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#undef NDEBUG
#include <assert.h>
#include "../mevent.c"

static void
timer_callback(int fd __unused, enum ev_type type __unused,
    void *arg __unused)
{
	assert(false);
}

int
main(void)
{
	struct mevent *timers[MEVENT_MAX + 3];
	struct kevent changes[MEVENT_MAX];
	int count;

	for (size_t i = 0; i < nitems(timers); i++) {
		timers[i] = mevent_add(60000, EVF_TIMER, timer_callback, NULL);
		assert(timers[i] != NULL);
	}
	for (size_t i = 0; i < nitems(timers); i++)
		assert(mevent_delete_sync(timers[i]) == 0);

	count = mevent_build(changes);
	assert(count == MEVENT_MAX);
	assert(kevent(mfd, changes, count, NULL, 0, NULL) == 0);

	count = mevent_build(changes);
	assert(count == 3);
	assert(kevent(mfd, changes, count, NULL, 0, NULL) == 0);
	assert(mevent_build(changes) == 0);
	assert(LIST_EMPTY(&global_head));
	close(mfd);
	return (0);
}
