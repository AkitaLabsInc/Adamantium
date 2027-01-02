/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2011 NetApp, Inc.
 * All rights reserved.
 */

#ifdef __amd64__
#include "opt_bhyve_snapshot.h"
#endif

#include <sys/param.h>
#include <sys/caprights.h>
#include <sys/file.h>
#include <sys/kernel.h>
#include <sys/lock.h>
#include <sys/malloc.h>
#include <sys/mutex.h>
#include <sys/proc.h>
#include <sys/procdesc.h>
#include <sys/ptrace.h>
#include <sys/rwlock.h>
#include <sys/sx.h>
#include <sys/systm.h>
#include <sys/uio.h>

#include <machine/vmm.h>

#include <vm/vm.h>
#include <vm/vm_param.h>
#include <vm/vm_extern.h>
#include <vm/pmap.h>
#include <vm/vm_map.h>
#include <vm/vm_object.h>
#include <vm/vm_page.h>
#include <vm/vm_pager.h>
#include <vm/vm_radix.h>

#include <dev/vmm/vmm_dev.h>
#include <dev/vmm/vmm_mem.h>
#include <dev/vmm/vmm_vm.h>

static void vm_free_memmap(struct vm *vm, int ident);

#define VM_MAX_USER_MAPPINGS 4096

struct vm_user_mapping {
	RB_ENTRY(vm_user_mapping) link;
	vm_paddr_t gpa;
	size_t len;
};

static MALLOC_DEFINE(M_VMM_USERMAP, "vmm usermap", "VMM shared host mappings");

static int
vm_user_mapping_cmp(struct vm_user_mapping *a, struct vm_user_mapping *b)
{
	return ((a->gpa > b->gpa) - (a->gpa < b->gpa));
}

RB_GENERATE_STATIC(vm_user_mappings, vm_user_mapping, link, vm_user_mapping_cmp);

int
vm_mem_init(struct vm_mem *mem, vm_offset_t lo, vm_offset_t hi)
{
	mem->mem_vmspace = vmmops_vmspace_alloc(lo, hi);
	if (mem->mem_vmspace == NULL)
		return (ENOMEM);
	sx_init(&mem->mem_segs_lock, "vm_mem_segs");
	RB_INIT(&mem->mem_user_mappings);
	mem->mem_user_count = 0;
	return (0);
}

static bool
sysmem_mapping(struct vm_mem *mem, int idx)
{
	if (mem->mem_maps[idx].len != 0 &&
	    mem->mem_segs[mem->mem_maps[idx].segid].sysmem)
		return (true);
	else
		return (false);
}

bool
vm_memseg_sysmem(struct vm *vm, int ident)
{
	struct vm_mem *mem;

	mem = vm_mem(vm);
	vm_assert_memseg_locked(vm);

	if (ident < 0 || ident >= VM_MAX_MEMSEGS)
		return (false);

	return (mem->mem_segs[ident].sysmem);
}

static struct vm_mem_map *
vm_sysmem_mapping(struct vm_mem *mem, vm_paddr_t gpa)
{
	struct vm_mem_map *map;
	int i;

	for (i = 0; i < VM_MAX_MEMMAPS; i++) {
		map = &mem->mem_maps[i];
		if (sysmem_mapping(mem, i) && gpa >= map->gpa &&
		    gpa - map->gpa < map->len)
			return (map);
	}
	return (NULL);
}

static bool
vm_valid_page_range(vm_paddr_t gpa, size_t len)
{
	return (len != 0 && ((gpa | len) & PAGE_MASK) == 0 &&
	    gpa <= UINT64_MAX - len);
}

/* A range may cross NUMA domain boundaries, but never MMIO or a hole. */
bool
vm_sysmem_range(struct vm *vm, vm_paddr_t gpa, size_t len)
{
	struct vm_mem_map *map;
	vm_paddr_t end;

	vm_assert_memseg_locked(vm);
	if (!vm_valid_page_range(gpa, len))
		return (false);
	end = gpa + len;
	while (gpa < end) {
		map = vm_sysmem_mapping(vm_mem(vm), gpa);
		if (map == NULL)
			return (false);
		gpa = map->gpa + map->len;
	}
	return (true);
}

static bool
vm_mem_reclaimable(struct vm *vm)
{
	struct vm_mem *mem = vm_mem(vm);
	int i;

	vm_assert_memseg_locked(vm);
#ifdef __amd64__
	/* PPT assignment and removal take the exclusive memory-map lock. */
	if (vm->iommu != NULL)
		return (false);
#endif
	for (i = 0; i < VM_MAX_MEMMAPS; i++) {
		if (sysmem_mapping(mem, i) &&
		    (mem->mem_maps[i].flags & VM_MEMMAP_F_WIRED) != 0)
			return (false);
	}
	return (true);
}

