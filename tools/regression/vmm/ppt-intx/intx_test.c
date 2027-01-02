/* SPDX-License-Identifier: BSD-2-Clause */
/* Invoke with ./run.sh to test the in-tree PPT and I/O APIC code. */
#undef NDEBUG
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <strings.h>

#include "sys/queue.h"
#include "dev/pci/pcireg.h"
#include "x86/include/apicreg.h"

#define	GSI	19
#define	VECTOR	0x42
#define	FILTER_STRAY	0
#define	FILTER_HANDLED	1
#define	RF_ACTIVE	1
#define	RF_SHAREABLE	2
#define	SYS_RES_IRQ	1
#define	INTR_TYPE_NET	1
#define	INTR_MPSAFE	2
#define	MTX_SPIN	1
#define	atomic_add_64(ptr, n)	((void)(*(ptr) += (n)))
#define	KASSERT(test, msg)	assert(test)
#define	VIOAPIC_CTR1(...)	((void)0)
#define	VIOAPIC_CTR2(...)	((void)0)
#define	VIOAPIC_CTR3(...)	((void)0)
#ifndef __unused
#define	__unused	__attribute__((unused))
#endif

struct task {
	void (*run)(void *, int);
	void *arg;
	bool queued;
};
struct mtx {
	bool initialized, held;
};
struct resource {
	bool allocated;
};
struct device {
	struct resource irq;
	uint16_t command, status;
	int pin;
	bool absent, stuck_mask, fail_intr;
	bool fail_teardown, fail_release;
	int (*filter)(void *);
	void *arg;
};
typedef struct device *device_t;
typedef uint64_t vm_paddr_t;

#include "types.inc"

struct vm {
	struct vioapic apic;
	int deliveries;
};
static struct vm guest;
static struct pptdev ppt[2];
static struct device dev[2];
static bool ppt_locked;
static int queued;

#define	PPT_LOCK()	do { assert(!ppt_locked); ppt_locked = true; } while (0)
#define	PPT_UNLOCK()	do { assert(ppt_locked); ppt_locked = false; } while (0)
#define	mtx_init(m, n, t, f)	((m)->initialized = true)
#define	mtx_owned(m)	((m)->held)
#define	mtx_destroy(m)	do { assert(!(m)->held); (m)->initialized = false; } while (0)

static void
mtx_lock_spin(struct mtx *m)
{
	/* The I/O APIC is always innermost. */
	assert(m->initialized && !m->held && !guest.apic.mtx.held);
	m->held = true;
}

static void
mtx_unlock_spin(struct mtx *m)
{
	assert(m->held);
	m->held = false;
}

#define	TASK_INIT(t, priority, fn, arg)	(*(t) = (struct task){fn, arg, false})
#define	taskqueue_fast	1

static void
taskqueue_enqueue(int queue, struct task *task)
{
	assert(queue == taskqueue_fast && guest.apic.mtx.held);
	assert(task->run && !task->queued);
	task->queued = true;
	queued++;
}

static void
taskqueue_drain(int queue, struct task *task)
{
	assert(queue == taskqueue_fast && !guest.apic.mtx.held);
	if (task->queued) {
		task->queued = false;
		queued--;
		task->run(task->arg, 1);
	}
}

static int
ppt_find(struct vm *vm, int bus, int slot, int func, struct pptdev **result)
{
	assert(ppt_locked && bus == 0 && slot == 1 && func >= 0 && func < 2);
	if (vm != ppt[func].vm)
		return (EBUSY);
	*result = &ppt[func];
	return (0);
}

static int
pci_find_cap(device_t d, int cap, int *offset)
{
	assert(d != NULL && cap == PCIY_EXPRESS);
	*offset = 64;
	return (0);
}

