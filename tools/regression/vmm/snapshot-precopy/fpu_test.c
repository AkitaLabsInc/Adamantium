/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Check per-vCPU register ordering and legacy reset on a disposable
 * FreeBSD amd64 host. The test VM never executes guest instructions.
 */
#include <sys/param.h>
#include <sys/endian.h>
#include <machine/fpu.h>
#include <machine/specialreg.h>
#include <machine/vmm_snapshot.h>

#include <err.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <vmmapi.h>

#define	CPUS		2
#define	HEADER_SIZE	(sizeof(uint32_t) * 2 + sizeof(uint64_t))
#define	RECORD_SIZE	(sizeof(uint16_t) + sizeof(uint64_t) + sizeof(struct savefpu))

static struct vmctx *ctx;
static uint8_t seed[65536], data[65536], result[65536];

static void
cleanup(void)
{
	vm_destroy(ctx);
}

static size_t
snapshot(uint8_t *buf, size_t len, enum vm_snapshot_op op)
{
	struct vm_snapshot_meta meta = {
		.dev_name = "vm",
		.dev_req = STRUCT_VM,
		.op = op,
		.buffer = { buf, len, buf, len },
	};

	if (vm_snapshot_req(ctx, &meta) != 0)
		err(1, "snapshot op %d", op);
	return (len - meta.buffer.buf_rem);
}

int
main(void)
{
	char name[64];
	struct vcpu *vcpu;
	uint64_t rip, bv, features;
	size_t total, start, off, len;
	bool avx;

	snprintf(name, sizeof(name), "fpuprobe-%d", getpid());
	if (vm_create(name) != 0)
		err(1, "vm_create %s", name);
	ctx = vm_open(name);
	if (ctx == NULL)
		err(1, "vm_open failed, remove test VM %s", name);
	atexit(cleanup);
	if (vm_set_topology(ctx, 1, CPUS, 1, 0) != 0)
		err(1, "vm_set_topology");
	for (int cpu = 0; cpu < CPUS; cpu++) {
		vcpu = vm_vcpu_open(ctx, cpu);
		if (vcpu == NULL ||
		    vm_get_register(vcpu, VM_REG_GUEST_RIP, &rip) != 0)
			err(1, "allocate vCPU %d", cpu);
		vm_vcpu_close(vcpu);
	}

	/* Reset vCPUs have no active extended register arrays. */
	total = snapshot(seed, sizeof(seed), VM_SNAPSHOT_SAVE);
	if (total < HEADER_SIZE + CPUS * RECORD_SIZE)
		errx(1, "missing FPU records");
	start = total - HEADER_SIZE - CPUS * RECORD_SIZE;
	if (le32dec(seed + start) != 1)
		errx(1, "expected FPU layout version 1");
	features = le64dec(seed + start + 2 * sizeof(uint32_t));
	avx = (features & XFEATURE_ENABLED_AVX) != 0;

	/* Leave XCR0 at reset, as a guest can disable previously used AVX. */
	off = start + HEADER_SIZE;
	memcpy(data, seed, off);
	for (int cpu = 0; cpu < CPUS; cpu++) {
		memcpy(data + off, seed + start + HEADER_SIZE +
		    cpu * RECORD_SIZE, RECORD_SIZE);
		if (le16dec(data + off) != cpu)
			errx(1, "wrong vCPU order");
		off += sizeof(uint16_t);
		bv = XFEATURE_ENABLED_X87 | XFEATURE_ENABLED_SSE;
		if (avx)
			bv |= XFEATURE_ENABLED_AVX;
		le64enc(data + off, bv);
		off += sizeof(bv);
		memset(data + off + offsetof(struct savefpu, sv_xmm),
		    0x51 + cpu, sizeof(((struct savefpu *)0)->sv_xmm));
		off += sizeof(struct savefpu);
		if (avx) {
			len = sizeof(((struct savefpu_xstate *)0)->sx_ymm);
			le32enc(data + off, len);
			off += sizeof(uint32_t);
			memset(data + off, 0x71 + cpu, len);
			off += len;
		}
	}

	/* Compare only the FPU section. The TSC in the prefix advances. */
	if (snapshot(data, off, VM_SNAPSHOT_RESTORE) != off ||
	    snapshot(result, sizeof(result), VM_SNAPSHOT_SAVE) != off ||
	    memcmp(data + start, result + start, off - start) != 0)
		errx(1, "registers changed");
	if (snapshot(seed, start, VM_SNAPSHOT_RESTORE) != start ||
	    snapshot(result, sizeof(result), VM_SNAPSHOT_SAVE) != total ||
	    memcmp(seed + start, result + start, total - start) != 0)
		errx(1, "legacy FPU reset differs");
	printf("FPUPROBE PASS cpus=%d avx=%d legacy=%zu full=%zu\n",
	    CPUS, avx, start, off);
	return (0);
}
