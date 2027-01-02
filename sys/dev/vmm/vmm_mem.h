/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2011 NetApp, Inc.
 * All rights reserved.
 */

#ifndef _DEV_VMM_MEM_H_
#define	_DEV_VMM_MEM_H_

/* Maximum number of NUMA domains in a guest. */
#define VM_MAXMEMDOM 8
#define VM_MAXSYSMEM VM_MAXMEMDOM

/*
 * Identifiers for memory segments.
 * Each guest NUMA domain is represented by a single system
 * memory segment from [VM_SYSMEM, VM_MAXSYSMEM).
 * The remaining identifiers can be used to create devmem segments.
 */
enum {
        VM_SYSMEM = 0,
        VM_BOOTROM = VM_MAXSYSMEM,
        VM_FRAMEBUFFER,
        VM_PCIROM,
        VM_IVSHMEM,
        VM_GPU_SCANOUT,
        VM_MEMSEG_END
};

#define	VM_MAX_MEMSEGS	VM_MEMSEG_END
#define	VM_MAX_MEMMAPS	(VM_MAX_MEMSEGS * 2)

#ifdef _KERNEL

#include <sys/types.h>
#include <sys/_sx.h>
#include <sys/tree.h>

struct domainset;
struct thread;
struct vcpu;
struct vm;
struct vm_guest_paging;
struct vm_mem_reclaim;
struct vm_restore_ram;
struct vm_remote_memmap;
struct vm_balloon_state;
struct vm_balloon_stats;
struct vm_object;
struct vmspace;

struct vm_mem_seg {
	size_t	len;
	bool	sysmem;
	struct vm_object *object;
};

struct vm_mem_map {
	vm_paddr_t	gpa;
	size_t		len;
	vm_ooffset_t	segoff;
	int		segid;
	int		prot;
	int		flags;
};

struct vm_user_mapping;
RB_HEAD(vm_user_mappings, vm_user_mapping);

struct vm_mem {
	struct vm_mem_map	mem_maps[VM_MAX_MEMMAPS];
	struct vm_mem_seg	mem_segs[VM_MAX_MEMSEGS];
	struct sx		mem_segs_lock;
	struct vmspace		*mem_vmspace;
	struct vm_user_mappings mem_user_mappings;
	unsigned int		mem_user_count;
	bool			mem_balloon_enabled;
	uint64_t		mem_balloon_target;
	uint64_t		mem_balloon_actual;
	uint64_t		mem_balloon_discarded;
	uint64_t		mem_balloon_resident;
	uint64_t		mem_balloon_capacity;
	uint64_t		mem_balloon_sample;
	sbintime_t		mem_balloon_time;
	uint64_t		mem_guest_total;
	uint64_t		mem_guest_available;
	uint64_t		mem_guest_free;
	uint64_t		mem_guest_swap_out;
	uint64_t		mem_guest_oom_kills;
	uint64_t		mem_guest_alloc_stalls;
};

int	vm_mem_init(struct vm_mem *mem, vm_offset_t lo, vm_offset_t hi);
void	vm_mem_cleanup(struct vm *vm);
void	vm_mem_destroy(struct vm *vm);

struct vmspace *vm_vmspace(struct vm *vm);

/*
 * APIs that modify the guest memory map require all vcpus to be frozen.
 */
void vm_slock_memsegs(struct vm *vm);
void vm_xlock_memsegs(struct vm *vm);
void vm_unlock_memsegs(struct vm *vm);
void vm_assert_memseg_locked(struct vm *vm);
void vm_assert_memseg_xlocked(struct vm *vm);
int vm_mmap_memseg(struct vm *vm, vm_paddr_t gpa, int segid, vm_ooffset_t off,
    size_t len, int prot, int flags);
int vm_munmap_memseg(struct vm *vm, vm_paddr_t gpa, size_t len);
int vm_map_user_mem(struct vm *vm, struct thread *td, vm_paddr_t gpa,
    vm_offset_t addr, size_t len);
int vm_map_remote_mem(struct vm *, struct thread *, const struct vm_remote_memmap *);
int vm_unmap_user_mem(struct vm *vm, vm_paddr_t gpa, size_t len);
bool vm_sysmem_range(struct vm *vm, vm_paddr_t gpa, size_t len);
int vm_reclaim_mem(struct vm *vm, struct vm_mem_reclaim *reclaim);
#if defined(__amd64__) && defined(BHYVE_SNAPSHOT)
int vm_restore_mem(struct vm *vm, const struct vm_restore_ram *req);
#endif
int vm_balloon_ctl(struct vm *vm, struct vm_balloon_state *state);
int vm_balloon_stats(struct vm *vm, struct vm_balloon_stats *stats);
int vm_alloc_memseg(struct vm *vm, int ident, size_t len, bool sysmem,
    struct domainset *obj_domainset);
void vm_free_memseg(struct vm *vm, int ident);

/*
 * APIs that inspect the guest memory map require only a *single* vcpu to
 * be frozen. This acts like a read lock on the guest memory map since any
 * modification requires *all* vcpus to be frozen.
 */
int vm_mmap_getnext(struct vm *vm, vm_paddr_t *gpa, int *segid,
    vm_ooffset_t *segoff, size_t *len, int *prot, int *flags);
bool vm_memseg_sysmem(struct vm *vm, int ident);
int vm_get_memseg(struct vm *vm, int ident, size_t *len, bool *sysmem,
    struct vm_object **objptr);
vm_paddr_t vmm_sysmem_maxaddr(struct vm *vm);
void *vm_gpa_hold(struct vcpu *vcpu, vm_paddr_t gpa, size_t len,
    int prot, void **cookie);
void *vm_gpa_hold_global(struct vm *vm, vm_paddr_t gpa, size_t len,
    int prot, void **cookie);
void vm_gpa_release(void *cookie);
bool vm_mem_allocated(struct vcpu *vcpu, vm_paddr_t gpa);

int vm_gla2gpa_nofault(struct vcpu *vcpu, struct vm_guest_paging *paging,
    uint64_t gla, int prot, uint64_t *gpa, int *is_fault);

#endif /* _KERNEL */

#endif /* !_DEV_VMM_MEM_H_ */
