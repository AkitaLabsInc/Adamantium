/* SPDX-License-Identifier: BSD-2-Clause */
/* Compile with timer_test.sh to exercise the in-tree amd64 virtual PIT. */
#undef NDEBUG
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include "amd64/include/vmm_snapshot.h"
#include "dev/ic/i8253reg.h"
#ifdef __FreeBSD__
#include <sys/time.h>
#else
typedef int64_t sbintime_t;
#include "bintime.inc"
#endif

#define	BHYVE_SNAPSHOT
#define	TIMER_CNTR0	TIMER_REG_CNTR0
#define	TIMER_CNTR2	TIMER_REG_CNTR2
#define	TIMER_MODE	TIMER_REG_MODE
#define	C_ABSOLUTE	1
#define	tc_precexp	4
#define	KASSERT(c, msg)	assert(c)
#define	VM_CTR0(...)	((void)0)
#define	VM_CTR1(...)	((void)0)
#ifndef nitems
#define	nitems(a)	(sizeof(a) / sizeof((a)[0]))
#endif

struct vm { struct vatpit *pit; int pic, apic; };
struct mtx { int unused; };
struct callout {
	bool active;
	int starts;
	sbintime_t deadline;
	void (*fire)(void *);
	void *arg;
};
static bool locked;
static struct bintime now;
#define	mtx_lock_spin(m)	do { assert(!locked); locked = true; } while (0)
#define	mtx_unlock_spin(m)	do { assert(locked); locked = false; } while (0)
#define	vm_atpit(vm)		((vm)->pit)
#define	vatpic_pulse_irq(vm, n)	((vm)->pic++)
#define	vioapic_pulse_irq(vm, n) ((vm)->apic++)
#define	callout_pending(c)	false
#define	callout_active(c)	((c)->active)
#define	callout_deactivate(c)	((c)->active = false)

static void
binuptime(struct bintime *bt)
{
	*bt = now;
}

static void
callout_reset_sbt(struct callout *c, sbintime_t deadline, sbintime_t precision,
    void (*fire)(void *), void *arg, int flags)
{
	assert(locked && flags == C_ABSOLUTE);
	*c = (struct callout){true, c->starts + 1, deadline, fire, arg};
}