#if defined(__amd64__) && defined(BHYVE_SNAPSHOT)
/*
 * Copy a data run directly into the backing object while bhyve holds
 * the guest paused. This avoids faulting the destination into bhyve's
 * address space. Keep the segment lock across the copy so the mapping,
 * its permissions and the exclusion of passthrough cannot change.
 *
 * An error can leave a prefix written. The caller must restore the
 * entire run again or abandon the restore before releasing the vCPUs.
 */
int
vm_restore_mem(struct vm *vm, const struct vm_restore_ram *req)
{
	struct vm_mem *mem;
	struct vm_mem_map *map;
	struct vm_mem_seg *seg;
	struct iovec iov;
	struct uio uio;
	vm_object_t obj;
	vm_ooffset_t delta;
	int error;

	vm_assert_memseg_locked(vm);
	if (req->len > VM_RESTORE_RAM_MAX ||
	    !vm_valid_page_range(req->gpa, req->len))
		return (EINVAL);
	if (req->src == 0 || !vm_map_range_valid(&curproc->p_vmspace->vm_map,
	    req->src, req->src + req->len))
		return (EFAULT);
	if (!vm_mem_reclaimable(vm))
		return (EBUSY);
	mem = vm_mem(vm);
	map = vm_sysmem_mapping(mem, req->gpa);
	if (map == NULL)
		return (EINVAL);
	delta = req->gpa - map->gpa;
	if (req->len > map->len - delta)
		return (EINVAL);
	if ((map->prot & VM_PROT_WRITE) == 0)
		return (EACCES);

	/* vm_mmap_memseg() bounds the complete mapping within the segment. */
	seg = &mem->mem_segs[map->segid];
	if (seg->len > OFF_MAX)
		return (EOVERFLOW);
	obj = seg->object;
	VM_OBJECT_RLOCK(obj);
	if (obj->type != OBJT_SWAP || obj->backing_object != NULL ||
	    (obj->flags & (OBJ_DEAD | OBJ_UNMANAGED | OBJ_FICTITIOUS)) != 0) {
		VM_OBJECT_RUNLOCK(obj);
		return (EINVAL);
	}
	VM_OBJECT_RUNLOCK(obj);

	iov.iov_base = (void *)(uintptr_t)req->src;
	iov.iov_len = req->len;
	uio.uio_iov = &iov;
	uio.uio_iovcnt = 1;
	uio.uio_offset = map->segoff + delta;
	uio.uio_resid = req->len;
	uio.uio_segflg = UIO_USERSPACE;
	uio.uio_rw = UIO_WRITE;
	uio.uio_td = curthread;
	error = uiomove_object(obj, seg->len, &uio);
	if (error != 0)
		return (error);
	return (uio.uio_resid == 0 ? 0 : EIO);
}
#endif

/*
 * Reclaim only pages the guest has reported unused. Busy or temporarily wired
 * pages are skipped, including pages held by an emulated device for I/O.
 * Removing all managed mappings before freeing the page prevents a stale
 * guest or userspace translation from accessing subsequently allocated RAM.
 */
static void
vm_reclaim_object(vm_object_t object, vm_pindex_t start, vm_pindex_t end,
    struct vm_mem_reclaim *reclaim)
{
	vm_page_t page;
	vm_pindex_t index, run;

	VM_OBJECT_WLOCK(object);
	if (object->backing_object != NULL ||
	    (object->flags & (OBJ_DEAD | OBJ_UNMANAGED | OBJ_FICTITIOUS)) != 0) {
		VM_OBJECT_WUNLOCK(object);
		return;
	}
	/*
	 * Most zero runs during RAM restore have never been faulted in.
	 * One lookup covers such a range while the object remains locked.
	 * Nonresident pages can still have swap backing to discard.
	 */
	page = vm_radix_lookup_ge(&object->rtree, start);
	if (page == NULL || page->pindex >= end) {
		vm_pager_freespace(object, start, end - start);
		reclaim->discarded += (end - start) * PAGE_SIZE;
		VM_OBJECT_WUNLOCK(object);
		return;
	}
	run = start;
	for (index = start; index < end; index++) {
		page = vm_page_lookup(object, index);
		if (page != NULL) {
			if (!vm_page_tryxbusy(page))
				goto skip;
			if (!vm_page_try_remove_all(page)) {
				vm_page_xunbusy(page);
				goto skip;
			}
			vm_page_free(page);
			reclaim->resident += PAGE_SIZE;
		}
		reclaim->discarded += PAGE_SIZE;
		continue;
skip:
		if (index > run)
			vm_pager_freespace(object, run, index - run);
		run = index + 1;
	}
	if (end > run)
		vm_pager_freespace(object, run, end - run);
	VM_OBJECT_WUNLOCK(object);
}

