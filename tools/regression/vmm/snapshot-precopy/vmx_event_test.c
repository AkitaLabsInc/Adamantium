/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "vmcs.h"

#define	IDT_NMI		2
#define	CTASSERT(x)	_Static_assert((x), #x)
#define	mallocarray(n, sz, type, flags)	calloc((n), (sz))
#define	free(p, type)	free(p)
enum { VM_SNAPSHOT_SAVE, VM_SNAPSHOT_RESTORE };
struct vm_snapshot_meta {
	int op;
	struct { uint8_t *buf; size_t buf_rem; } buffer;
};
struct vlapic { int id; };
struct pir_desc { uint64_t pir[4], pending, unused[3]; };
struct vlapic_vtx {
	struct vlapic apic;
	struct pir_desc *pir_desc;
	uint8_t saved_pir[sizeof(struct pir_desc)];
	bool saved_pir_valid;
};
struct vmcs { uint64_t info, error, length, status; };
struct vcpu {
	struct vmx_vcpu *cookie;
	int vcpuid, nmi_pending, extint_pending, exception_pending, exc_vector;
	uint64_t exitintinfo;
};
struct vm { struct vcpu *cpus[4]; };
struct vmx { struct vm *vm; };
struct vmx_vcpu {
	struct vmx *vmx;
	struct vmcs *vmcs;
	int vcpuid;
	struct { uint64_t nextrip; } state;
};
#define	vm_get_maxcpus(vm)	4
#define	vm_vcpu(vm, i)		((vm)->cpus[i])
static bool virtual_interrupt_delivery;

static int
vm_snapshot_buf(void *buf, size_t len, struct vm_snapshot_meta *meta)
{
	if (len > meta->buffer.buf_rem)
		return (E2BIG);
	if (meta->op == VM_SNAPSHOT_SAVE)
		memcpy(meta->buffer.buf, buf, len);
	else
		memcpy(buf, meta->buffer.buf, len);
	meta->buffer.buf += len;
	meta->buffer.buf_rem -= len;
	return (0);
}

static uint64_t *
field(struct vmcs *vmcs, int reg)
{
	switch ((unsigned int)reg) {
	case VMCS_IDENT(VMCS_ENTRY_INTR_INFO):
		return (&vmcs->info);
	case VMCS_IDENT(VMCS_ENTRY_EXCEPTION_ERROR):
		return (&vmcs->error);
	case VMCS_IDENT(VMCS_ENTRY_INST_LENGTH):
		return (&vmcs->length);
	case VMCS_IDENT(VMCS_GUEST_INTR_STATUS):
		assert(virtual_interrupt_delivery);
		return (&vmcs->status);
	default:
		abort();
	}
}

#define	vmcs_getreg(v, run, reg, dst)	(*(dst) = *field((v), (reg)), 0)
#define	vmcs_setreg(v, run, reg, src)	(*field((v), (reg)) = (src), 0)
#include "events.inc"

struct image {
	uint64_t tag;
	struct vmx_entry_event cpu[2];
};

static int
snapshot(struct vm *vm, struct image *image, size_t len, int op)
{
	struct vm_snapshot_meta meta = { op, { (uint8_t *)image, len } };
	int error;

	/* The trailer is written only after the last populated slot. */
	assert(vmx_snapshot_events(vm->cpus[0]->cookie, &meta) == 0);
	assert(meta.buffer.buf_rem == len);
	error = vmx_snapshot_events(vm->cpus[2]->cookie, &meta);
	assert(error != 0 || meta.buffer.buf_rem == 0);
	return (error);
}

int
main(void)
{
	struct pir_desc pir = { 0 }, saved;
	struct vlapic_vtx vtx = { .pir_desc = &pir };
	struct vm vm = { 0 };
	struct vmx vmx = { &vm };
	struct vmcs a = { .info = VMCS_INTR_VALID | 0x51, .status = 0x5170 };
	struct vmcs b = { .info = VMCS_INTR_VALID | VMCS_INTR_T_HWEXCEPTION |
	    VMCS_INTR_DEL_ERRCODE | 14, .error = 5 };
	struct vmx_vcpu va = { &vmx, &a, 0, { 0x1234 } };
	struct vmx_vcpu vb = { &vmx, &b, 2, { 0x5678 } };
	struct vcpu ca = { .cookie = &va, .vcpuid = 0, .nmi_pending = 1 };
	struct vcpu cb = { .cookie = &vb, .vcpuid = 2, .extint_pending = 1 };
	struct image img;

	vmx_snapshot_pir(&vtx.apic);
	memcpy(&saved, vtx.saved_pir, sizeof(saved));
	assert(vtx.saved_pir_valid && saved.pending == 0);
	for (int i = 0; i < 4; i++) {
		pir.pir[i] = 0x20;
		vmx_snapshot_pir(&vtx.apic);
		assert(pir.pending == 0);
		pir.pir[i] = 0;
		memcpy(&saved, vtx.saved_pir, sizeof(saved));
		assert(saved.pir[i] == 0x20 && saved.pending == 1);
	}

	vm.cpus[0] = &ca;
	vm.cpus[2] = &cb;
	virtual_interrupt_delivery = true;
	assert(snapshot(&vm, &img, sizeof(img), VM_SNAPSHOT_SAVE) == 0);
	a = b = (struct vmcs){ 0 };
	ca.nmi_pending = cb.extint_pending = 0;
	va.state.nextrip = 0;
	assert(snapshot(&vm, &img, 0, VM_SNAPSHOT_RESTORE) == 0);
	assert(snapshot(&vm, &img, sizeof(img) - 1, VM_SNAPSHOT_RESTORE) == EINVAL);
	img.tag++;
	assert(snapshot(&vm, &img, sizeof(img), VM_SNAPSHOT_RESTORE) == EINVAL);
	img.tag--;
	img.cpu[1].id = 0;
	assert(snapshot(&vm, &img, sizeof(img), VM_SNAPSHOT_RESTORE) == EINVAL);
	img.cpu[1].id = 2;
	img.cpu[1].info |= 1 << 16;
	assert(snapshot(&vm, &img, sizeof(img), VM_SNAPSHOT_RESTORE) == EINVAL);
	img.cpu[1].info &= ~(1 << 16);
	virtual_interrupt_delivery = false;
	assert(snapshot(&vm, &img, sizeof(img), VM_SNAPSHOT_RESTORE) == ENOTSUP);
	assert(a.info == 0 && !ca.nmi_pending);
	virtual_interrupt_delivery = true;
	assert(snapshot(&vm, &img, sizeof(img), VM_SNAPSHOT_RESTORE) == 0);
	assert(a.info == (VMCS_INTR_VALID | 0x51) && a.status == 0x5170);
	assert(b.info == img.cpu[1].info && b.error == 5);
	assert(ca.nmi_pending && cb.extint_pending && va.state.nextrip == 0x1234);

	/* A stale invalid event must not be replayed on a non-APICv host. */
	virtual_interrupt_delivery = false;
	a.info = 0x51;
	ca.exception_pending = 1;
	ca.exc_vector = 3;
	a.length = 1;
	assert(snapshot(&vm, &img, sizeof(img), VM_SNAPSHOT_SAVE) == 0);
	assert(img.cpu[0].info == 0 && img.cpu[0].status == 0);
	ca.exception_pending = 0;
	a.length = 0;
	assert(snapshot(&vm, &img, sizeof(img), VM_SNAPSHOT_RESTORE) == 0);
	assert(ca.exception_pending && a.length == 1 && a.info == 0);
	puts("VMX entry events, APICv, sparse vCPUs and legacy format passed");
	return (0);
}