int
vm_snapshot_buf(void *data, size_t size, struct vm_snapshot_meta *meta)
{
	assert(!locked);
	if (size > meta->buffer.buf_rem)
		return (ENOSPC);
	if (meta->op == VM_SNAPSHOT_SAVE)
		memcpy(meta->buffer.buf, data, size);
	else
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

#include "vatpit.inc"

/* The original amd64 image had two frequency words and three 52-byte channels. */
#define	LEGACY	(16 + 3 * 52)
#define	COUNT	0x4321
static uint8_t image[512];
static struct vatpit src, dst;
static struct vm machine;
static uint64_t tick;

static void
init(struct vatpit *pit)
{
	*pit = (struct vatpit){ .vm = &machine, .freq_bt.frac = tick };
	machine = (struct vm){ .pit = pit };
	for (int i = 0; i < 3; i++)
		pit->channel[i].callout_arg = (struct vatpit_callout_arg){pit, i};
}

static uint32_t
port(bool read, int number, uint32_t value)
{
	assert(vatpit_handler(&machine, read, number, 1, &value) == 0);
	return (value);
}

static void
start(int mode, int elapsed)
{
	init(&src);
	/* Cross a second boundary between loading the count and saving it. */
	now = (struct bintime){700, 0 - 10 * tick};
	port(false, TIMER_MODE, TIMER_16BIT | mode);
	port(false, TIMER_CNTR0, COUNT & 0xff);
	port(false, TIMER_CNTR0, COUNT >> 8);
	bintime_add(&now, &(struct bintime){0, elapsed * tick});
}

static size_t
save(void)
{
	struct vm_snapshot_meta meta = { .op = VM_SNAPSHOT_SAVE,
	    .buffer = { .buf = image, .buf_rem = sizeof(image) } };
	assert(vatpit_snapshot(&src, &meta) == 0);
	return (sizeof(image) - meta.buffer.buf_rem);
}

static int
restore(size_t len)
{
	struct vm_snapshot_meta meta = { .op = VM_SNAPSHOT_RESTORE,
	    .buffer = { .buf = image, .buf_rem = len } };
	return (vatpit_snapshot(&dst, &meta));
}

static void
resume(size_t len)
{
	init(&dst);
	now = (struct bintime){2, 0};
	assert(restore(len) == 0 && dst.restore_pending);
	assert(!dst.channel[0].callout.active);
	now.sec = 3;	/* Time spent loading the remaining devices is excluded. */
	vatpit_restore_time(&dst);
	assert(!dst.restore_pending && !locked);
	assert(dst.channel[0].callout_arg.vatpit == &dst);
}

static void
test_oneshot(void)
{
	struct channel *c = &dst.channel[0];
	struct callout *co = &c->callout;
	struct bintime due;

	for (int elapsed = 37; elapsed <= COUNT + 37; elapsed += COUNT) {
		start(TIMER_INTTC, elapsed);
		resume(save());
		assert(vatpit_delta_ticks(&dst, c) == (unsigned)elapsed);
		due = now;
		if (elapsed < COUNT)
			due.frac = (COUNT - elapsed) * tick;
		assert(co->active && co->starts == 1 && co->deadline == bttosbt(due));
		assert(co->arg == &c->callout_arg);
		now = due;
		co->fire(co->arg);
		assert(machine.pic == 1 && machine.apic == 1 && !co->active);
		now.sec++;
		vatpit_restore_time(&dst);
		assert(co->starts == 1 && !co->active);
		assert(vatpit_delta_ticks(&dst, c) >= PIT_8254_FREQ);
	}

	start(TIMER_INTTC, COUNT + 1);
	src.channel[0].callout.fire(src.channel[0].callout.arg);
	resume(save());
	assert(co->starts == 0 && vatpit_get_out(&dst, 0));
	start(TIMER_SWSTROBE, 12);
	src.channel[0].callout.active = false;
	resume(save());
	assert(co->starts == 0);
}

static void
test_latches(void)
{
	uint64_t elapsed;

	start(TIMER_RATEGEN, 42);
	/* Consume the low byte before saving. The next read must return the MSB. */
	port(false, TIMER_MODE, TIMER_SEL0 | TIMER_LATCH);
	assert(port(true, TIMER_CNTR0, 0) == ((COUNT - 42) & 0xff));
	src.channel[1].initial = 0x5678;
	src.channel[1].now_bt = now;
	port(false, TIMER_MODE, TIMER_SEL_READBACK | TIMER_RB_CTR_1);
	port(false, TIMER_CNTR2, 0x34);
	src.channel[2].frbyte = 1;
	/* Channel 2 has been running longer than the new host's uptime. */
	src.channel[2].now_bt.sec = 1;
	elapsed = vatpit_delta_ticks(&src, &src.channel[2]);
	resume(save());
	assert(vatpit_delta_ticks(&dst, &dst.channel[2]) == elapsed);
	assert(port(true, TIMER_CNTR0, 0) == ((COUNT - 42) >> 8));
	assert(dst.channel[0].olbyte == 0);
	assert(port(true, TIMER_REG_CNTR1, 0) == src.channel[1].status);
	assert(port(true, TIMER_REG_CNTR1, 0) == 0x78);
	assert(port(true, TIMER_REG_CNTR1, 0) == 0x56);
	assert(dst.channel[2].frbyte == 1);
	port(false, TIMER_CNTR2, 0x12);
	assert(dst.channel[2].initial == 0x1234);
}

static void
test_legacy(void)
{
	for (int mode = TIMER_RATEGEN; mode <= TIMER_SQWAVE; mode += 2) {
		start(mode, 42);
		assert(save() > LEGACY);
		resume(LEGACY);
		assert(vatpit_delta_ticks(&dst, &dst.channel[0]) == 0);
		assert(dst.channel[0].callout.deadline ==
		    bttosbt(((struct bintime){now.sec, COUNT * tick})));
	}
	start(TIMER_INTTC, 42);
	assert(save() > LEGACY);
	resume(LEGACY);
	assert(dst.channel[0].callout.starts == 0);
}

static void
test_invalid(void)
{
	size_t len;

	start(TIMER_INTTC, 37);
	len = save();
	init(&dst);
	dst.channel[0].initial = 99;
	for (size_t i = 0; i < len; i++) {
		if (i != LEGACY)
			assert(restore(i) != 0);
	}
	dst.channel[0].callout.active = true;
	assert(restore(len) == EBUSY);
	dst.channel[0].callout.active = false;
	image[LEGACY] = 0xff;
	assert(restore(len) == EINVAL);
	src.channel[2].olbyte = 3;
	assert(restore(save()) == EINVAL);
	src.channel[2].olbyte = 0;
	src.channel[1].crbyte = -1;
	assert(restore(save()) == EINVAL);
	src.channel[1].crbyte = 0;
	src.channel[0].frbyte = 2;
	assert(restore(save()) == EINVAL);
	src.channel[0].frbyte = 0;
	src.channel[0].callout_bt.sec++;
	assert(restore(save()) == EINVAL);
	src.channel[0].callout_bt.sec--;
	src.channel[2].now_bt.sec = now.sec + 1;
	assert(restore(save()) == EINVAL);
	assert(dst.channel[0].initial == 99 && !dst.restore_pending && !locked);
}

int
main(void)
{
	tick = ((UINT64_C(1) << 63) / PIT_8254_FREQ) << 1;
	test_oneshot();
	test_latches();
	test_legacy();
	test_invalid();
	puts("PIT snapshot rebasing, one-shots, latches and legacy restore passed");
	return (0);
}