int
vm_reclaim_mem(struct vm *vm, struct vm_mem_reclaim *reclaim)
{
	struct vm_mem *mem;
	struct vm_mem_map *map;
	vm_paddr_t gpa, end;
	vm_pindex_t first;
	size_t len;

	vm_assert_memseg_locked(vm);
	mem = vm_mem(vm);
	reclaim->discarded = 0;
	reclaim->resident = 0;
	if (reclaim->len > VM_MEM_RECLAIM_MAX ||
	    !vm_valid_page_range(reclaim->gpa, reclaim->len))
		return (EINVAL);
	if (!vm_mem_reclaimable(vm))
		return (EBUSY);
	if (!vm_sysmem_range(vm, reclaim->gpa, reclaim->len))
		return (EINVAL);
	end = reclaim->gpa + reclaim->len;
	for (gpa = reclaim->gpa; gpa < end; gpa += len) {
		map = vm_sysmem_mapping(mem, gpa);
		len = MIN(end - gpa, map->len - (gpa - map->gpa));
		first = OFF_TO_IDX(map->segoff + (gpa - map->gpa));
		vm_reclaim_object(mem->mem_segs[map->segid].object, first,
		    first + atop(len), reclaim);
	}
	if (mem->mem_balloon_enabled) {
		atomic_add_64(&mem->mem_balloon_discarded, reclaim->discarded);
		atomic_add_64(&mem->mem_balloon_resident, reclaim->resident);
	}
	return (0);
}

int
vm_balloon_ctl(struct vm *vm, struct vm_balloon_state *state)
{
	struct vm_mem *mem = vm_mem(vm);
	uint64_t total, amount;
	int i;

	vm_assert_memseg_xlocked(vm);
	if (state->operation != VM_BALLOON_GET) {
		if (state->operation > VM_BALLOON_SET_ACTUAL)
			return (EINVAL);
		if (state->operation == VM_BALLOON_INIT) {
			if (mem->mem_balloon_enabled)
				return (EBUSY);
		} else if (!mem->mem_balloon_enabled)
			return (ENXIO);
		if (!vm_mem_reclaimable(vm))
			return (EBUSY);
		total = 0;
		for (i = 0; i < VM_MAX_MEMMAPS; i++) {
			if (!sysmem_mapping(mem, i))
				continue;
			if (total > UINT64_MAX - mem->mem_maps[i].len)
				return (EOVERFLOW);
			total += mem->mem_maps[i].len;
		}
		amount = state->operation == VM_BALLOON_SET_ACTUAL ?
		    state->actual : state->target;
		if (total == 0 || amount > total || (amount & PAGE_MASK) != 0 ||
		    (amount >> 12) > UINT32_MAX ||
		    (state->operation != VM_BALLOON_SET_ACTUAL && amount == total))
			return (EINVAL);
		if (state->operation == VM_BALLOON_INIT) {
			mem->mem_balloon_enabled = true;
			mem->mem_balloon_capacity = total;
			mem->mem_balloon_actual = 0;
			mem->mem_balloon_discarded = 0;
			mem->mem_balloon_resident = 0;
		}
		if (state->operation == VM_BALLOON_SET_ACTUAL)
			mem->mem_balloon_actual = amount;
		else {
			mem->mem_balloon_target = amount;
			/* Invalidate outstanding policy decisions on manual changes. */
			mem->mem_balloon_sample = 0;
		}
	}
	state->enabled = mem->mem_balloon_enabled;
	state->target = mem->mem_balloon_target;
	state->actual = mem->mem_balloon_actual;
	state->discarded = mem->mem_balloon_discarded;
	state->resident = mem->mem_balloon_resident;
	return (0);
}

