/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Physical page reservation and capture for software hibernation.
 */
#include <sys/param.h>
#include <sys/pcpu.h>
#include <sys/proc.h>
#include <sys/smp.h>
#include <sys/systm.h>

#include <machine/cpufunc.h>
#include <machine/fpu.h>
#include <machine/hibernate_image.h>
#include <machine/pcb.h>
#include <machine/psl.h>
#include <machine/md_var.h>

#include <vm/vm.h>
#include <vm/vm_param.h>
#include <vm/pmap.h>
#include <vm/vm_dumpset.h>
#include <vm/vm_page.h>

extern void hibernate_resume_entry(void);
int hibernate_capture_stack(const struct hibernate_image_io *,
    struct hibernate_image *, void *, size_t, void *);

void
hibernate_image_release(struct hibernate_image *image)
{
	/* image must reside outside the reserved pages during release. */
	for (uint32_t i = 0; i < image->nchunks; i++) {
		vm_page_t m = PHYS_TO_VM_PAGE(image->chunks[i].phys_addr);
		for (uint64_t j = 0; j < image->chunks[i].page_count; j++)
			vm_page_free(m + j);
	}
	image->nchunks = image->nsegments = 0;
}

static int
add_segment(struct hibernate_image *image, vm_paddr_t start, vm_paddr_t end)
{
	if (start == end)
		return (0);
	if (image->nsegments == HIBERNATE_IMAGE_SEGMENTS)
		return (ENOSPC);
	image->segments[image->nsegments++] = (struct hibernate_image_segment){
	    .paddr = start, .length = end - start };
	return (0);
}

int
hibernate_image_reserve(struct hibernate_image *image, size_t bytes, uint64_t signature)
{
	struct hibernate_chunk_desc chunk;
	vm_page_t m;
	size_t remaining, pages;
	vm_paddr_t start, end, spare_start, spare_end;
	int error;

	if (image == NULL || bytes == 0 || (bytes & PAGE_MASK) != 0 ||
	    bytes > UINT64_C(1) << 30)
		return (EINVAL);
	memset(image, 0, sizeof(*image));
	image->hardware_signature = signature;
	remaining = bytes / PAGE_SIZE;
	/* Keep the trampoline and its workspace accessible below 4 GiB. */
	while (remaining != 0) {
		if (image->nchunks == HCB_MAX_CHUNKS) {
			error = ENOSPC;
			goto fail;
		}
		pages = MIN(remaining, 512);
		for (;;) {
			m = vm_page_alloc_noobj_contig(VM_ALLOC_NOWAIT | VM_ALLOC_ZERO |
			    VM_ALLOC_NODUMP, pages, 1024 * 1024, UINT64_C(1) << 32,
			    PAGE_SIZE, 0, VM_MEMATTR_DEFAULT);
			if (m != NULL || pages == 1)
				break;
			pages /= 2;
		}
		if (m == NULL) {
			error = ENOMEM;
			goto fail;
		}
		chunk = (struct hibernate_chunk_desc){ VM_PAGE_TO_PHYS(m), pages };
		/* Keep chunks sorted so that full physical ranges can be split safely. */
		uint32_t i = image->nchunks++;
		while (i != 0 && image->chunks[i - 1].phys_addr > chunk.phys_addr) {
			image->chunks[i] = image->chunks[i - 1];
			i--;
		}
		image->chunks[i] = chunk;
		remaining -= pages;
	}
	for (unsigned int i = 0; i < PHYS_AVAIL_COUNT && dump_avail[i + 1] != 0; i += 2) {
		start = dump_avail[i];
		end = dump_avail[i + 1];
		for (uint32_t j = 0; j < image->nchunks && start < end; j++) {
			spare_start = image->chunks[j].phys_addr;
			spare_end = spare_start + image->chunks[j].page_count * PAGE_SIZE;
			if (spare_end <= start || spare_start >= end)
				continue;
			error = add_segment(image, start, MAX(start, spare_start));
			if (error != 0)
				goto fail;
			start = MIN(end, spare_end);
		}
		error = add_segment(image, start, end);
		if (error != 0)
			goto fail;
	}
	return (0);
fail:
	hibernate_image_release(image);
	return (error);
}

