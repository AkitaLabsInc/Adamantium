/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/param.h>
#include <sys/cpuset.h>
#include <sys/mman.h>
#include <machine/vmm.h>
#include <machine/vmm_dev.h>
#include <machine/specialreg.h>

#include <err.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <vmmapi.h>

#define RAM_SIZE 0x4000
#define BLOB_GPA 0x8000
#define CODE_GPA 0x1000

static struct vmctx *ctx;

static void
cleanup(void)
{
	if (ctx != NULL)
		vm_destroy(ctx);
}

static void
check(bool condition, const char *operation)
{
	if (!condition)
		err(1, "%s", operation);
}

int
main(int argc, char **argv)
{
	/* 32-bit protected-mode: mov ax,[0x8000]; mov [0x8002],ax; hlt */
	const uint8_t code[] = { 0x66, 0xa1, 0x00, 0x80, 0x00, 0x00,
	    0x66, 0xa3, 0x02, 0x80, 0x00, 0x00, 0xf4 };
	char name[64];
	struct vm_exit exitinfo;
	cpuset_t cpus;
	struct vm_run run = { .cpuset = &cpus, .cpusetsize = sizeof(cpus),
	    .vm_exit = &exitinfo };
	struct vcpu *vcpu;
	uint16_t *shared, *alias, *private;
	void *ram;
	int fd, pagesize = getpagesize();
	bool mapping_only = argc == 2 && strcmp(argv[1], "--mapping-only") == 0;
	bool cpu_only = argc == 2 && strcmp(argv[1], "--cpu-only") == 0;

	if (argc > 2 || (argc == 2 && !mapping_only && !cpu_only))
		errx(1, "usage: usermem [--mapping-only|--cpu-only]");

	snprintf(name, sizeof(name), "usermem-regression-%d", getpid());
	ctx = vm_openf(name, VMMAPI_OPEN_CREATE | VMMAPI_OPEN_CREATE_DESTROY_ON_CLOSE);
	check(ctx != NULL, "create VM");
	atexit(cleanup);
	check(vm_setup_memory(ctx, RAM_SIZE, VM_MMAP_ALL) == 0, "allocate guest RAM");
	ram = vm_map_gpa(ctx, CODE_GPA, sizeof(code));
	check(ram != NULL, "map guest code");
	memcpy(ram, code, sizeof(code));
	if (cpu_only) {
		*(uint8_t *)ram = 0xf4;
		goto run_cpu;
	}
	fd = shm_open(SHM_ANON, O_RDWR, 0600);
	check(fd >= 0 && ftruncate(fd, pagesize) == 0, "create shared buffer");
	shared = mmap(NULL, pagesize, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	alias = mmap(NULL, pagesize, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	private = mmap(NULL, pagesize, PROT_READ | PROT_WRITE, MAP_PRIVATE, fd, 0);
	check(shared != MAP_FAILED && alias != MAP_FAILED && private != MAP_FAILED,
	    "map host buffers");
	check(vm_map_user_mem(ctx, BLOB_GPA, private, pagesize) == -1,
	    "reject private mapping");
	check(vm_map_user_mem(ctx, 0, shared, pagesize) == -1, "reject guest RAM overlap");
	check(vm_map_user_mem(ctx, BLOB_GPA + 1, shared, pagesize) == -1,
	    "reject unaligned GPA");
	check(vm_map_user_mem(ctx, BLOB_GPA, shared, pagesize) == 0, "import shared buffer");
	check(vm_map_user_mem(ctx, BLOB_GPA, alias, pagesize) == -1,
	    "reject duplicate guest mapping");
	check(vm_unmap_user_mem(ctx, BLOB_GPA, pagesize * 2) == -1,
	    "reject partial or excessive unmap");
	check(vm_unmap_user_mem(ctx, 0, pagesize) == -1, "protect guest RAM");
	check(vm_map_gpa(ctx, BLOB_GPA, pagesize) == NULL, "exclude mapping from RAM access");
	check(vm_unmap_user_mem(ctx, BLOB_GPA, pagesize) == 0, "unmap guest resource");
	check(vm_unmap_user_mem(ctx, BLOB_GPA, pagesize) == -1, "reject repeated unmap");
	/* Exercise more mappings than the fixed RAM/devmem segment table allows. */
	for (int i = 0; i < 80; i++)
		check(vm_map_user_mem(ctx, BLOB_GPA + (uint64_t)i * pagesize,
		    shared, pagesize) == 0, "map sparse device pages");
	for (int i = 79; i > 0; i--)
		check(vm_unmap_user_mem(ctx, BLOB_GPA + (uint64_t)i * pagesize,
		    pagesize) == 0, "unmap sparse device pages");
	check(munmap(shared, pagesize) == 0 && close(fd) == 0, "release exporting mapping");
	alias[0] = 0x5aa5;
	puts("shared host memory mapping, overlap rejection and sparse unmap passed");
	fflush(stdout);
	if (mapping_only)
		goto done;

run_cpu:
	vcpu = vm_vcpu_open(ctx, 0);
	check(vcpu != NULL, "open vCPU");
	check(vm_set_capability(vcpu, VM_CAP_UNRESTRICTED_GUEST, 1) == 0,
	    "enable unrestricted guest");
	check(vm_set_capability(vcpu, VM_CAP_HALT_EXIT, 1) == 0, "enable halt exit");
	check(vcpu_reset(vcpu) == 0, "reset vCPU");
	check(vm_set_register(vcpu, VM_REG_GUEST_CR0, CR0_PE | CR0_NE) == 0 &&
	    vm_set_desc(vcpu, VM_REG_GUEST_CS, 0, UINT32_MAX, 0xc09b) == 0 &&
	    vm_set_register(vcpu, VM_REG_GUEST_CS, 8) == 0 &&
	    vm_set_register(vcpu, VM_REG_GUEST_RIP, CODE_GPA) == 0, "set guest entry point");
	const int data_regs[] = { VM_REG_GUEST_DS, VM_REG_GUEST_ES, VM_REG_GUEST_SS,
	    VM_REG_GUEST_FS, VM_REG_GUEST_GS };
	for (unsigned int i = 0; i < nitems(data_regs); i++)
		check(vm_set_desc(vcpu, data_regs[i], 0, UINT32_MAX, 0xc093) == 0 &&
		    vm_set_register(vcpu, data_regs[i], 16) == 0, "set protected-mode data segment");
	check(vm_activate_cpu(vcpu) == 0, "activate vCPU");
	check(vm_run(vcpu, &run) == 0, "run guest");
	check(exitinfo.exitcode == VM_EXITCODE_HLT, "guest reached halt");
	if (cpu_only) {
		vm_vcpu_close(vcpu);
		goto done;
	}
	check(alias[1] == 0x5aa5, "guest CPU write visible through host alias");
	check(vm_unmap_user_mem(ctx, BLOB_GPA, pagesize) == 0, "unmap guest resource");
	check(vm_unmap_user_mem(ctx, BLOB_GPA, pagesize) == -1, "reject repeated unmap");
	check(vm_map_user_mem(ctx, BLOB_GPA, alias, pagesize) == 0, "remap guest resource");
	vm_vcpu_close(vcpu);
done:
	/* VM destruction must also release outstanding device mappings. */
	cleanup();
	ctx = NULL;
	if (!cpu_only) {
		munmap(alias, pagesize);
		munmap(private, pagesize);
	}
	puts(cpu_only ? "guest CPU execution passed" : mapping_only ? "VM mapping cleanup passed" :
	    "guest CPU read/write and VM cleanup passed");
	return (0);
}
