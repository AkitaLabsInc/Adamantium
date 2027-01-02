/* SPDX-License-Identifier: BSD-2-Clause */
/* Run with lapic_test.sh to exercise the in-tree LAPIC snapshot code. */
#undef NDEBUG
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "amd64/include/vmm_snapshot.h"
#ifdef __FreeBSD__
#include <sys/time.h>
#else
typedef int64_t sbintime_t;
#include "bintime.inc"
#endif
#include "frequency.inc"

#ifndef PAGE_SIZE
#define	PAGE_SIZE		4096
#endif
#define	KASSERT(c, msg)		assert(c)
#define	panic(...)		abort()
#define	VCPU_CTR2(...)		((void)0)
struct mtx { int unused; };
struct callout { bool active; int starts; sbintime_t delay; };
#include "amd64/vmm/io/vlapic_priv.h"

struct vcpu {
	struct vlapic lapic;
	union {
		struct LAPIC page;
		uint8_t bytes[PAGE_SIZE];
	} regs;
	int pir, saved_pir;
};
struct vm { struct vcpu cpu; };
static struct vm src, dst;
static bool locked, fire_during_copy;
static struct bintime now;

#define	VLAPIC_TIMER_LOCK(v)	do { assert(!locked); locked = true; } while (0)
#define	VLAPIC_TIMER_UNLOCK(v)	do { assert(locked); locked = false; } while (0)
#define	VLAPIC_TIMER_LOCKED(v)	locked
#define	callout_pending(c)	false
#define	callout_active(c)	((c)->active)
#define	callout_deactivate(c)	((c)->active = false)
#define	callout_stop(c)		callout_deactivate(c)
#define	vm_get_maxcpus(vm)	2
#define	vm_vcpu(vm, i)		((i) == 0 ? &(vm)->cpu : NULL)
#define	vm_lapic(cpu)		(&(cpu)->lapic)
#define	vlapic_enabled(v)	((v)->apic_page->svr & APIC_SVR_ENABLE)
#define	vlapic_get_lvt(v, off)	((v)->lvt_last[APIC_LVT_TIMER])

static void
binuptime(struct bintime *bt)
{
	*bt = now;
}

static void
vlapic_callout_reset(struct vlapic *v, sbintime_t delay)
{
	assert(locked && delay > 0);
	v->callout = (struct callout){true, v->callout.starts + 1, delay};
}

static void
snapshot_pir(struct vlapic *v)
{
	assert(locked);
	v->vcpu->saved_pir = v->vcpu->pir;
}

static void
vlapic_fire_timer(struct vlapic *v)
{
	assert(locked);
	if (v->ops.snapshot_pir != NULL)
		v->vcpu->pir++;
	else
		v->apic_page->irr1++;
}

#define	malloc(n, type, flags)	malloc(n)
#define	free(p, type)		free(p)
#include "vlapic.inc"
#undef malloc
#undef free

int
vm_snapshot_buf(void *data, size_t size, struct vm_snapshot_meta *meta)
{
	assert(!locked);
	if (size > meta->buffer.buf_rem)
		return (E2BIG);
	if (meta->op == VM_SNAPSHOT_SAVE) {
		memcpy(meta->buffer.buf, data, size);
		/* Expire after copying the IRR and before copying the CCR. */
		if (size == PAGE_SIZE && fire_during_copy) {
			now = src.cpu.lapic.timer_fire_bt;
			vlapic_callout_handler(&src.cpu.lapic);
			fire_during_copy = false;
		}
	} else
		memcpy(data, meta->buffer.buf, size);
	meta->buffer.buf += size;
	meta->buffer.buf_rem -= size;
	return (0);
}

void
vm_snapshot_buf_err(const char *field, enum vm_snapshot_op op)
{
	assert(op == VM_SNAPSHOT_RESTORE);
}

/* Preserve the legacy field sizes, order and lack of inter-field padding. */
#define	FREQ_OFFSET	(PAGE_SIZE + 4)
#define	TOP_OFFSET	(FREQ_OFFSET + 16 + 17)
#define	CCR_OFFSET	(TOP_OFFSET + 4 + 7 * 4)
#define	COUNT		1000
static uint8_t image[CCR_OFFSET + 4];

static void
init(struct vm *vm, bool posted)
{
	struct vlapic *v = &vm->cpu.lapic;

	memset(vm, 0, sizeof(*vm));
	v->vcpu = &vm->cpu;
	v->apic_page = &vm->cpu.regs.page;
	if (posted)
		v->ops.snapshot_pir = snapshot_pir;
	vlapic_dcr_write_handler(v);
}

static void
start(bool posted)
{
	struct vlapic *v = &src.cpu.lapic;

	init(&src, posted);
	now = (struct bintime){100, 0};
	v->apic_page->svr = APIC_SVR_ENABLE;
	v->apic_page->icr_timer = COUNT;
	v->apic_page->dcr_timer = APIC_TDCR_16;
	vlapic_dcr_write_handler(v);
	vlapic_icrtmr_write_handler(v);
	assert(vlapic_get_ccr(v) == COUNT);
}

static void
save(void)
{
	struct vm_snapshot_meta meta = { .op = VM_SNAPSHOT_SAVE,
	    .buffer = { .buf = image, .buf_rem = sizeof(image) } };

	assert(vlapic_snapshot(&src, &meta) == 0);
	assert(meta.buffer.buf_rem == 0 && !locked && !fire_during_copy);
}

static int
restore(size_t len)
{
	struct vm_snapshot_meta meta = { .op = VM_SNAPSHOT_RESTORE,
	    .buffer = { .buf = image, .buf_rem = len } };

	return (vlapic_snapshot(&dst, &meta));
}

