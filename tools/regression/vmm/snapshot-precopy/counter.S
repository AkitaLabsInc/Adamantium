/* SPDX-License-Identifier: BSD-2-Clause */
/*
 * Minimal amd64 bhyve firmware.  Stay in the reset CS mapping near 4 GiB.
 * Publish the live register in low guest RAM.  There is no guest disk,
 * host clock or network dependency.
 */
	.code16
	.org 0xff80
start:
	cli
	xorw	%ax, %ax
	movw	%ax, %ds
	xorl	%ebx, %ebx
1:
	incl	%ebx
	movl	%ebx, 0x8000
	pause
	jmp	1b

	.org 0xfff0
	jmp	start
	.org 0x10000
