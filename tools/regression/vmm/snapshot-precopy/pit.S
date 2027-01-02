/* SPDX-License-Identifier: BSD-2-Clause */
/*
 * Publish the same counter as counter.S, but advance only in IRQ0.
 * A guest that loses the PIT or the pending PIC notification on restore
 * remains halted and the test fails.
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
	incl	%ebx
	movl	%ebx, 0x8000
	movb	$0x20, %al
	outb	%al, $0x20
	iret
loop:
	sti
	hlt
	jmp	loop
end:
	.org 0xfff0
	jmp	start
	.org 0x10000