int
vm_balloon_stats(struct vm *vm, struct vm_balloon_stats *s)
{
	static uint64_t sequence;
	struct vm_mem *mem = vm_mem(vm);
	struct vm_balloon_state state;
	sbintime_t now;

	vm_assert_memseg_xlocked(vm);
	if (!mem->mem_balloon_enabled)
		return (ENXIO);
	if (s->reserved != 0)
		return (EINVAL);
	now = sbinuptime();
	switch (s->operation) {
	case VM_BALLOON_STATS_CLEAR:
		mem->mem_balloon_sample = 0;
		return (0);
	case VM_BALLOON_STATS_REPORT:
		/* Never interpret a guest value as a host allocation limit. */
		mem->mem_guest_total = s->total;
		mem->mem_guest_available = s->available;
		mem->mem_guest_free = s->free_bytes;
		mem->mem_guest_swap_out = s->swap_out;
		mem->mem_guest_oom_kills = s->oom_kills;
		mem->mem_guest_alloc_stalls = s->alloc_stalls;
		mem->mem_balloon_time = now;
		/* A name can be reused by a different VM between CLI calls. */
		mem->mem_balloon_sample = atomic_fetchadd_64(&sequence, 1) + 1;
		return (0);
	case VM_BALLOON_STATS_GET:
		if (mem->mem_balloon_sample == 0)
			return (ENOENT);
		s->sample = mem->mem_balloon_sample;
		s->age_ms = sbttoms(now - mem->mem_balloon_time);
		s->capacity = mem->mem_balloon_capacity;
		s->actual = mem->mem_balloon_actual;
		s->target = mem->mem_balloon_target;
		s->total = mem->mem_guest_total;
		s->available = mem->mem_guest_available;
		s->free_bytes = mem->mem_guest_free;
		s->swap_out = mem->mem_guest_swap_out;
		s->oom_kills = mem->mem_guest_oom_kills;
		s->alloc_stalls = mem->mem_guest_alloc_stalls;
		return (0);
	case VM_BALLOON_STATS_ADJUST:
		/* Compare and set under the memory lock, including across reset. */
		if (s->sample == 0 || s->sample != mem->mem_balloon_sample ||
		    now - mem->mem_balloon_time >= 10 * SBT_1S)
			return (ESTALE);
		state = (struct vm_balloon_state){
		    .operation = VM_BALLOON_SET_TARGET, .target = s->target };
		return (vm_balloon_ctl(vm, &state));
	default:
		return (EINVAL);
	}
}

void
vm_mem_cleanup(struct vm *vm)
{
	struct vm_mem *mem;
	struct vm_user_mapping *mapping;

	mem = vm_mem(vm);
	mem->mem_balloon_enabled = false;
	mem->mem_balloon_capacity = 0;
	mem->mem_balloon_sample = 0;
	mem->mem_balloon_target = 0;
	mem->mem_balloon_actual = 0;
	mem->mem_balloon_discarded = 0;
	mem->mem_balloon_resident = 0;

	/*
	 * System memory is removed from the guest address space only when
	 * the VM is destroyed. This is because the mapping remains the same
	 * across VM reset.
	 *
	 * Device memory can be relocated by the guest (e.g. using PCI BARs)
	 * so those mappings are removed on a VM reset.
	 */
	for (int i = 0; i < VM_MAX_MEMMAPS; i++) {
		if (!sysmem_mapping(mem, i))
			vm_free_memmap(vm, i);
	}
	while ((mapping = RB_MIN(vm_user_mappings, &mem->mem_user_mappings)) != NULL) {
		if (vm_unmap_user_mem(vm, mapping->gpa, mapping->len) != 0)
			panic("cannot remove VMM shared host mapping");
	}
}

void
vm_mem_destroy(struct vm *vm)
{
	struct vm_mem *mem;

	mem = vm_mem(vm);
	vm_assert_memseg_xlocked(vm);
	KASSERT(RB_EMPTY(&mem->mem_user_mappings), ("remaining shared host mappings"));

	for (int i = 0; i < VM_MAX_MEMMAPS; i++) {
		if (sysmem_mapping(mem, i))
			vm_free_memmap(vm, i);
	}

	for (int i = 0; i < VM_MAX_MEMSEGS; i++)
		vm_free_memseg(vm, i);

	vmmops_vmspace_free(mem->mem_vmspace);

	sx_xunlock(&mem->mem_segs_lock);
	sx_destroy(&mem->mem_segs_lock);
}

struct vmspace *
vm_vmspace(struct vm *vm)
{
	struct vm_mem *mem;

	mem = vm_mem(vm);
	return (mem->mem_vmspace);
}

void
vm_slock_memsegs(struct vm *vm)
{
	sx_slock(&vm_mem(vm)->mem_segs_lock);
}

void
vm_xlock_memsegs(struct vm *vm)
{
	sx_xlock(&vm_mem(vm)->mem_segs_lock);
}

void
vm_unlock_memsegs(struct vm *vm)
{
	sx_unlock(&vm_mem(vm)->mem_segs_lock);
}

void
vm_assert_memseg_locked(struct vm *vm)
{
	sx_assert(&vm_mem(vm)->mem_segs_lock, SX_LOCKED);
}

