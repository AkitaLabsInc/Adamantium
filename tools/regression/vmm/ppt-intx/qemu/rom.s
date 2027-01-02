# SPDX-License-Identifier: BSD-2-Clause
#
# A 64 KiB reset ROM for the nested bhyve guest. No firmware services.
# Enter 32-bit protected mode with code in ROM and a flat data segment.
# Keep IF clear until the IDT, local APIC and I/O APIC are ready.
.code16
.org 0xe000
start:
	cli
	movb $0xff,%al
	outb %al,$0x21
	outb %al,$0xa1
	lgdtl %cs:gdtr
	movl %cr0,%eax
	orl $1,%eax
	movl %eax,%cr0
	ljmpl $8,$pm32

.align 8
gdt:
	.quad 0
	# Pre-set the accessed bits since the GDT is read-only.
	.word 0xffff,0
	.byte 0xff,0x9b,0xcf,0xff
	.word 0xffff,0
	.byte 0x00,0x93,0xcf,0x00
gdtr:
	.word 23
	.long 0xffff0000 + gdt
idtr:
	.word 2047
	.long 0x2000

.code32
pm32:
	movw $16,%ax
	movw %ax,%ds
	movw %ax,%es
	movw %ax,%ss
	movl $0x8000,%esp
	xorl %ebx,%ebx
	# IDT[0x41] is a 32-bit interrupt gate. Route to APIC ID 0.
	movw $irq,0x2208
	movw $8,0x220a
	movl $0x00008e00,0x220c
	lidt %cs:idtr
	movl $0x1ff,0xfee000f0

	# Toggle INTx Disable on guest 0:6.0 and check both transitions.
	movw $0xcf8,%dx
	movl $0x80003004,%eax
	outl %eax,%dx
	movw $0xcfc,%dx
	movw $0x406,%ax
	outw %ax,%dx
	inw %dx,%ax
	testw $0x400,%ax
	jz failed
	movw $6,%ax
	outw %ax,%dx
	inw %dx,%ax
	testw $0x400,%ax
	jnz failed

	# Read BAR0, mask all causes, then clear any stale interrupt.
	movw $0xcf8,%dx
	movl $0x80003010,%eax
	outl %eax,%dx
	movw $0xcfc,%dx
	inl %dx,%eax
	andl $0xfffffff0,%eax
	movl %eax,%esi
	movl $0xffffffff,0xd8(%esi)
	movl 0xc0(%esi),%eax

	# bhyve bootrom mapping of slot 6 INTA is GSI 19. Program the
	# redirection entry high word first, then active-low level 0x41.
	movl $0x37,0xfec00000
	movl $0,0xfec00010
	movl $0x36,0xfec00000
	movl $0xa041,0xfec00010

	# E1000 IMS and ICS use cause bit 2 for Link Status Change.
	# Force the cause in software. No DMA or packet traffic is needed.
	movl $4,0xd0(%esi)
	xorl %edi,%edi
	sti
trigger:
	incl %edi
	movl $4,0xc8(%esi)
wait_irq:
	pause
	cmpl %edi,%ebx
	jb wait_irq
	cmpl $3,%edi
	jb trigger
	movl $0x600d,%ecx
	jmp done
failed:
	movl $0xbad,%ecx
done:
	pause
	jmp done

irq:
	# Clear the ICR before writing the local APIC EOI to request rearm.
	movl 0xc0(%esi),%eax
	testl $4,%eax
	jz 1f
	incl %ebx
1:
	movl $0,0xfee000b0
	iret

.org 65520
.code16
	jmp start
.org 65536
