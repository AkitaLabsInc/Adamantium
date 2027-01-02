/* SPDX-License-Identifier: BSD-2-Clause */
/*
 * The host signals at 0x9000 after the seed. Dirty 16 MiB across a
 * bitmap boundary exactly once, then keep changing just the counter.
 */
	.code16
	.org 0xfe00
start:
	cli
	lgdtl	%cs:(gdtr-start+0xfe00)
	movl	%cr0, %eax
	orl	$1, %eax
	movl	%eax, %cr0
	ljmpl	$8, $(run-start+0xfe00)

	.balign 8
gdt:
	.quad	0
	/* Code in the reset ROM, flat data. Pre-set both accessed bits. */
	.word	0xffff, 0
	.byte	0xff, 0x9b, 0xcf, 0xff
	.word	0xffff, 0
	.byte	0, 0x93, 0xcf, 0
gdtr:
	.word	23
	.long	0xfffffe00 + (gdt-start)

	.code32
run:
	movw	$16, %ax
	movw	%ax, %ds
	movw	%ax, %es
	movw	%ax, %ss
	cld
	xorl	%ebx, %ebx
	movl	$1, 0x9000
loop:
	incl	%ebx
	movl	%ebx, 0x8000
	pause
	cmpl	$2, 0x9000
	jne	loop

	/* A deterministic stream of distinct words for the transfer test. */
	movl	$0x800000, %edi
	movl	$0x400000, %ecx
	movl	$0xabcde123, %eax
1:
	stosl
	addl	$0x9e3779b9, %eax
	decl	%ecx
	jnz	1b
	movl	$3, 0x9000
	jmp	loop

	.org 0xfff0
	jmp	start
	.org 0x10000
