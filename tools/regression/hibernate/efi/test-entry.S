/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Synthetic saved continuation for the EFI resume regression.
 */
	.text
	.globl _start
_start:
	movabs	$0xffffffff80202000,%rax
	cmpq	%rax,%r12
	jne	.Lfail
	movabs	$0x1234fefebad0abcd,%rax
	cmpq	%rax,(%r12)
	jne	.Lfail
	movabs	$0xffffffff80201ff0,%rax
	cmpq	%rax,%rsp
	jne	.Lfail
	/* The restored kernel stack must be writable. */
	movabs	$0x55aa05af123400ff,%rax
	movq	%rax,-8(%rsp)
	cmpq	%rax,-8(%rsp)
	jne	.Lfail
	leaq	.Lok(%rip),%rsi
	movl	$0x10,%ebx
	jmp	.Lprint
.Lfail:
	leaq	.Lbad(%rip),%rsi
	movl	$0x11,%ebx
.Lprint:
	lodsb
	testb	%al,%al
	jz	.Ldone
	movb	%al,%cl
.Lwait:
	movw	$0x3fd,%dx
	inb	%dx,%al
	testb	$0x20,%al
	jz	.Lwait
	movb	%cl,%al
	movw	$0x3f8,%dx
	outb	%al,%dx
	jmp	.Lprint
.Ldone:
	movw	$0xf4,%dx
	movl	%ebx,%eax
	outl	%eax,%dx
	cli
	hlt
.Lok:	.asciz "RESUMED_OK\n"
.Lbad:	.asciz "RESUME_BAD\n"
	.section .note.GNU-stack,"",%progbits