static uint32_t
pci_read_config(device_t d, int reg, int bytes)
{
	if (reg == PCIR_INTPIN && bytes == 1)
		return (d->pin);
	assert(reg == PCIR_COMMAND && (bytes == 2 || bytes == 4));
	if (d->absent)
		return (UINT32_MAX);
	return (d->command | (bytes == 4 ? (uint32_t)d->status << 16 : 0));
}

static void
pci_write_config(device_t d, int reg, uint32_t data, int bytes)
{
	/* Never acknowledge write-one-to-clear PCI status bits. */
	assert(!d->absent && reg == PCIR_COMMAND && bytes == 2);
	assert((data & ~PCIM_CMD_INTxDIS) == PCIM_CMD_BUSMASTEREN);
	if (!d->stuck_mask)
		d->command = data;
}

static struct resource *
bus_alloc_resource_any(device_t d, int type, int *rid, int flags)
{
	assert(type == SYS_RES_IRQ && *rid == 0 && flags == (RF_ACTIVE | RF_SHAREABLE));
	assert(!d->irq.allocated && (d->command & PCIM_CMD_INTxDIS));
	d->irq.allocated = true;
	return (&d->irq);
}

static int
bus_setup_intr(device_t d, struct resource *irq, int flags, int (*filter)(void *),
    void *handler, void *arg, void **cookie)
{
	assert(irq == &d->irq && irq->allocated && !d->filter);
	assert(flags == (INTR_TYPE_NET | INTR_MPSAFE) && handler == NULL);
	if (d->fail_intr)
		return (EIO);
	d->filter = filter;
	d->arg = arg;
	/* pci_setup_intr() unmasks RID 0. An asserted pin can fire immediately. */
	if (!d->stuck_mask) {
		d->command &= ~PCIM_CMD_INTxDIS;
		if (d->status & PCIM_STATUS_INTxSTATE)
			assert(d->filter(d->arg) == FILTER_HANDLED);
	}
	*cookie = d;
	return (0);
}

static int
bus_teardown_intr(device_t d, struct resource *irq, void *cookie)
{
	assert(cookie == d && irq == &d->irq && d->filter);
	assert(d->command & PCIM_CMD_INTxDIS);
	/* Simulate a final in-flight filter before teardown returns. */
	assert(d->filter(d->arg) == FILTER_STRAY);
	if (d->fail_teardown)
		return (EBUSY);
	d->filter = NULL;
	d->arg = NULL;
	return (0);
}

static int
bus_release_resource(device_t d, struct resource *irq)
{
	assert(irq == &d->irq);
	assert(!d->filter && irq->allocated && (d->command & PCIM_CMD_INTxDIS));
	assert(!ppt[d - dev].intx.active && !ppt[d - dev].intx.rearm.queued);
	assert(ppt[d - dev].intx.lock.initialized);
	if (d->fail_release)
		return (EBUSY);
	irq->allocated = false;
	return (0);
}

#define	vm_ioapic(vm)	(&(vm)->apic)
struct vcpu;
typedef int cpuset_t;
#define	vm_active_cpus(vm)	0
#define	vm_smp_rendezvous(cpu, mask, fn, arg)	((void)(cpu), (void)(mask))

static void
vlapic_deliver_intr(struct vm *vm, bool level, int dest, bool phys,
    int delmode, int vector)
{
	assert(vm == &guest && vm->apic.mtx.held && level && vector == VECTOR);
	assert(dest == 0 && phys && delmode == IOART_DELFIXED);
	vm->deliveries++;
}

#include "helpers.inc"

static int
route(int function, int gsi)
{
	return (ppt_setup_intx(&guest, 0, 1, function, gsi));
}

static int
fire(int function)
{
	return (dev[function].filter(dev[function].arg));
}

static void
rearm(int function)
{
	assert(ppt[function].intx.rearm.queued);
	taskqueue_drain(taskqueue_fast, &ppt[function].intx.rearm);
	assert(!(dev[function].command & PCIM_CMD_INTxDIS));
}

