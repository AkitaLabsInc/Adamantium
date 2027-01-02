/* SPDX-License-Identifier: BSD-2-Clause */
/*
 * Publish the same counter as counter.S, but advance only in IRQ0.
 * Progress requires IRQ delivery, preserved x87, MXCSR and XMM7 state,
 * and the guest's own bytes in the legacy firmware table region.
 */
	.code16
	.org 0xfe00
start:
	cli
	xorw	%ax, %ax
	movw	%ax, %ds
	movw	%ax, %es
	movw	%ax, %ss
	movw	$0x6000, %sp

	/* Real-mode IRET cannot restore the hidden reset CS base. */
	cld
	movw	$(handler-start+0xfe00), %si
	movw	$0x7000, %di
	movw	$(end-handler), %cx
	cs rep movsb
	movw	$0x7000, 0x80
	movw	$0x0000, 0x82
	xorl	%ebx, %ebx

	/* Mark the MP, SMBIOS and ACPI tables only at boot. */
	movw	$0xf000, %ax
	movw	%ax, %es
	movl	$0x6d700001, %es:0
	movl	$0x736d0002, %es:0x1000
	movl	$0x61630003, %es:0x2400

	/* Load non-default register values only before the first interrupt. */
	movl	%cr0, %eax
	andl	$~0x0c, %eax		/* Clear EM and TS. */
	movl	%eax, %cr0
	movl	%cr4, %eax
	orl	$0x200, %eax		/* OSFXSR */
	movl	%eax, %cr4
	fninit
	fld1
	ldmxcsr	(0x7000+rounddown-handler)
	movdqu	(0x7000+sentinel-handler), %xmm7

	/* Set up the PIC pair at vectors 0x20 and 0x28, unmask IRQ0. */
	movb	$0x11, %al
	outb	%al, $0x20
	outb	%al, $0xa0
	movb	$0x20, %al
	outb	%al, $0x21
	movb	$0x28, %al
	outb	%al, $0xa1
	movb	$4, %al
	outb	%al, $0x21
	movb	$2, %al
	outb	%al, $0xa1
	movb	$1, %al
	outb	%al, $0x21
	outb	%al, $0xa1
	movb	$0xff, %al
	outb	%al, $0xa1
	movb	$0xfe, %al
	outb	%al, $0x21

	/* Channel 0, 16-bit rate generator at approximately 100 Hz. */
	movb	$0x34, %al
	outb	%al, $0x43
	movb	$0x9b, %al
	outb	%al, $0x40
	movb	$0x2e, %al
	outb	%al, $0x40
	ljmp	$0, $(0x7000+loop-handler)
handler:
	/* Check ST(0) without popping it and check the SSE rounding mode. */
	fsts	0x7100
	cmpl	$0x3f800000, 0x7100
	jne	eoi
	stmxcsr	0x7100
	cmpl	$0x3f80, 0x7100
	jne	eoi
	/* Compare every byte without ever repairing a lost register. */
	movdqu	(0x7000+sentinel-handler), %xmm0
	pcmpeqb	%xmm7, %xmm0
	pmovmskb %xmm0, %eax
	cmpw	$0xffff, %ax
	jne	eoi
	cmpl	$0x6d700001, %es:0
	jne	eoi
	cmpl	$0x736d0002, %es:0x1000
	jne	eoi
	cmpl	$0x61630003, %es:0x2400
	/* Leave the counter stopped, but keep servicing IRQs for diagnosis. */
	jne	eoi
	incl	%ebx
	movl	%ebx, 0x8000
eoi:
	movb	$0x20, %al
	outb	%al, $0x20
	iret
loop:
	sti
	hlt
	jmp	loop
sentinel:
	.long	0x13579bdf, 0x2468ace0, 0x5aa5c33c, 0xf00dbabe
rounddown:
	.long	0x3f80
end:
	.org 0xfff0
	jmp	start
	.org 0x10000