static bool
reserved_buffer(const struct hibernate_image *image, const void *buf, size_t len)
{
	vm_offset_t addr = trunc_page((vm_offset_t)buf);
	vm_offset_t end = (vm_offset_t)buf + len;
	vm_paddr_t pa;
	bool found;

	if (buf == NULL || len == 0 || end < (vm_offset_t)buf)
		return (false);
	for (; addr < end; addr += PAGE_SIZE) {
		pa = pmap_kextract(addr);
		found = false;
		for (uint32_t i = 0; i < image->nchunks; i++) {
			if (pa >= image->chunks[i].phys_addr && pa - image->chunks[i].phys_addr <
			    image->chunks[i].page_count * PAGE_SIZE) {
				found = true;
				break;
			}
		}
		if (!found)
			return (false);
		if (end - addr <= PAGE_SIZE)
			break;
	}
	return (true);
}

static int
read_physical(void *arg __unused, uint64_t addr, void *buf, size_t len)
{
	/* Only dumpable RAM ranges supplied by hibernate_image_reserve are used. */
	memcpy(buf, (const void *)PHYS_TO_DMAP(addr), len);
	return (0);
}

static bool
capture_quiesced(void)
{
	/* The polled writer does not sleep. Interrupts and every other CPU
	 * must be stopped before switching to its reserved stack. */
	if (curcpu != 0 || (read_rflags() & PSL_I) != 0)
		return (false);
#ifdef SMP
	cpuset_t running = all_cpus;
	CPU_CLR(curcpu, &running);
	CPU_ANDNOT(&running, &running, &stopped_cpus);
	CPU_ANDNOT(&running, &running, &suspended_cpus);
	if (!CPU_EMPTY(&running))
		return (false);
#endif
	return (true);
}

int
hibernate_image_capture(const struct hibernate_image_io *io, struct hibernate_image *image,
    void *scratch, size_t size)
{
	int stack_marker = 0;

	/* Processes, devices and DMA must have been quiesced by the caller. */
	if (!capture_quiesced())
		return (EBUSY);
	if (image == NULL || image->nchunks == 0 || image->nchunks > HCB_MAX_CHUNKS ||
	    image->nsegments > HIBERNATE_IMAGE_SEGMENTS || scratch == NULL ||
	    !reserved_buffer(image, image, sizeof(*image)) ||
	    !reserved_buffer(image, scratch, size) ||
	    !reserved_buffer(image, &stack_marker, sizeof(stack_marker)))
		return (EINVAL);
	for (uint32_t i = 0; i < image->nsegments; i++) {
		const struct hibernate_image_segment *seg = &image->segments[i];
		bool found = false;
		for (unsigned int j = 0; j < PHYS_AVAIL_COUNT && dump_avail[j + 1] != 0; j += 2) {
			if (seg->paddr >= dump_avail[j] && seg->paddr < dump_avail[j + 1] &&
			    seg->length <= dump_avail[j + 1] - seg->paddr) {
				found = true;
				break;
			}
		}
		if (!found)
			return (EINVAL);
	}
	return (hibernate_image_write(io, image, read_physical, NULL, scratch, size));
}

static bool
captured_buffer(const struct hibernate_image *image, const void *buf, size_t len)
{
	vm_offset_t start = (vm_offset_t)buf, end = start + len, addr;
	vm_paddr_t pa;
	bool found;

	if (buf == NULL || len == 0 || end < start)
		return (false);
	for (addr = trunc_page(start); addr < end; addr += PAGE_SIZE) {
		pa = pmap_kextract(addr);
		found = false;
		for (uint32_t i = 0; i < image->nsegments; i++)
			if (pa >= image->segments[i].paddr &&
			    pa - image->segments[i].paddr < image->segments[i].length) {
				found = true;
				break;
			}
		if (!found)
			return (false);
		if (end - addr <= PAGE_SIZE)
			break;
	}
	return (true);
}

static bool
separate_buffers(const void *a, size_t a_size, const void *b, size_t b_size)
{
	uintptr_t first = (uintptr_t)a, second = (uintptr_t)b;

	return (first <= UINTPTR_MAX - a_size && second <= UINTPTR_MAX - b_size &&
	    (first + a_size <= second || second + b_size <= first));
}