static void
configure(uint32_t low)
{
	VIOAPIC_LOCK(&guest.apic);
	vioapic_write(&guest.apic, NULL, IOAPIC_REDTBL + GSI * 2, low);
	VIOAPIC_UNLOCK(&guest.apic);
}

static void
test_setup(void)
{
	assert(route(0, 15) == EINVAL && route(0, REDIR_ENTRIES) == EINVAL);
	ppt[0].msi.num_msgs = 1;
	assert(route(0, GSI) == EBUSY);
	ppt[0].msi.num_msgs = 0;
	ppt[0].msix.num_msgs = 1;
	assert(route(0, GSI) == EBUSY);
	ppt[0].msix.num_msgs = 0;
	dev[0].pin = 0;
	assert(route(0, GSI) == ENOTSUP);
	dev[0].pin = 1;
	dev[0].stuck_mask = true;
	/* Reject both an unmaskable pin and a permanently masked pin. */
	assert(route(0, GSI) == ENOTSUP);
	dev[0].command |= PCIM_CMD_INTxDIS;
	assert(route(0, GSI) == ENOTSUP && !dev[0].irq.allocated);
	assert(!dev[0].filter && !ppt[0].intx.active);
	dev[0].stuck_mask = false;
	dev[0].fail_intr = true;
	assert(route(0, GSI) == EIO && !dev[0].irq.allocated);
	dev[0].fail_intr = false;
	assert(route(0, GSI) == 0);
	dev[0].fail_teardown = true;
	assert(route(0, -1) == EBUSY && dev[0].filter);
	assert(ppt[0].intx.lock.initialized && fire(0) == FILTER_STRAY);
	assert(route(0, GSI) == EBUSY);
	dev[0].fail_teardown = false;
	dev[0].fail_release = true;
	assert(route(0, -1) == EBUSY && !dev[0].filter);
	assert(ppt[0].intx.lock.initialized && dev[0].irq.allocated);
	dev[0].fail_release = false;
	assert(route(0, -1) == 0 && !dev[0].irq.allocated);
	assert(route(0, GSI) == 0 && route(0, GSI) == EBUSY);
	assert(route(1, GSI) == 0);
}

static void
test_shared(void)
{
	/* Two functions share a host IRQ and a guest GSI. */
	dev[0].status = PCIM_STATUS_INTxSTATE;
	dev[0].absent = true;
	assert(fire(0) == FILTER_STRAY);
	dev[0].absent = false;
	dev[0].command |= PCIM_CMD_INTxDIS;
	assert(fire(0) == FILTER_STRAY);
	dev[0].command &= ~PCIM_CMD_INTxDIS;
	assert(fire(1) == FILTER_STRAY && guest.deliveries == 0);
	assert(fire(0) == FILTER_HANDLED && fire(0) == FILTER_STRAY);
	assert(ppt[0].intx_interrupts == 1 && ppt[1].intx_interrupts == 0);
	assert(dev[0].command & PCIM_CMD_INTxDIS);
	dev[1].status = PCIM_STATUS_INTxSTATE;
	assert(fire(1) == FILTER_HANDLED && guest.deliveries == 1);
	assert(guest.apic.rtbl[GSI].acnt == 2);
	vioapic_process_eoi(&guest, VECTOR + 1);
	assert(queued == 0 && guest.apic.rtbl[GSI].acnt == 2);
	vioapic_process_eoi(&guest, VECTOR);
	assert(queued == 2 && guest.apic.rtbl[GSI].acnt == 0);
	assert(fire(0) == FILTER_STRAY);
	dev[1].status = 0;
	rearm(1);
	rearm(0);
	assert(ppt[0].intx_rearms == 1 && ppt[1].intx_rearms == 1);
	/* Function 0 is still asserting when its mask clears. */
	assert(fire(1) == FILTER_STRAY && fire(0) == FILTER_HANDLED);
	assert(guest.deliveries == 2 && guest.apic.rtbl[GSI].acnt == 1);
	/* Changing trigger mode also clears remote IRR. */
	configure(VECTOR | IOART_INTMSET);
	assert(queued == 1 && guest.apic.rtbl[GSI].acnt == 0);
	rearm(0);
	configure(VECTOR | IOART_TRGRLVL);
}