void
vm_assert_memseg_xlocked(struct vm *vm)
{
	sx_assert(&vm_mem(vm)->mem_segs_lock, SX_XLOCKED);
}

/*
 * Return 'true' if 'gpa' is allocated in the guest address space.
 *
 * This function is called in the context of a running vcpu which acts as
 * an implicit lock on 'vm->mem_maps[]'.
 */
bool
vm_mem_allocated(struct vcpu *vcpu, vm_paddr_t gpa)
{
	struct vm *vm = vcpu_vm(vcpu);
	struct vm_mem_map *mm;
	struct vm_mem *mem = vm_mem(vm);
	struct vm_user_mapping key = { .gpa = gpa }, *mapping;
	int i;

#ifdef INVARIANTS
	int hostcpu, state;
	state = vcpu_get_state(vcpu, &hostcpu);
	KASSERT(state == VCPU_RUNNING && hostcpu == curcpu,
	    ("%s: invalid vcpu state %d/%d", __func__, state, hostcpu));
#endif

	for (i = 0; i < VM_MAX_MEMMAPS; i++) {
		mm = &vm_mem(vm)->mem_maps[i];
		if (mm->len != 0 && gpa >= mm->gpa && gpa < mm->gpa + mm->len)
			return (true);		/* 'gpa' is sysmem or devmem */
	}

	/* Shared host mappings are CPU-accessible, and are never guest RAM. */
	mapping = RB_NFIND(vm_user_mappings, &mem->mem_user_mappings, &key);
	if (mapping == NULL)
		mapping = RB_MAX(vm_user_mappings, &mem->mem_user_mappings);
	else if (mapping->gpa > gpa)
		mapping = RB_PREV(vm_user_mappings, &mem->mem_user_mappings, mapping);
	return (mapping != NULL && gpa - mapping->gpa < mapping->len);
}

int
vm_alloc_memseg(struct vm *vm, int ident, size_t len, bool sysmem,
    struct domainset *obj_domainset)
{
	struct vm_mem_seg *seg;
	struct vm_mem *mem;
	vm_object_t obj;

	mem = vm_mem(vm);
	vm_assert_memseg_xlocked(vm);

	if (ident < 0 || ident >= VM_MAX_MEMSEGS)
		return (EINVAL);

	if (len == 0 || (len & PAGE_MASK))
		return (EINVAL);

	seg = &mem->mem_segs[ident];
	if (seg->object != NULL) {
		if (seg->len == len && seg->sysmem == sysmem)
			return (EEXIST);
		else
			return (EINVAL);
	}

	/*
	 * When given an impossible policy, signal an
	 * error to the user.
	 */
	if (obj_domainset != NULL && domainset_empty_vm(obj_domainset))
		return (EINVAL);
	obj = vm_object_allocate(OBJT_SWAP, len >> PAGE_SHIFT);
	if (obj == NULL)
		return (ENOMEM);

	seg->len = len;
	seg->object = obj;
	if (obj_domainset != NULL)
		seg->object->domain.dr_policy = obj_domainset;
	seg->sysmem = sysmem;

	return (0);
}

int
vm_get_memseg(struct vm *vm, int ident, size_t *len, bool *sysmem,
    vm_object_t *objptr)
{
	struct vm_mem *mem;
	struct vm_mem_seg *seg;

	mem = vm_mem(vm);

	vm_assert_memseg_locked(vm);

	if (ident < 0 || ident >= VM_MAX_MEMSEGS)
		return (EINVAL);

	seg = &mem->mem_segs[ident];
	if (len)
		*len = seg->len;
	if (sysmem)
		*sysmem = seg->sysmem;
	if (objptr)
		*objptr = seg->object;
	return (0);
}

void
vm_free_memseg(struct vm *vm, int ident)
{
	struct vm_mem_seg *seg;

	KASSERT(ident >= 0 && ident < VM_MAX_MEMSEGS,
	    ("%s: invalid memseg ident %d", __func__, ident));

	seg = &vm_mem(vm)->mem_segs[ident];
	if (seg->object != NULL) {
		vm_object_deallocate(seg->object);
		bzero(seg, sizeof(struct vm_mem_seg));
	}
}

