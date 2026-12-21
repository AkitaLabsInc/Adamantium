/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _HIBERNATE_TRAMP_H_
#define _HIBERNATE_TRAMP_H_

/* Position-independent trampoline ABI, shared with hibernate_tramp.S. */
#define HT_ROOT		0
#define HT_SAVED_ROOT	8
#define HT_STACK	16
#define HT_SPANS	24
#define HT_NSPANS	32
#define HT_RIP		40
#define HT_RSP		48
#define HT_R12		56
#define HT_NX		64
#define HT_GDTR		72
#define HT_IDTR		82
#define HT_SPAN_TARGET	0
#define HT_SPAN_LOAD	8
#define HT_SPAN_LENGTH	16
#define HT_SPAN_SIZE	32
#define HT_CODE_SEL	8
#define HT_DATA_SEL	16

#ifndef LOCORE
struct hibernate_table_ptr {
	uint16_t limit;
	uint64_t base;
} __packed;

struct hibernate_handoff {
	uint64_t root, saved_root, stack, spans, nspans, rip, rsp, r12, nx;
	struct hibernate_table_ptr gdtr, idtr;
};

extern char hibernate_tramp[], hibernate_tramp_end[], hibernate_tramp_fault[];
#endif
#endif