static void
test_emulated_source(void)
{
	int before = guest.deliveries;

	/* A masked redirection entry retains the pending physical source. */
	configure(VECTOR | IOART_TRGRLVL | IOART_INTMSET);
	assert(fire(0) == FILTER_HANDLED && guest.deliveries == before);
	vioapic_process_eoi(&guest, VECTOR);
	assert(guest.apic.rtbl[GSI].acnt == 1 && queued == 0);
	configure(VECTOR | IOART_TRGRLVL);
	assert(guest.deliveries == before + 1);

	/* An emulated device sharing this GSI stays asserted across EOI. */
	VIOAPIC_LOCK(&guest.apic);
	vioapic_set_pinstate(&guest.apic, GSI, true);
	VIOAPIC_UNLOCK(&guest.apic);
	vioapic_process_eoi(&guest, VECTOR);
	assert(guest.deliveries == before + 2);
	assert(guest.apic.rtbl[GSI].acnt == 1 && queued == 1);
	VIOAPIC_LOCK(&guest.apic);
	vioapic_set_pinstate(&guest.apic, GSI, false);
	VIOAPIC_UNLOCK(&guest.apic);
	vioapic_process_eoi(&guest, VECTOR);
	assert(guest.apic.rtbl[GSI].acnt == 0 && queued == 1);
	rearm(0);
}

static void
test_cancel(void)
{
	assert(fire(0) == FILTER_HANDLED);
	dev[1].status = PCIM_STATUS_INTxSTATE;
	assert(fire(1) == FILTER_HANDLED);
	/* Remove just one source while the shared EOI is outstanding. */
	assert(route(0, -1) == 0 && guest.apic.rtbl[GSI].acnt == 1);
	assert(!dev[0].irq.allocated && !dev[0].filter);
	vioapic_process_eoi(&guest, VECTOR);
	assert(queued == 1 && guest.apic.rtbl[GSI].acnt == 0);
	/* The other device is removed while its rearm task is queued. */
	assert(route(1, -1) == 0 && queued == 0);
	assert(ppt[1].intx_interrupts == 2 && ppt[1].intx_rearms == 1);
	assert(!dev[1].irq.allocated && !dev[1].filter);
	assert(SLIST_EMPTY(&guest.apic.rtbl[GSI].pending));
	vioapic_process_eoi(&guest, VECTOR);
	assert(queued == 0 && guest.apic.rtbl[GSI].acnt == 0);
	/* An interrupt during bus_setup_intr() legitimately masks the pin. */
	assert(route(1, -1) == 0 && route(1, GSI) == 0);
	assert(ppt[1].intx.pending && ppt[1].intx_interrupts == 3);
	assert(fire(1) == FILTER_STRAY && route(1, -1) == 0);
	vioapic_process_eoi(&guest, VECTOR);
	assert(queued == 0 && guest.apic.rtbl[GSI].acnt == 0);
}

int
main(void)
{
	guest.apic.vm = &guest;
	guest.apic.mtx.initialized = true;
	for (int i = 0; i < 2; i++) {
		ppt[i].vm = &guest;
		ppt[i].dev = &dev[i];
		dev[i].pin = 1;
		dev[i].command = PCIM_CMD_BUSMASTEREN;
	}
	configure(VECTOR | IOART_TRGRLVL);
	test_setup();
	test_shared();
	test_emulated_source();
	test_cancel();
	assert(!ppt_locked && !guest.apic.mtx.held);
	puts("PPT INTx setup, filtering, shared GSI, EOI, rearm and teardown passed");
	return (0);
}