static void
resume(unsigned int remaining)
{
	struct vlapic *v = &dst.cpu.lapic;

	init(&dst, src.cpu.lapic.ops.snapshot_pir != NULL);
	now = (struct bintime){1, 0};
	assert(restore(sizeof(image)) == 0);
	assert(v->restore_ccr == remaining);
	assert(!v->callout.active && v->callout.starts == 0);
	/* The VMCX restore happens later, on a different host uptime. */
	dst.cpu.pir = src.cpu.saved_pir;
	now.sec += 4;
	vlapic_restore_time(&dst);
	vlapic_restore_time(&dst);
	assert(!locked && v->callout.starts == (remaining != 0));
	assert(v->callout.active == (remaining != 0));
	assert(vlapic_get_ccr(v) == remaining);
	if (remaining != 0)
		assert(v->callout.delay == bttosbt(v->timer_freq_bt) * remaining);
}

static void
test_oneshot(bool posted)
{
	struct vlapic *v = &src.cpu.lapic;

	/* Delivered before capture, during copyout, overdue and sub-tick. */
	for (int i = 0; i < 4; i++) {
		start(posted);
		if (i == 0) {
			now = v->timer_fire_bt;
			vlapic_callout_handler(v);
		} else if (i == 1) {
			now.frac += 20 * v->timer_freq_bt.frac;
			fire_during_copy = true;
		} else {
			now = v->timer_fire_bt;
			if (i == 2)
				now.sec++;
			else
				now.frac -= v->timer_freq_bt.frac / 2;
			assert(vlapic_get_ccr(v) == 0);
		}
		save();
		assert(v->callout.active == (i >= 2));
		resume(i == 0 ? 0 : i == 1 ? COUNT - 20 : 1);
		now = dst.cpu.lapic.timer_fire_bt;
		vlapic_callout_handler(&dst.cpu.lapic);
		assert(!dst.cpu.lapic.callout.active);
		assert(dst.cpu.pir == posted);
		assert(dst.cpu.regs.page.irr1 == !posted);
	}
}

static void
test_divisor_change(void)
{
	struct vlapic *v = &src.cpu.lapic;
	const uint32_t count = 1U << 28;

	/* Divide by 16 to divide by 1 produces exactly 2^32 ticks. */
	start(false);
	v->apic_page->icr_timer = count;
	vlapic_icrtmr_write_handler(v);
	v->apic_page->dcr_timer = APIC_TDCR_1;
	vlapic_dcr_write_handler(v);
	assert(vlapic_get_ccr(v) == count);
	save();
	resume(count);

	/* Saturate an excessive count even when it fits in 32 bits. */
	start(false);
	now.frac = (COUNT / 4) * v->timer_freq_bt.frac;
	v->apic_page->dcr_timer = APIC_TDCR_8;
	vlapic_dcr_write_handler(v);
	assert(vlapic_get_ccr(v) == COUNT);
	save();
	resume(COUNT);

	/* The opposite change preserves the shorter remaining count. */
	start(false);
	v->apic_page->dcr_timer = APIC_TDCR_32;
	vlapic_dcr_write_handler(v);
	assert(vlapic_get_ccr(v) == COUNT / 2);
	save();
	resume(COUNT / 2);
}

static void
test_periodic(void)
{
	struct vlapic *v = &dst.cpu.lapic;

	init(&src, false);	/* Unprogrammed reset state. */
	save();
	resume(0);
	src.cpu.regs.page.svr = APIC_SVR_ENABLE;
	src.cpu.lapic.lvt_last[APIC_LVT_TIMER] = APIC_LVTT_TM_PERIODIC;
	save();
	resume(0);	/* Periodic mode with a zero initial count. */
	start(false);
	src.cpu.lapic.lvt_last[APIC_LVT_TIMER] = APIC_LVTT_TM_PERIODIC;
	save();
	memset(image + CCR_OFFSET, 0, 4);	/* Legacy periodic image. */
	resume(COUNT);
	now = v->timer_fire_bt;
	vlapic_callout_handler(v);
	assert(v->callout.active && v->callout.starts == 2);
	assert(vlapic_get_ccr(v) == COUNT);
	start(false);
	src.cpu.regs.page.svr = 0;
	src.cpu.lapic.lvt_last[APIC_LVT_TIMER] = APIC_LVTT_TM_PERIODIC;
	callout_stop(&src.cpu.lapic.callout);
	save();
	resume(0);
	/* Even a nonzero count from a disabled legacy LAPIC stays disarmed. */
	image[CCR_OFFSET] = 1;
	resume(0);
}

static void
test_errors(void)
{
	int32_t n;

	start(false);
	save();
	init(&dst, false);
	assert(restore(sizeof(image) - 1) == E2BIG);
	for (n = -1; n <= ISRVEC_STK_SIZE; n += ISRVEC_STK_SIZE + 1) {
		memcpy(image + TOP_OFFSET, &n, sizeof(n));
		assert(restore(sizeof(image)) == EINVAL);
	}
	save();
	memset(image + FREQ_OFFSET, 0, 16);
	assert(restore(sizeof(image)) == EINVAL);
	save();
	memset(image + CCR_OFFSET, 0xff, 4);
	assert(restore(sizeof(image)) == EINVAL);
	assert(dst.cpu.regs.page.icr_timer == 0 && !locked);
	save();
	resume(COUNT);
	assert(restore(sizeof(image)) == EBUSY && !locked);
}

int
main(void)
{
	test_oneshot(false);
	test_oneshot(true);
	test_divisor_change();
	test_periodic();
	test_errors();
	puts("LAPIC snapshot race tests passed");
	return (0);
}
