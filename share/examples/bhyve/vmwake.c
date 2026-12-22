/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Measure periodic userspace wake-up delay on the native and guest OS.
 * Run under the caller's scheduling policy and CPU affinity.
 */

#define	_POSIX_C_SOURCE 200809L
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define	NS_PER_SECOND	UINT64_C(1000000000)

static uint64_t
now_ns(void)
{
	struct timespec ts;

	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
		perror("clock_gettime");
		exit(1);
	}
	return ((uint64_t)ts.tv_sec * NS_PER_SECOND + ts.tv_nsec);
}

static unsigned
number(const char *s, unsigned low, unsigned high)
{
	unsigned long value;
	char *end;

	errno = 0;
	value = strtoul(s, &end, 10);
	if (errno != 0 || s == end || *end != '\0' || *s == '-' ||
	    value < low || value > high) {
		fprintf(stderr, "Expected an integer in [%u, %u]\n", low, high);
		exit(2);
	}
	return ((unsigned)value);
}

int
main(int argc, char **argv)
{
	struct timespec target;
	uint64_t due, observed, period, *delay;
	unsigned count, i, period_us;
	int error;

	if (argc != 3) {
		fprintf(stderr, "usage: vmwake samples period_us\n");
		return (2);
	}
	count = number(argv[1], 1, 1000000);
	period_us = number(argv[2], 100, 1000000);
	period = (uint64_t)period_us * 1000;
	delay = malloc(count * sizeof(*delay));
	if (delay == NULL) {
		perror("malloc");
		return (1);
	}
	/* Touch the sample pages before timing and defer all output. */
	memset(delay, 0xff, count * sizeof(*delay));
	observed = now_ns();
	due = observed;
	for (i = 0; i < count; i++) {
		due += period;
		if (observed < due) {
			target.tv_sec = due / NS_PER_SECOND;
			target.tv_nsec = due % NS_PER_SECOND;
			do {
				error = clock_nanosleep(CLOCK_MONOTONIC,
				    TIMER_ABSTIME, &target, NULL);
			} while (error == EINTR);
			if (error != 0) {
				fprintf(stderr, "clock_nanosleep: %s\n",
				    strerror(error));
				free(delay);
				return (1);
			}
			observed = now_ns();
			if (observed < due) {
				fprintf(stderr, "Timer returned early\n");
				free(delay);
				return (1);
			}
		}
		/*
		 * A single stall can span multiple scheduled events. Charge
		 * each elapsed deadline its delay to the first observed wake.
		 */
		delay[i] = observed - due;
	}
	printf("{\"version\":1,\"kind\":\"vmwake\",\"period_us\":%u,"
	    "\"scheduled\":%u,\"delay_ns\":[", period_us, count);
	for (i = 0; i < count; i++)
		printf("%s%" PRIu64, i == 0 ? "" : ",", delay[i]);
	puts("]}");
	free(delay);
	return (fflush(stdout) != 0 || ferror(stdout) ? 1 : 0);
}
