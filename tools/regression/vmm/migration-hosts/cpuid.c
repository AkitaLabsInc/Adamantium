/* SPDX-License-Identifier: BSD-2-Clause */
/* Print one feature vector per logical CPU. Only this thread is pinned. */
#include <sys/param.h>
#include <sys/cpuset.h>

#include <cpuid.h>
#include <err.h>
#include <stdio.h>
#include <string.h>

static void
sample(int cpu)
{
	unsigned a, b, c, d, limit, ext, flags;
	char vendor[13] = {0};

	__cpuid_count(0, 0, limit, b, c, d);
	memcpy(vendor, &b, 4);
	memcpy(vendor + 4, &d, 4);
	memcpy(vendor + 8, &c, 4);
	__cpuid_count(0x80000000, 0, ext, b, c, d);
	if (limit < 1 || ext < 0x80000008)
		errx(1, "CPU %d lacks required CPUID leaves", cpu);
	printf("%d %s %08x %08x", cpu, vendor, limit, ext);
	/* Leaf 1 EBX includes the local APIC ID. Omit topology fields. */
	__cpuid_count(1, 0, a, b, flags, d);
	printf(" %08x %08x %08x", a, flags, d);
	a = b = c = d = 0;
	if (limit >= 7)
		__cpuid_count(7, 0, a, b, c, d);
	printf(" %08x %08x %08x %08x", a, b, c, d);
	if (a >= 1)
		__cpuid_count(7, 1, a, b, c, d);
	else
		a = b = c = d = 0;
	printf(" %08x %08x %08x %08x", a, b, c, d);
	__cpuid_count(0x80000001, 0, a, b, c, d);
	printf(" %08x %08x", c, d);
	__cpuid_count(0x80000008, 0, a, b, c, d);
	printf(" %08x %08x", a, b);
	d = 0;
	if (ext >= 0x8000000a)
		__cpuid_count(0x8000000a, 0, a, b, c, d);
	printf(" %08x", d);
	/* Mirror vmm_host_state_init(). Reading XCR0 requires OSXSAVE. */
	a = b = c = d = 0;
	if (limit >= 0xd && (flags & (1U << 27)) != 0) {
		__asm volatile("xgetbv" : "=a"(a), "=d"(d) : "c"(0));
		printf(" %08x %08x", a, d);
		__cpuid_count(0xd, 0, a, b, c, d);
	} else
		printf(" 00000000 00000000");
	printf(" %08x %08x %08x %08x", a, b, c, d);
	/* Extended register component sizes and offsets through AVX-512. */
	for (int i = 2; i <= 7; i++) {
		a = b = 0;
		if (limit >= 0xd)
			__cpuid_count(0xd, i, a, b, c, d);
		printf(" %08x %08x", a, b);
	}
	putchar('\n');
}

int
main(void)
{
	cpuset_t allowed, one;
	int i;

	if (cpuset_getaffinity(CPU_LEVEL_WHICH, CPU_WHICH_TID, -1,
	    sizeof(allowed), &allowed) != 0)
		err(1, "cpuset_getaffinity");
	CPU_FOREACH_ISSET(i, &allowed) {
		CPU_ZERO(&one);
		CPU_SET(i, &one);
		if (cpuset_setaffinity(CPU_LEVEL_WHICH, CPU_WHICH_TID, -1,
		    sizeof(one), &one) != 0)
			err(1, "cpuset_setaffinity");
		sample(i);
	}
	return (fflush(stdout) != 0 || ferror(stdout));
}
