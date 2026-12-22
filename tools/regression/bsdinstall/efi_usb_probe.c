/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * A standalone x86-64 EFI application for the QEMU USB boot regression.
 * Emit a marker on the test-only debug port before returning to firmware.
 */
unsigned long long
efi_main(void *handle, void *system_table)
{
	const char *tag;

	(void)handle;
	(void)system_table;
	for (tag = "EFI probe started\n"; *tag != '\0'; tag++)
		__asm__ volatile("outb %0,%1" : : "a"(*tag), "d"((unsigned short)0x402));
	return (0);
}