int
vm_mmap_memseg(struct vm *vm, vm_paddr_t gpa, int segid, vm_ooffset_t first,
    size_t len, int prot, int flags)
{
	struct vm_mem *mem;
	struct vm_mem_seg *seg;
	struct vm_mem_map *m, *map;
	struct vm_map *vmmap;
	vm_ooffset_t last;
	int i, error;

	if (prot == 0 || (prot & ~(VM_PROT_ALL)) != 0)
		return (EINVAL);

	if (flags & ~VM_MEMMAP_F_WIRED)
		return (EINVAL);

	if (segid < 0 || segid >= VM_MAX_MEMSEGS)
		return (EINVAL);

	mem = vm_mem(vm);
	seg = &mem->mem_segs[segid];
	if (seg->object == NULL)
		return (EINVAL);
	if (mem->mem_balloon_enabled && seg->sysmem &&
	    (flags & VM_MEMMAP_F_WIRED) != 0)
		return (EBUSY);

	if (first + len < first || gpa + len < gpa)
		return (EINVAL);
	last = first + len;
	if (first >= last || last > seg->len)
		return (EINVAL);

	if ((gpa | first | last) & PAGE_MASK)
		return (EINVAL);

	map = NULL;
	for (i = 0; i < VM_MAX_MEMMAPS; i++) {
		m = &mem->mem_maps[i];
		if (m->len == 0) {
			map = m;
			break;
		}
	}
	if (map == NULL)
		return (ENOSPC);

	vmmap = &mem->mem_vmspace->vm_map;
	vm_map_lock(vmmap);
	error = vm_map_insert(vmmap, seg->object, first, gpa, gpa + len,
	    prot, prot, 0);
	vm_map_unlock(vmmap);
	if (error != KERN_SUCCESS)
		return (vm_mmap_to_errno(error));
	vm_object_reference(seg->object);

	if (flags & VM_MEMMAP_F_WIRED) {
		error = vm_map_wire(vmmap, gpa, gpa + len,
		    VM_MAP_WIRE_USER | VM_MAP_WIRE_NOHOLES);
		if (error != KERN_SUCCESS) {
			vm_map_remove(vmmap, gpa, gpa + len);
			return (error == KERN_RESOURCE_SHORTAGE ? ENOMEM :
			    EFAULT);
		}
	}

	map->gpa = gpa;
	map->len = len;
	map->segoff = first;
	map->segid = segid;
	map->prot = prot;
	map->flags = flags;
	return (0);
}

int
vm_munmap_memseg(struct vm *vm, vm_paddr_t gpa, size_t len)
{
	struct vm_mem *mem;
	struct vm_mem_map *m;
	int i;

	mem = vm_mem(vm);
	for (i = 0; i < VM_MAX_MEMMAPS; i++) {
		m = &mem->mem_maps[i];
#ifdef VM_MEMMAP_F_IOMMU
		if ((m->flags & VM_MEMMAP_F_IOMMU) != 0)
			continue;
#endif
		if (m->gpa == gpa && m->len == len) {
			vm_free_memmap(vm, i);
			return (0);
		}
	}

	return (EINVAL);
}

/*
 * Import an existing writable, shared mapping from the calling process.
 * In particular, use the object established by a device's mmap operation,
 * which may require the caller's vmspace. The guest retains its own object
 * reference. These mappings are deliberately excluded from vm_gpa_hold(),
 * the system-memory iterator, and the passthrough IOMMU domain.
 */
