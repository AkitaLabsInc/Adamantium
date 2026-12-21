/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * The copied trampoline, private stack, tables and staged data occupy the
 * physical pages excluded from the hibernation image. No firmware calls or
 * references to the loader's original memory are permitted here.
 */
#define LOCORE
#include "hibernate_tramp.h"

	.text
	.p2align 4
	.globl hibernate_tramp, hibernate_tramp_end, hibernate_tramp_fault
hibernate_tramp:
	cli
	cld
	movq	%rdi,%rbx
	movq	HT_STACK(%rbx),%rsp

	/* Discard firmware translations, including global translations. */
	movq	HT_ROOT(%rbx),%rax
	movq	%rax,%cr3
	movq	%cr4,%rax
	andq	$~0x20080,%rax		/* PCIDE and PGE */
	movq	%rax,%cr4

	lgdt	HT_GDTR(%rbx)
	pushq	$HT_CODE_SEL
	leaq	.Lsegments(%rip),%rax
	pushq	%rax
	lretq
.Lsegments:
	movl	$HT_DATA_SEL,%eax
	movw	%ax,%ss
	movw	%ax,%ds
	movw	%ax,%es
	lidt	HT_IDTR(%rbx)

	cmpq	$0,HT_NX(%rbx)
	je	.Lcopy
	movl	$0xc0000080,%ecx	/* EFER */
	rdmsr
	orl	$0x800,%eax		/* NXE */
	wrmsr
.Lcopy:
	movq	HT_SPANS(%rbx),%r12
	movq	HT_NSPANS(%rbx),%r13
	testq	%r13,%r13
	jz	.Lkernel
.Lspan:
	movq	HT_SPAN_TARGET(%r12),%rdi
	movq	HT_SPAN_LOAD(%r12),%rsi
	cmpq	%rsi,%rdi
	je	.Lnext
	movq	HT_SPAN_LENGTH(%r12),%rcx
	shrq	$3,%rcx
	rep movsq
.Lnext:
	addq	$HT_SPAN_SIZE,%r12
	decq	%r13
	jnz	.Lspan

.Lkernel:
	/*
	 * Preserve the temporary lower-half identity map through the transfer
	 * into the restored kernel's upper-half virtual address space. The
	 * kernel resume entry restores the original CR3 and remaining CPU state.
	 */
	movq	HT_SAVED_ROOT(%rbx),%rsi
	movq	HT_ROOT(%rbx),%rdi
	addq	$2048,%rsi
	addq	$2048,%rdi
	movl	$256,%ecx
	rep movsq
	movq	HT_ROOT(%rbx),%rax
	movq	%rax,%cr3
	movq	HT_RIP(%rbx),%rax
	movq	HT_RSP(%rbx),%rsp
	movq	HT_R12(%rbx),%r12
	jmp	*%rax

hibernate_tramp_fault:
	cli
.Lhalt:
	hlt
	jmp	.Lhalt
hibernate_tramp_end:
