/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Natural AMD-Vi page sizes (AMD publication 48882, section 2.2.3).
 * A zero Next Level denotes a leaf even above the bottom table.  Do not
 * confuse such an HPA with a pointer to another page table.  The driver
 * never creates variable-size (Next Level 7) or skipped-level entries.
 */
#ifndef _AMDVI_PT_H_
#define _AMDVI_PT_H_

#define	AMDVI_PT_PRESENT	(1ULL << 0)
#define	AMDVI_PT_RW		(3ULL << 61)
#define	AMDVI_PT_MASK		0xffffffffff000UL
#define	AMDVI_PD_LEVEL_SHIFT	9
#define	AMDVI_PD_LEVEL(e)	(((e) >> AMDVI_PD_LEVEL_SHIFT) & 7)
#define	AMDVI_PT_FLAGS		(AMDVI_PT_PRESENT | AMDVI_PT_RW)

static inline uint64_t
amdvi_span(int level)
{
	return (1ULL << (PAGE_SHIFT + 9 * (level - 1)));
}

/*
 * The caller serializes changes and invalidates the IOTLB after unmapping.
 * Tables remain allocated until the domain has been detached.  In
 * particular, never coalesce over a live table when refilling a hole.
 */
static uint64_t
amdvi_pt_step(uint64_t *pt, int level, uint64_t gpa, uint64_t hpa,
    uint64_t remaining, bool create, bool large)
{
	uint64_t *entry, *child, span, offset, old, step;
	int i;

	for (; level > 0; level--) {
		span = amdvi_span(level);
		offset = gpa & (span - 1);
		entry = &pt[(gpa / span) & 511];
		old = *entry;
		if ((old & AMDVI_PT_PRESENT) == 0) {
			if (!create)
				return (MIN(remaining, span - offset));
			if (level == 1 || (large && level <= 3 && offset == 0 &&
			    remaining >= span && (hpa & (span - 1)) == 0)) {
				amdvi_pt_store(entry, hpa | AMDVI_PT_FLAGS);
				return (span);
			}
			child = amdvi_pt_alloc();
		} else if (AMDVI_PD_LEVEL(old) == 0) {
			if (create)
				return (0);
			if (offset == 0 && remaining >= span) {
				amdvi_pt_store(entry, 0);
				return (span);
			}
			/* Split before a partial unmap, preserving both neighbors. */
			if (level == 1)
				return (0);
			child = amdvi_pt_alloc();
			step = amdvi_span(level - 1);
			for (i = 0; i < 512; i++)
				child[i] = old + i * step;
		} else {
			if (AMDVI_PD_LEVEL(old) != (unsigned int)(level - 1))
				return (0);
			pt = amdvi_pt_ptr(old & AMDVI_PT_MASK);
			continue;
		}
		/* Publish only after the whole child is initialized. */
		amdvi_pt_store(entry, amdvi_pt_phys(child) | AMDVI_PT_FLAGS |
		    ((uint64_t)(level - 1) << AMDVI_PD_LEVEL_SHIFT));
		pt = child;
	}
	return (0);
}

static int
amdvi_pt_update(uint64_t *root, int level, uint64_t gpa, uint64_t hpa,
    uint64_t size, bool create, bool large)
{
	uint64_t done, len;

	for (done = 0; done < size; done += len) {
		len = amdvi_pt_step(root, level, gpa + done, hpa + done,
		    size - done, create, large);
		if (len == 0) {
			if (!create)
				return (EIO);
			/* Never remove the pre-existing entry at the collision. */
			if (done != 0 && amdvi_pt_update(root, level, gpa, 0,
			    done, false, false) != 0)
				return (EIO);
			return (EEXIST);
		}
	}
	return (0);
}

static void
amdvi_free_ptp(uint64_t *pt, int level)
{
	int i;

	if (level > 1) {
		for (i = 0; i < 512; i++) {
			if ((pt[i] & AMDVI_PT_PRESENT) != 0 &&
			    AMDVI_PD_LEVEL(pt[i]) == (unsigned int)(level - 1))
				amdvi_free_ptp(amdvi_pt_ptr(pt[i] & AMDVI_PT_MASK),
				    level - 1);
		}
	}
	amdvi_pt_free(pt);
}
#endif