static int
vm_map_user_object(struct vm *vm, struct vm_map *src, vm_paddr_t gpa,
    vm_offset_t addr, size_t len)
{
	struct vm_mem *mem = vm_mem(vm);
	struct vm_user_mapping *mapping;
	struct vm_map *dst;
	vm_map_entry_t entry;
	vm_object_t obj;
	vm_ooffset_t offset;
	int error, flags;

	vm_assert_memseg_xlocked(vm);
	if (len == 0 || ((gpa | addr | len) & PAGE_MASK) != 0 ||
	    gpa + len <= gpa || addr + len <= addr)
		return (EINVAL);
	if (mem->mem_user_count >= VM_MAX_USER_MAPPINGS)
		return (ENOSPC);
	dst = &mem->mem_vmspace->vm_map;
	if (!vm_map_range_valid(dst, gpa, gpa + len))
		return (EINVAL);

	vm_map_lock_read(src);
	if (!vm_map_lookup_entry(src, addr, &entry) || addr + len > entry->end ||
	    entry->inheritance != VM_INHERIT_SHARE ||
	    (entry->protection & VM_PROT_RW) != VM_PROT_RW ||
	    (entry->max_protection & VM_PROT_RW) != VM_PROT_RW ||
	    (entry->eflags & (MAP_ENTRY_IS_SUB_MAP | MAP_ENTRY_COW |
	    MAP_ENTRY_NEEDS_COPY | MAP_ENTRY_NOFAULT | MAP_ENTRY_GUARD |
	    MAP_ENTRY_IN_TRANSITION)) != 0 ||
	    (obj = entry->object.vm_object) == NULL || obj == kernel_object) {
		vm_map_unlock_read(src);
		return (EINVAL);
	}
	offset = entry->offset + (addr - entry->start);
	VM_OBJECT_RLOCK(obj);
	if ((obj->flags & OBJ_DEAD) != 0 || obj->backing_object != NULL ||
	    (obj->type != OBJT_SWAP && obj->type != OBJT_PHYS &&
	    obj->type != OBJT_DEVICE && obj->type != OBJT_MGTDEVICE &&
	    obj->type != OBJT_SG &&
	    (obj->flags & (OBJ_POSIXSHM | OBJ_SWAP)) != (OBJ_POSIXSHM | OBJ_SWAP)) ||
	    offset < entry->offset ||
	    (offset & PAGE_MASK) != 0 || offset + len < offset ||
	    OFF_TO_IDX(offset + len) > obj->size) {
		VM_OBJECT_RUNLOCK(obj);
		vm_map_unlock_read(src);
		return (EINVAL);
	}
	vm_object_reference_locked(obj);
	VM_OBJECT_RUNLOCK(obj);
	flags = MAP_INHERIT_SHARE | MAP_DISABLE_COREDUMP;
	if ((entry->eflags & MAP_ENTRY_WRITECNT) != 0) {
		vm_pager_update_writecount(obj, addr, addr + len);
		flags |= MAP_WRITECOUNT;
	}
	vm_map_unlock_read(src);

	mapping = malloc(sizeof(*mapping), M_VMM_USERMAP, M_WAITOK | M_ZERO);
	vm_map_lock(dst);
	error = vm_map_insert(dst, obj, offset, gpa, gpa + len, VM_PROT_RW,
	    VM_PROT_RW, flags);
	vm_map_unlock(dst);
	if (error != KERN_SUCCESS) {
		if ((flags & MAP_WRITECOUNT) != 0)
			vm_pager_release_writecount(obj, addr, addr + len);
		vm_object_deallocate(obj);
		free(mapping, M_VMM_USERMAP);
		return (vm_mmap_to_errno(error));
	}
	mapping->gpa = gpa;
	mapping->len = len;
	RB_INSERT(vm_user_mappings, &mem->mem_user_mappings, mapping);
	mem->mem_user_count++;
	return (0);
}

int
vm_map_user_mem(struct vm *vm, struct thread *td, vm_paddr_t gpa,
    vm_offset_t addr, size_t len)
{
	return (vm_map_user_object(vm, &td->td_proc->p_vmspace->vm_map, gpa, addr, len));
}

int
vm_map_remote_mem(struct vm *vm, struct thread *td, const struct vm_remote_memmap *um)
{
	struct vmspace *vmspace;
	struct file *fp = NULL;
	struct proc *p;
	int error;
	const int flags = PRVM_BLOCK_EXEC | PRVM_CHECK_DEBUG;

	vm_assert_memseg_xlocked(vm);
	if (um->reserved != 0 || um->addr > UINTPTR_MAX || um->len > SIZE_MAX)
		return (EINVAL);
	/*
	 * Resolve the process by descriptor, not a reusable PID. Require both
	 * CAP_PTRACE and the live parent-child relationship before taking a
	 * vmspace reference under the ordinary debugger credential checks.
	 */
	sx_slock(&proctree_lock);
	error = fget_procdesc(td, um->procdesc, &cap_ptrace_rights, EINVAL,
	    &fp, NULL, &p);
	if (error == 0) {
		if (p->p_pptr != td->td_proc || (p->p_flag & (P_SYSTEM | P_WEXIT)) != 0)
			error = EPERM;
		else
			_PHOLD(p);
		PROC_UNLOCK(p);
	}
	sx_sunlock(&proctree_lock);
	if (error == 0) {
		error = proc_vmspace_ref(td, p, flags, &vmspace);
		if (error == 0) {
			error = vm_map_user_object(vm, &vmspace->vm_map, um->gpa,
			    (vm_offset_t)um->addr, (size_t)um->len);
			proc_vmspace_unref(td, p, flags, vmspace);
		}
		PRELE(p);
	}
	if (fp != NULL)
		fdrop(fp, td);
	return (error);
}

int
vm_unmap_user_mem(struct vm *vm, vm_paddr_t gpa, size_t len)
{
	struct vm_mem *mem = vm_mem(vm);
	struct vm_user_mapping key = { .gpa = gpa }, *mapping;
	int error;

	vm_assert_memseg_xlocked(vm);
	mapping = RB_FIND(vm_user_mappings, &mem->mem_user_mappings, &key);
	if (mapping == NULL || mapping->len != len)
		return (EINVAL);
	error = vm_map_remove(&mem->mem_vmspace->vm_map, gpa, gpa + len);
	if (error != KERN_SUCCESS)
		return (vm_mmap_to_errno(error));
	RB_REMOVE(vm_user_mappings, &mem->mem_user_mappings, mapping);
	mem->mem_user_count--;
	free(mapping, M_VMM_USERMAP);
	return (0);
}