static int
capture_context_check(const struct hibernate_image_io *io,
    struct hibernate_image *image, struct susppcb *saved, void *scratch,
    size_t scratch_size, void *stack, size_t stack_size)
{
	int stack_marker = 0;

	if (curcpu != 0 || !capture_quiesced())
		return (EBUSY);
	if (image == NULL || image->nchunks == 0 || image->nchunks > HCB_MAX_CHUNKS ||
	    image->nsegments == 0 || image->nsegments > HIBERNATE_IMAGE_SEGMENTS ||
	    io == NULL || saved == NULL || scratch == NULL || stack == NULL ||
	    scratch_size < PAGE_SIZE || scratch_size % PAGE_SIZE != 0 ||
	    stack_size < 4 * PAGE_SIZE || stack_size % PAGE_SIZE != 0 ||
	    ((uintptr_t)stack & PAGE_MASK) != 0 ||
	    !reserved_buffer(image, io, sizeof(*io)) ||
	    !reserved_buffer(image, image, sizeof(*image)) ||
	    !reserved_buffer(image, scratch, scratch_size) ||
	    !reserved_buffer(image, stack, stack_size) ||
	    !separate_buffers(io, sizeof(*io), image, sizeof(*image)) ||
	    !separate_buffers(io, sizeof(*io), scratch, scratch_size) ||
	    !separate_buffers(io, sizeof(*io), stack, stack_size) ||
	    !separate_buffers(image, sizeof(*image), scratch, scratch_size) ||
	    !separate_buffers(image, sizeof(*image), stack, stack_size) ||
	    !separate_buffers(scratch, scratch_size, stack, stack_size) ||
	    !captured_buffer(image, saved, sizeof(*saved)) ||
	    !captured_buffer(image, saved->sp_fpususpend, cpu_max_ext_state_size) ||
	    !captured_buffer(image, &stack_marker, sizeof(stack_marker)))
		return (EINVAL);
	return (0);
}

int
hibernate_image_capture_saved(const struct hibernate_image_io *io,
    struct hibernate_image *image, struct susppcb *saved, void *scratch,
    size_t scratch_size, void *stack, size_t stack_size)
{
	struct pcb *pcb;
	int error;

	error = capture_context_check(io, image, saved, scratch, scratch_size,
	    stack, stack_size);
	if (error != 0)
		return (error);
	pcb = &saved->sp_pcb;
	if (!captured_buffer(image, (void *)pcb->pcb_rsp, sizeof(uint64_t)))
		return (EINVAL);
	image->pcb = (struct hibernate_pcb){
	    .cr0 = pcb->pcb_cr0, .cr3 = pcb->pcb_cr3, .cr4 = pcb->pcb_cr4,
	    .rsp = pcb->pcb_rsp, .rip = (uintptr_t)hibernate_resume_entry,
	    .r12 = (uintptr_t)pcb };
	return (hibernate_capture_stack(io, image, scratch, scratch_size,
	    (uint8_t *)stack + stack_size));
}

int
hibernate_image_capture_context(const struct hibernate_image_io *io,
    struct hibernate_image *image, struct susppcb *saved, void *scratch,
    size_t scratch_size, void *stack, size_t stack_size)
{
	struct pcb *pcb;
	int error;

	error = capture_context_check(io, image, saved, scratch, scratch_size,
	    stack, stack_size);
	if (error != 0)
		return (error);

	/*
	 * Save the continuation on the original kernel stack before switching
	 * to the excluded writer stack. The loader reaches hibernate_resume_entry
	 * with the full PCB pointer in r12 and the restored RSP.
	 */
	pcb = &saved->sp_pcb;
	if (savectx(pcb) == 0) {
		fpuresume(saved->sp_fpususpend);
		return (EJUSTRETURN);
	}
	fpususpend(saved->sp_fpususpend);
	error = hibernate_image_capture_saved(io, image, saved, scratch,
	    scratch_size, stack, stack_size);
	fpuresume(saved->sp_fpususpend);
	return (error);
}
