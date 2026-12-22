/* SPDX-License-Identifier: BSD-2-Clause */
/* Run the driver page walker with aligned user memory as its DMAP. */
#undef NDEBUG
#include <sys/param.h>
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef PAGE_SHIFT
#define	PAGE_SHIFT	12
#endif
#define	PG	4096UL
#define	MB2	(512 * PG)
#define	GB	(512 * MB2)

static int tables;

static uint64_t *
amdvi_pt_alloc(void)
{
	void *page;

	assert(posix_memalign(&page, PG, PG) == 0);
	tables++;
	return (memset(page, 0, PG));
}

#define	amdvi_pt_phys(p)	((uintptr_t)(p))
#define	amdvi_pt_ptr(pa)	((uint64_t *)(uintptr_t)(pa))
#define	amdvi_pt_store(p, v)	(*(p) = (v))
#define	amdvi_pt_free(p)	do { tables--; free(p); } while (0)
#include "amdvi_pt.h"

static uint64_t
lookup(uint64_t *root, unsigned int level, uint64_t addr, unsigned int leaf)
{
	uint64_t e, span;

	for (; level > 0; level--) {
		span = amdvi_span(level);
		e = root[(addr / span) & 511];
		if ((e & AMDVI_PT_PRESENT) == 0) {
			assert(leaf == 0);
			return (UINT64_MAX);
		}
		assert((e & AMDVI_PT_RW) == AMDVI_PT_RW);
		if (AMDVI_PD_LEVEL(e) == 0) {
			assert(leaf == level);
			return ((e & AMDVI_PT_MASK) + addr % span);
		}
		assert(AMDVI_PD_LEVEL(e) == level - 1);
		root = amdvi_pt_ptr(e & AMDVI_PT_MASK);
	}
	abort();
}

int
main(void)
{
	uint64_t *root, gpa, hole;

	for (int depth = 3; depth <= 6; depth++) {
		root = amdvi_pt_alloc();
		gpa = GB;
		hole = gpa + MB2 + PG;
		assert(amdvi_pt_update(root, depth, gpa, 2 * GB, GB + MB2 + PG,
		    true, true) == 0);
		assert(lookup(root, depth, gpa + GB - 1, 3) == 3 * GB - 1);
		assert(lookup(root, depth, gpa + GB, 2) == 3 * GB);
		assert(lookup(root, depth, gpa + GB + MB2, 1) == 3 * GB + MB2);
		assert(amdvi_pt_update(root, depth, hole, 0, PG, false, true) == 0);
		assert(lookup(root, depth, hole, 0) == UINT64_MAX);
		assert(lookup(root, depth, hole - 1, 1) == hole + GB - 1);
		assert(lookup(root, depth, hole + PG, 1) == hole + GB + PG);
		assert(lookup(root, depth, gpa, 2) == 2 * GB);
		assert(amdvi_pt_update(root, depth, hole, 0, PG * 2, true,
		    true) == EEXIST);
		assert(lookup(root, depth, hole, 0) == UINT64_MAX);
		assert(lookup(root, depth, hole + PG, 1) == hole + GB + PG);
		assert(amdvi_pt_update(root, depth, hole, 0, PG, true, true) == 0);
		assert(lookup(root, depth, hole, 1) == 0);
		assert(amdvi_pt_update(root, depth, 0, 0, 3 * GB, false, true) == 0);
		assert(lookup(root, depth, gpa, 0) == UINT64_MAX);
		assert(lookup(root, depth, gpa + GB, 0) == UINT64_MAX);
		amdvi_free_ptp(root, depth);
		assert(tables == 0);
	}
	root = amdvi_pt_alloc();
	assert(amdvi_pt_update(root, 2, 0, PG, MB2, true, true) == 0);
	assert(lookup(root, 2, 0, 1) == PG);
	assert(amdvi_pt_update(root, 2, MB2, 0, MB2, true, false) == 0);
	assert(lookup(root, 2, MB2, 1) == 0);
	amdvi_free_ptp(root, 2);
	assert(tables == 0);
	puts("AMD-Vi leaf sizes, split, holes, rollback and teardown passed");
	return (0);
}