int
vm_mmap_getnext(struct vm *vm, vm_paddr_t *gpa, int *segid,
    vm_ooffset_t *segoff, size_t *len, int *prot, int *flags)
{
	struct vm_mem *mem;
	struct vm_mem_map *mm, *mmnext;
	int i;

	mem = vm_mem(vm);

	mmnext = NULL;
	for (i = 0; i < VM_MAX_MEMMAPS; i++) {
		mm = &mem->mem_maps[i];
		if (mm->len == 0 || mm->gpa < *gpa)
			continue;
		if (mmnext == NULL || mm->gpa < mmnext->gpa)
			mmnext = mm;
	}

	if (mmnext != NULL) {
		*gpa = mmnext->gpa;
		if (segid)
			*segid = mmnext->segid;
		if (segoff)
			*segoff = mmnext->segoff;
		if (len)
			*len = mmnext->len;
		if (prot)
			*prot = mmnext->prot;
		if (flags)
			*flags = mmnext->flags;
		return (0);
	} else {
		return (ENOENT);
	}
}

static void
vm_free_memmap(struct vm *vm, int ident)
{
	struct vm_mem_map *mm;
	int error __diagused;

	mm = &vm_mem(vm)->mem_maps[ident];
	if (mm->len) {
		error = vm_map_remove(&vm_vmspace(vm)->vm_map, mm->gpa,
		    mm->gpa + mm->len);
		KASSERT(error == KERN_SUCCESS, ("%s: vm_map_remove error %d",
		    __func__, error));
		bzero(mm, sizeof(struct vm_mem_map));
	}
}

vm_paddr_t
vmm_sysmem_maxaddr(struct vm *vm)
{
	struct vm_mem *mem;
	struct vm_mem_map *mm;
	vm_paddr_t maxaddr;
	int i;

	mem = vm_mem(vm);
	maxaddr = 0;
	for (i = 0; i < VM_MAX_MEMMAPS; i++) {
		mm = &mem->mem_maps[i];
		if (sysmem_mapping(mem, i)) {
			if (maxaddr < mm->gpa + mm->len)
				maxaddr = mm->gpa + mm->len;
		}
	}
	return (maxaddr);
}

static void *
_vm_gpa_hold(struct vm *vm, vm_paddr_t gpa, size_t len, int reqprot,
    void **cookie)
{
	struct vm_mem_map *mm;
	vm_page_t m;
	int i, count, pageoff;

	pageoff = gpa & PAGE_MASK;
	if (len > PAGE_SIZE - pageoff)
		panic("vm_gpa_hold: invalid gpa/len: 0x%016lx/%lu", gpa, len);

	count = 0;
	for (i = 0; i < VM_MAX_MEMMAPS; i++) {
		mm = &vm_mem(vm)->mem_maps[i];
		if (gpa >= mm->gpa && gpa < mm->gpa + mm->len) {
			count = vm_fault_quick_hold_pages(
			    &vm_vmspace(vm)->vm_map, trunc_page(gpa),
			    PAGE_SIZE, reqprot, &m, 1);
			break;
		}
	}

	if (count == 1) {
		*cookie = m;
		return ((char *)VM_PAGE_TO_DMAP(m) + pageoff);
	} else {
		*cookie = NULL;
		return (NULL);
	}
}

void *
vm_gpa_hold(struct vcpu *vcpu, vm_paddr_t gpa, size_t len, int reqprot,
    void **cookie)
{
#ifdef INVARIANTS
	/*
	 * The current vcpu should be frozen to ensure 'vm_memmap[]'
	 * stability.
	 */
	int state = vcpu_get_state(vcpu, NULL);
	KASSERT(state == VCPU_FROZEN, ("%s: invalid vcpu state %d",
	    __func__, state));
#endif
	return (_vm_gpa_hold(vcpu_vm(vcpu), gpa, len, reqprot, cookie));
}

void *
vm_gpa_hold_global(struct vm *vm, vm_paddr_t gpa, size_t len, int reqprot,
    void **cookie)
{
	vm_assert_memseg_locked(vm);
	return (_vm_gpa_hold(vm, gpa, len, reqprot, cookie));
}

void
vm_gpa_release(void *cookie)
{
	vm_page_t m = cookie;

	vm_page_unwire(m, PQ_ACTIVE);
}
