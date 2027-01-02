/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Round-trip pending VM-entry events on a disposable FreeBSD/VMX host.
 * The two vCPUs never execute guest instructions.
 */

#include <sys/param.h>
#include <sys/endian.h>
#include <machine/vmm_snapshot.h>

#include <err.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <vmmapi.h>

#include "../../../../sys/amd64/vmm/intel/vmcs.h"

#define	CPUS		2
#define	RECORD		48
#define	TRAILER		(8 + CPUS * RECORD)

static struct vmctx *ctx;
static uint8_t image[65536], result[65536];

static void
cleanup(void)
{
	vm_destroy(ctx);
}

static size_t
snapshot(uint8_t *data, size_t len, enum vm_snapshot_op op, bool reject)
{
	struct vm_snapshot_meta meta = {
		.dev_name = "vmcx",
		.dev_req = STRUCT_VMCX,
		.op = op,
		.buffer = { data, len, data, len },
	};
	int rc;

	rc = vm_snapshot_req(ctx, &meta);
	if (reject) {
		if (rc == 0 || errno != EINVAL)
			errx(1, "expected EINVAL for malformed VMX snapshot");
	} else if (rc != 0)
		err(1, "snapshot op %d", op);
	return (len - meta.buffer.buf_rem);
}

static void
check_field(struct vcpu *cpu, int field, uint64_t expected)
{
	uint64_t value;

	if (vm_get_register(cpu, VMCS_IDENT(field), &value) != 0)
		err(1, "read VMCS field %#x", field);
	if (value != expected)
		errx(1, "VMCS field %#x differs: %#jx != %#jx", field,
		    (uintmax_t)value, (uintmax_t)expected);
}

int
main(void)
{
	char name[64];
	struct vcpu *cpu[CPUS];
	const uint32_t irq = VMCS_INTR_VALID | VMCS_INTR_T_HWINTR | 0x51;
	const uint32_t bp = VMCS_INTR_VALID | VMCS_INTR_T_SWEXCEPTION | 3;
	uint64_t rip;
	uint8_t *first, *second;
	size_t total, prefix;

	snprintf(name, sizeof(name), "vmxevents-%d", getpid());
	if (vm_create(name) != 0)
		err(1, "vm_create %s", name);
	ctx = vm_open(name);
	if (ctx == NULL)
		err(1, "vm_open failed, remove test VM %s", name);
	atexit(cleanup);
	if (vm_set_topology(ctx, 1, CPUS, 1, 0) != 0)
		err(1, "vm_set_topology");
	for (int i = 0; i < CPUS; i++) {
		cpu[i] = vm_vcpu_open(ctx, i);
		if (cpu[i] == NULL ||
		    vm_get_register(cpu[i], VM_REG_GUEST_RIP, &rip) != 0)
			err(1, "allocate vCPU %d", i);
	}

	total = snapshot(image, sizeof(image), VM_SNAPSHOT_SAVE, false);
	if (total <= TRAILER || memcmp(image + total - TRAILER, "VMXEVT1", 8))
		errx(1, "missing VMX event trailer");
	prefix = total - TRAILER;
	first = image + prefix + 8;
	second = first + RECORD;
	if (snapshot(image, prefix, VM_SNAPSHOT_RESTORE, false) != prefix)
		errx(1, "legacy record length differs");

	le64enc(first, irq);
	le64enc(second, bp);
	le64enc(second + 16, 16);
	snapshot(image, total, VM_SNAPSHOT_RESTORE, true);
	check_field(cpu[0], VMCS_ENTRY_INTR_INFO, 0);
	le64enc(second + 16, 1);
	snapshot(image, total - 1, VM_SNAPSHOT_RESTORE, true);
	snapshot(image, total, VM_SNAPSHOT_RESTORE, false);
	check_field(cpu[0], VMCS_ENTRY_INTR_INFO, irq);
	check_field(cpu[1], VMCS_ENTRY_INTR_INFO, bp);
	check_field(cpu[1], VMCS_ENTRY_INST_LENGTH, 1);
	if (snapshot(result, sizeof(result), VM_SNAPSHOT_SAVE, false) != total ||
	    memcmp(result + prefix, image + prefix, TRAILER) != 0)
		errx(1, "VMX event trailer changed");
	for (int i = 0; i < CPUS; i++)
		vm_vcpu_close(cpu[i]);
	printf("VMXEVENT PASS cpus=%d legacy=%zu full=%zu vid=%u\n",
	    CPUS, prefix, total, first[44]);
	return (0);
}
