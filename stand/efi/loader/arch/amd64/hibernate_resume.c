/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Restore a committed software hibernation image from an explicitly selected
 * GPT hibernation partition. All disk I/O and EFI allocations finish before
 * the relocated amd64 trampoline overwrites firmware boot-services memory.
 */
#include <stand.h>
#include <sys/param.h>
#include <efi.h>
#include <efilib.h>
#include <Guid/GlobalVariable.h>
#include <Protocol/PciIo.h>
#include <dev/pci/pcireg.h>
#include <machine/hibernate_pci.h>
#include <limits.h>
#include <part.h>
#include <bootstrap.h>

#include "hibernate_efi.h"
#include "hibernate_tramp.h"

#define HPAGE		HIBERNATE_IMAGE_PAGE_SIZE
#define HIBER_SCRATCH	(128 * 1024)
#define HIBER_WORKSPACE	(1024 * 1024)
#define HIBER_MAP_SIZE	(2 * 1024 * 1024)
#define HIBER_MAX_SPANS	8192
#define HIBER_LARGE_PAGE	(UINT64_C(2) * 1024 * 1024)
#define HIBER_PTE_ADDR		UINT64_C(0x000ffffffffff000)
#define HIBER_PTE_P		UINT64_C(1)
#define HIBER_PTE_RW		UINT64_C(2)
#define HIBER_PTE_USER		UINT64_C(4)
#define HIBER_PTE_PS		UINT64_C(0x80)
#define HIBER_PTE_NX		(UINT64_C(1) << 63)

_Static_assert(offsetof(struct hibernate_handoff, root) == HT_ROOT, "hibernation trampoline ABI");
_Static_assert(offsetof(struct hibernate_handoff, idtr) == HT_IDTR, "hibernation trampoline ABI");
_Static_assert(offsetof(struct hibernate_handoff, r12) == HT_R12, "hibernation trampoline ABI");
_Static_assert(offsetof(struct hibernate_restore_span, target) == HT_SPAN_TARGET, "hibernation trampoline ABI");
_Static_assert(offsetof(struct hibernate_restore_span, load_addr) == HT_SPAN_LOAD, "hibernation trampoline ABI");
_Static_assert(offsetof(struct hibernate_restore_span, length) == HT_SPAN_LENGTH, "hibernation trampoline ABI");
_Static_assert(sizeof(struct hibernate_restore_span) == HT_SPAN_SIZE, "hibernation trampoline ABI");

struct hibernate_disk {
	EFI_BLOCK_IO *bio;
	uint64_t start, size;
	uint32_t block, media_id;
	uint8_t *bounce;
	uint8_t partition_id[16];
};

struct hibernate_workspace {
	uint64_t base, next, end;
	unsigned int levels;
	uint64_t phys_limit;
};

struct hibernate_gate {
	uint16_t offset_low, selector;
	uint8_t ist, type;
	uint16_t offset_mid;
	uint32_t offset_high, reserved;
} __packed;
_Static_assert(sizeof(struct hibernate_gate) == 16, "hibernation trampoline ABI");

/* Read any byte range through an aligned EFI Block I/O buffer. */
static int
hiber_disk_read(void *arg, uint64_t off, void *buf, size_t len)
{
	struct hibernate_disk *d = arg;
	uint8_t *p = buf;
	size_t skip, n, read_len;
	EFI_STATUS status;

	if (off > d->size || len > d->size - off)
		return (EIO);
	while (len != 0) {
		skip = off % d->block;
		n = MIN(len, HIBER_SCRATCH - skip);
		read_len = roundup2(skip + n, d->block);
		status = d->bio->ReadBlocks(d->bio, d->media_id,
		    d->start + off / d->block, read_len, d->bounce);
		if (EFI_ERROR(status))
			return (EIO);
		memcpy(p, d->bounce + skip, n);
		off += n;
		p += n;
		len -= n;
	}
	return (0);
}

static int
hiber_disk_write(void *arg, uint64_t off, const void *buf, size_t len)
{
	struct hibernate_disk *d = arg;

	/* Resume has authority to clear only the dedicated commit block. */
	if (off != 0 || len != d->block || d->size < len)
		return (EINVAL);
	memcpy(d->bounce, buf, len);
	return (EFI_ERROR(d->bio->WriteBlocks(d->bio, d->media_id, d->start,
	    len, d->bounce)) ? EIO : 0);
}

static int
hiber_disk_flush(void *arg)
{
	struct hibernate_disk *d = arg;

	return (EFI_ERROR(d->bio->FlushBlocks(d->bio)) ? EIO : 0);
}

static int
hiber_pt_read(void *arg, void *buf, size_t blocks, uint64_t offset)
{
	struct hibernate_disk *d = arg;

	if (offset > d->size / d->block || blocks > d->size / d->block - offset)
		return (EIO);
	return (hiber_disk_read(d, offset * d->block, buf, blocks * d->block));
}

static int
hiber_disk_table(struct hibernate_disk *d, unsigned int unit, struct ptable **tablep)
{
	struct devdesc dev = { .d_dev = &efipart_hddev, .d_unit = unit };
	EFI_GUID blockio_guid = BLOCK_IO_PROTOCOL;
	pdinfo_t *pd;
	uint64_t sectors;
	size_t align;

	pd = efiblk_get_pdinfo(&dev);
	if (pd == NULL || pd->pd_parent != NULL ||
	    EFI_ERROR(OpenProtocolByHandle(pd->pd_handle, &blockio_guid,
	    (void **)&d->bio)) || !d->bio->Media->MediaPresent ||
	    d->bio->Media->LogicalPartition || d->bio->Media->ReadOnly)
		return (ENXIO);
	d->block = d->bio->Media->BlockSize;
	d->media_id = d->bio->Media->MediaId;
	align = MAX(d->bio->Media->IoAlign, HPAGE);
	if (d->block < 512 || d->block > HPAGE || !powerof2(d->block) ||
	    !powerof2(align) || align > HIBER_SCRATCH ||
	    d->bio->Media->LastBlock >= UINT64_MAX / d->block)
		return (EINVAL);
	sectors = d->bio->Media->LastBlock + 1;
	d->size = sectors * d->block;
	d->bounce = memalign(align, HIBER_SCRATCH);
	if (d->bounce == NULL)
		return (ENOMEM);
	*tablep = ptable_open(d, sectors, d->block, hiber_pt_read);
	if (*tablep == NULL)
		return (EIO);
	return (0);
}

static int
hiber_disk_open(struct hibernate_disk *d, unsigned int unit, unsigned int index)
{
	struct ptable *table;
	struct ptable_entry part;
	int error;

	error = hiber_disk_table(d, unit, &table);
	if (error != 0)
		return (error);
	error = ptable_gettype(table) == PTABLE_GPT ?
	    ptable_getpart(table, &part, index) : EINVAL;
	ptable_close(table);
	if (error != 0 || part.type != PART_FREEBSD_HIBERNATE || part.start > part.end ||
	    part.end >= d->size / d->block)
		return (EINVAL);
	d->start = part.start;
	d->size = (part.end - part.start + 1) * d->block;
	memcpy(d->partition_id, part.uuid, sizeof(d->partition_id));
	return (0);
}

struct hibernate_partition_match {
	const uint8_t *id;
	unsigned int index, count;
};

static int
hiber_match_partition(void *arg, const char *name __unused, const struct ptable_entry *part)
{
	struct hibernate_partition_match *match = arg;

	if (part->type == PART_FREEBSD_HIBERNATE &&
	    memcmp(part->uuid, match->id, sizeof(part->uuid)) == 0) {
		match->index = part->index;
		match->count++;
	}
	return (0);
}

/* Find a single matching partition even if EFI disk numbering has changed. */
static int
hiber_find_partition(const uint8_t *id, unsigned int *unit, unsigned int *index)
{
	pdinfo_list_t *disks = efiblk_get_pdinfo_list(&efipart_hddev);
	pdinfo_t *pd;
	unsigned int count = 0;

	if (disks == NULL)
		return (ENOENT);
	STAILQ_FOREACH(pd, disks, pd_link) {
		struct hibernate_partition_match match = { .id = id };
		struct hibernate_disk disk = {0};
		struct ptable *table;

		if (pd->pd_unit > INT_MAX)
			continue;
		if (hiber_disk_table(&disk, pd->pd_unit, &table) == 0) {
			if (ptable_gettype(table) == PTABLE_GPT)
				ptable_iterate(table, &match, hiber_match_partition);
			ptable_close(table);
		}
		free(disk.bounce);
		if (match.count == 0)
			continue;
		if (match.count > 1 || count != 0)
			return (EEXIST);
		*unit = pd->pd_unit;
		*index = match.index;
		count++;
	}
	return (count == 1 ? 0 : ENOENT);
}

static void
hiber_cpuid(uint32_t leaf, uint32_t *a, uint32_t *d)
{
	uint32_t b, c;

	__asm __volatile("cpuid" : "=a"(*a), "=b"(b), "=c"(c), "=d"(*d) : "0"(leaf), "2"(0));
}

static int
hiber_cpu_check(const struct hibernate_image *image, struct hibernate_workspace *work,
    bool *nx)
{
	uint64_t cr4;
	uint32_t a, d, maxleaf;
	unsigned int physbits;

	__asm __volatile("mov %%cr4,%0" : "=r"(cr4));
	/* Paging depth cannot change while long-mode paging is enabled. */
	if (((cr4 ^ image->pcb.cr4) & 0x1000) != 0 ||
	    (cr4 & ((UINT64_C(1) << 23) | (UINT64_C(1) << 32))) != 0)
		return (ENOTSUP);	/* Firmware CET/FRED handoff is not supported. */
	work->levels = (cr4 & 0x1000) != 0 ? 5 : 4;
	hiber_cpuid(0x80000000, &maxleaf, &d);
	if (maxleaf < 0x80000008)
		return (ENOTSUP);
	hiber_cpuid(0x80000001, &a, &d);
	*nx = (d & (1U << 20)) != 0;
	hiber_cpuid(0x80000008, &a, &d);
	physbits = a & 0xff;
	if (physbits < 32 || physbits > 52)
		return (ENOTSUP);
	work->phys_limit = UINT64_C(1) << MIN(physbits, work->levels == 5 ? 56 : 47);
	for (uint32_t i = 0; i < image->nsegments; i++)
		if (image->segments[i].paddr + image->segments[i].length > work->phys_limit)
			return (ENOTSUP);
	for (uint32_t i = 0; i < image->nchunks; i++)
		if (image->chunks[i].phys_addr + image->chunks[i].page_count * HPAGE >
		    work->phys_limit)
			return (ENOTSUP);
	return (0);
}

static void *
work_alloc(struct hibernate_workspace *work, size_t size)
{
	uint64_t addr = work->next;

	size = roundup2(size, HPAGE);
	if (size > work->end - addr)
		return (NULL);
	work->next += size;
	memset((void *)(uintptr_t)addr, 0, size);
	return ((void *)(uintptr_t)addr);
}

/* Build sparse, identity-mapped large pages for the final physical copies. */
static int
hibernate_identity_map(struct hibernate_workspace *work, uint64_t *root,
    uint64_t addr, uint64_t len)
{
	uint64_t *table, *entry, end = addr + len;

	if (len == 0 || end > work->phys_limit)
		return (EINVAL);
	for (addr = rounddown2(addr, HIBER_LARGE_PAGE); addr < end;
	    addr += HIBER_LARGE_PAGE) {
		table = root;
		for (unsigned int level = work->levels; level > 2; level--) {
			entry = &table[(addr >> (12 + 9 * (level - 1))) & 511];
			if ((*entry & HIBER_PTE_P) == 0) {
				table = work_alloc(work, HPAGE);
				if (table == NULL)
					return (ENOSPC);
				*entry = (uintptr_t)table | HIBER_PTE_P | HIBER_PTE_RW;
			} else
				table = (void *)(uintptr_t)(*entry & HIBER_PTE_ADDR);
		}
		table[(addr >> 21) & 511] = addr | HIBER_PTE_P | HIBER_PTE_RW | HIBER_PTE_PS;
	}
	return (0);
}

/* Resolve a saved physical address in the loaded direct/staged image. */
static const void *
loaded_address(const struct hibernate_restore_span *spans, size_t nspans,
    uint64_t address, size_t length)
{
	for (size_t i = 0; i < nspans; i++)
		if (address >= spans[i].target && address - spans[i].target < spans[i].length &&
		    length <= spans[i].length - (address - spans[i].target))
			return ((const void *)(uintptr_t)(spans[i].load_addr + address - spans[i].target));
	return (NULL);
}

/* Verify that the saved entry, stack and context are backed by restored RAM. */
static bool
hibernate_virtual_valid(const struct hibernate_restore_span *spans, size_t nspans,
    const struct hibernate_workspace *work, uint64_t root, uint64_t va,
    bool write, bool execute)
{
	const uint64_t *pte;
	uint64_t entry, mask, pa;
	bool supervisor = false;

	for (unsigned int level = work->levels; level != 0; level--) {
		pte = loaded_address(spans, nspans,
		    root + ((va >> (12 + 9 * (level - 1))) & 511) * sizeof(*pte), sizeof(*pte));
		if (pte == NULL)
			return (false);
		entry = *pte;
		if ((entry & HIBER_PTE_P) == 0 || (write && (entry & HIBER_PTE_RW) == 0) ||
		    (execute && (entry & HIBER_PTE_NX) != 0))
			return (false);
		supervisor |= (entry & HIBER_PTE_USER) == 0;
		root = entry & HIBER_PTE_ADDR;
		if (root >= work->phys_limit)
			return (false);
		if (level == 1 || ((entry & HIBER_PTE_PS) != 0 && level <= 3)) {
			mask = (UINT64_C(1) << (12 + 9 * (level - 1))) - 1;
			pa = (root & ~mask) | (va & mask);
			return (supervisor && loaded_address(spans, nspans, pa, 1) != NULL);
		}
		if ((entry & HIBER_PTE_PS) != 0)
			return (false);
	}
	return (false);
}

static int
prepare_handoff(struct hibernate_workspace *work, const struct hibernate_image *image,
    const struct hibernate_restore_span *spans, size_t nspans, bool nx,
    struct hibernate_handoff **result, void (**entry)(struct hibernate_handoff *))
{
	struct hibernate_handoff *h;
	struct hibernate_gate *idt;
	uint64_t *gdt, *root;
	void *code, *stack, *copies;
	size_t code_size = hibernate_tramp_end - hibernate_tramp;
	uint64_t fault, saved_root = image->pcb.cr3 & HIBER_PTE_ADDR;
	int error;

	h = work_alloc(work, sizeof(*h));
	code = work_alloc(work, code_size);
	stack = work_alloc(work, 4 * HPAGE);
	copies = work_alloc(work, nspans * sizeof(*spans));
	gdt = work_alloc(work, 3 * sizeof(*gdt));
	idt = work_alloc(work, 256 * sizeof(*idt));
	root = work_alloc(work, HPAGE);
	if (h == NULL || code == NULL || stack == NULL || copies == NULL ||
	    gdt == NULL || idt == NULL || root == NULL)
		return (ENOSPC);
	if (!hibernate_virtual_valid(spans, nspans, work, saved_root, image->pcb.rip, false, true) ||
	    !hibernate_virtual_valid(spans, nspans, work, saved_root, image->pcb.rsp - 8, true, false) ||
	    !hibernate_virtual_valid(spans, nspans, work, saved_root, image->pcb.rsp, true, false) ||
	    !hibernate_virtual_valid(spans, nspans, work, saved_root, image->pcb.r12, false, false))
		return (EINVAL);
	memcpy(code, hibernate_tramp, code_size);
	memcpy(copies, spans, nspans * sizeof(*spans));
	gdt[1] = UINT64_C(0x00af9a000000ffff);
	gdt[2] = UINT64_C(0x00cf92000000ffff);
	fault = (uintptr_t)code + (hibernate_tramp_fault - hibernate_tramp);
	for (unsigned int i = 0; i < 256; i++)
		idt[i] = (struct hibernate_gate){ .offset_low = fault,
		    .selector = HT_CODE_SEL, .type = 0x8e, .offset_mid = fault >> 16,
		    .offset_high = fault >> 32 };
	*h = (struct hibernate_handoff){
	    .root = (uintptr_t)root, .saved_root = saved_root, .stack = (uintptr_t)stack + 4 * HPAGE,
	    .spans = (uintptr_t)copies, .nspans = nspans, .rip = image->pcb.rip,
	    .rsp = image->pcb.rsp, .r12 = image->pcb.r12, .nx = nx,
	    .gdtr = { .base = (uintptr_t)gdt, .limit = 3 * sizeof(*gdt) - 1 },
	    .idtr = { .base = (uintptr_t)idt, .limit = 256 * sizeof(*idt) - 1 } };
	error = hibernate_identity_map(work, root, work->base, work->end - work->base);
	if (error != 0)
		return (error);
	error = hibernate_identity_map(work, root, saved_root, HPAGE);
	if (error != 0)
		return (error);
	for (size_t i = 0; i < nspans; i++) {
		if (spans[i].target == spans[i].load_addr)
			continue;
		error = hibernate_identity_map(work, root, spans[i].target, spans[i].length);
		if (error == 0)
			error = hibernate_identity_map(work, root, spans[i].load_addr, spans[i].length);
		if (error != 0)
			return (error);
	}
	*result = h;
	*entry = code;
	return (0);
}

static int
reserve_range(uint64_t base, uint64_t length)
{
	EFI_PHYSICAL_ADDRESS addr = base;
	EFI_STATUS status;

	status = BS->AllocatePages(AllocateAddress, EfiLoaderData, length / HPAGE, &addr);
	if (EFI_ERROR(status)) {
		printf("Unable to reserve restore range %#jx+%#jx (EFI %#jx)\n",
		    (uintmax_t)base, (uintmax_t)length, (uintmax_t)status);
		return (ENOMEM);
	}
	return (0);
}

static int
write_ram(void *arg __unused, uint64_t address, const void *buf, size_t size)
{
	memcpy((void *)(uintptr_t)address, buf, size);
	return (0);
}

static bool
resume_range_safe(const struct hibernate_memory_range *ranges, size_t nranges,
    uint64_t addr, uint64_t length)
{
	uint64_t end = addr + length, next;

	for (; addr < end; addr = next) {
		next = addr;
		for (size_t i = 0; i < nranges; i++) {
			if (addr < ranges[i].paddr || addr - ranges[i].paddr >= ranges[i].length)
				continue;
			if (ranges[i].kind == HIBERNATE_MEMORY_RESERVED)
				return (false);
			next = MIN(end, ranges[i].paddr + ranges[i].length);
			break;
		}
		if (next == addr)
			return (false);
	}
	return (true);
}

static int
check_final_map(const struct hibernate_image *image,
    const struct hibernate_memory_range *ranges, size_t nranges)
{
	for (uint32_t i = 0; i < image->nsegments; i++)
		if (!resume_range_safe(ranges, nranges, image->segments[i].paddr, image->segments[i].length))
			return (ENXIO);
	for (uint32_t i = 0; i < image->nchunks; i++)
		if (!resume_range_safe(ranges, nranges, image->chunks[i].phys_addr,
		    image->chunks[i].page_count * HPAGE))
			return (ENXIO);
	return (0);
}

static int
get_map(void *map, struct hibernate_memory_range *ranges, size_t *nranges,
    UINTN *key)
{
	UINTN size = HIBER_MAP_SIZE, dsz;
	UINT32 version;
	EFI_STATUS status;

	*nranges = HIBER_MAP_SIZE / sizeof(EFI_MEMORY_DESCRIPTOR);
	status = BS->GetMemoryMap(&size, map, key, &dsz, &version);
	if (EFI_ERROR(status) || size > HIBER_MAP_SIZE)
		return (EIO);
	return (hibernate_firmware_ranges(map, size, dsz, ranges, nranges));
}

static bool
hiber_secure_boot(void)
{
	EFI_GUID global = EFI_GLOBAL_VARIABLE;
	uint8_t secure = 0;
	size_t size = sizeof(secure);
	EFI_STATUS status;

	status = efi_getenv(&global, "SecureBoot", &secure, &size);
	return ((status != EFI_SUCCESS && status != EFI_NOT_FOUND) ||
	    (status == EFI_SUCCESS && (size != sizeof(secure) || secure != 0)));
}

/* A firmware boot option may have connected only the boot disk. Discover
 * separate PCI storage controllers before the EFI block-device list is built. */
void
hibernate_connect_storage(void)
{
	EFI_GUID pci_guid = EFI_PCI_IO_PROTOCOL_GUID;
	struct hibernate_resume_request request;
	EFI_PCI_IO_PROTOCOL *pci;
	EFI_HANDLE *handles = NULL;
	UINTN count = 0;
	size_t size = sizeof(request);
	uint8_t class;
	EFI_STATUS status;

	status = efi_freebsd_getenv(HIBERNATE_RESUME_VARIABLE, &request, &size);
	if (status != EFI_SUCCESS || size != sizeof(request) ||
	    (request.version != HIBERNATE_RESUME_VERSION &&
	    request.version != HIBERNATE_RESUME_TRANSACTION_VERSION &&
	    request.version != HIBERNATE_RESUME_TOPOLOGY_VERSION) ||
	    hiber_secure_boot())
		return;
	status = BS->LocateHandleBuffer(ByProtocol, &pci_guid, NULL, &count, &handles);
	if (EFI_ERROR(status))
		return;
	for (UINTN i = 0; i < count; i++) {
		if (EFI_ERROR(OpenProtocolByHandle(handles[i], &pci_guid, (void **)&pci)) ||
		    EFI_ERROR(pci->Pci.Read(pci, EfiPciIoWidthUint8, 0x0b, 1, &class)) ||
		    class != 0x01) /* Mass storage controller. */
			continue;
		(void)BS->ConnectController(handles[i], NULL, NULL, TRUE);
	}
	BS->FreePool(handles);
}

static bool
hiber_location(int argc, char *argv[], unsigned int *unit, unsigned int *index)
{
	unsigned long value;
	char *end;

	if (argc != 3)
		return (false);
	value = strtoul(argv[1], &end, 10);
	if (*end != '\0' || end == argv[1] || value > INT_MAX)
		return (false);
	*unit = value;
	value = strtoul(argv[2], &end, 10);
	if (*end != '\0' || end == argv[2] || value == 0 || value > INT_MAX)
		return (false);
	*index = value;
	return (true);
}

static bool
hiber_request_matches(const struct hibernate_resume_request *request,
    const struct hibernate_disk *disk, const struct hibernate_image *image)
{
	static const uint8_t zero[32];
	bool transactional;

	transactional = memcmp(image->transaction, zero, sizeof(zero)) != 0;
	if (request == NULL)
		return (!transactional);
	if (memcmp(request->partition_id, disk->partition_id, sizeof(disk->partition_id)) != 0)
		return (false);
	if (transactional)
		return ((request->version == HIBERNATE_RESUME_TRANSACTION_VERSION ||
		    request->version == HIBERNATE_RESUME_TOPOLOGY_VERSION) &&
		    memcmp(request->transaction, image->transaction, sizeof(image->transaction)) == 0);
	return (request->version == HIBERNATE_RESUME_VERSION &&
	    memcmp(request->digest, image->digest, sizeof(image->digest)) == 0);
}

struct hibernate_pci_endpoint {
	uint32_t address;
	uint8_t express;
};

struct hibernate_pci_state {
	struct hibernate_pci_endpoint *endpoints;
	size_t count;
	uint64_t timeout;
	struct hibernate_pci_fingerprint fingerprint;
};

/*
 * EFI PCI protocols disappear at ExitBootServices. Use configuration
 * mechanism 1 for the final fence and verify that it reaches every
 * endpoint before committing to the restore. Other PCI segments require
 * an ECAM handoff.
 */
static inline uint32_t
hiber_inl(uint16_t port)
{
	uint32_t value;

	__asm __volatile("inl %1,%0" : "=a"(value) : "Nd"(port));
	return (value);
}

static inline void
hiber_outl(uint16_t port, uint32_t value)
{
	__asm __volatile("outl %0,%1" :: "a"(value), "Nd"(port));
}

static uint16_t
hiber_pci_read16(uint32_t address, unsigned int reg)
{
	uint16_t value, port = 0xcfc + (reg & 2);

	hiber_outl(0xcf8, address | (reg & ~3U));
	__asm __volatile("inw %1,%0" : "=a"(value) : "Nd"(port));
	return (value);
}

static void
hiber_pci_write16(uint32_t address, unsigned int reg, uint16_t value)
{
	uint16_t port = 0xcfc + (reg & 2);

	hiber_outl(0xcf8, address | (reg & ~3U));
	__asm __volatile("outw %0,%1" :: "a"(value), "Nd"(port));
}

static uint64_t
hiber_tsc(void)
{
	uint32_t lo, hi;

	__asm __volatile("lfence; rdtsc" : "=a"(lo), "=d"(hi));
	return ((uint64_t)hi << 32 | lo);
}

static int
hiber_pci_express(EFI_PCI_IO_PROTOCOL *pci, uint8_t *express)
{
	uint16_t status;
	uint8_t cap, entry[2];
	uint64_t seen = 0;

	*express = 0;
	if (EFI_ERROR(pci->Pci.Read(pci, EfiPciIoWidthUint16, PCIR_STATUS, 1, &status)))
		return (EIO);
	if ((status & PCIM_STATUS_CAPPRESENT) == 0)
		return (0);
	if (EFI_ERROR(pci->Pci.Read(pci, EfiPciIoWidthUint8, PCIR_CAP_PTR, 1, &cap)))
		return (EIO);
	while (cap != 0) {
		cap &= ~3;
		if (cap < 0x40 || (seen & (UINT64_C(1) << (cap / 4))) != 0)
			return (EINVAL);
		seen |= UINT64_C(1) << (cap / 4);
		if (EFI_ERROR(pci->Pci.Read(pci, EfiPciIoWidthUint8, cap, 2, entry)))
			return (EIO);
		if (entry[0] == PCIY_EXPRESS) {
			if (cap + PCIER_DEVICE_STA + 2 > 256)
				return (EINVAL);
			*express = cap;
			return (0);
		}
		cap = entry[1];
	}
	return (0);
}

static int
hiber_pci_collect(struct hibernate_pci_state *state)
{
	EFI_GUID guid = EFI_PCI_IO_PROTOCOL_GUID;
	EFI_HANDLE *handles = NULL;
	EFI_PCI_IO_PROTOCOL *pci;
	UINTN count, segment, bus, slot, function;
	uint32_t id, class, subsystem, saved_address, direct_id;
	uint8_t header;
	EFI_STATUS status;
	int error = 0;

	status = BS->LocateHandleBuffer(ByProtocol, &guid, NULL, &count, &handles);
	if (status == EFI_NOT_FOUND)
		return (0);
	if (EFI_ERROR(status))
		return (EIO);
	state->endpoints = calloc(count, sizeof(*state->endpoints));
	if (state->endpoints == NULL) {
		error = ENOMEM;
		goto out;
	}
	for (UINTN i = 0; i < count; i++) {
		if (EFI_ERROR(OpenProtocolByHandle(handles[i], &guid, (void **)&pci)) ||
		    EFI_ERROR(pci->Pci.Read(pci, EfiPciIoWidthUint8, PCIR_HDRTYPE, 1, &header))) {
			error = EIO;
			break;
		}
		if ((header & PCIM_HDRTYPE) != PCIM_HDRTYPE_NORMAL)
			continue;
		if (EFI_ERROR(pci->GetLocation(pci, &segment, &bus, &slot, &function)) ||
		    segment != 0 || bus > 255 || slot > 31 || function > 7 ||
		    EFI_ERROR(pci->Pci.Read(pci, EfiPciIoWidthUint32, PCIR_VENDOR, 1, &id)) ||
		    EFI_ERROR(pci->Pci.Read(pci, EfiPciIoWidthUint32, PCIR_REVID, 1, &class)) ||
		    EFI_ERROR(pci->Pci.Read(pci, EfiPciIoWidthUint32, PCIR_SUBVEND_0, 1, &subsystem)) ||
		    id == UINT32_MAX || class == UINT32_MAX) {
			error = EIO;
			break;
		}
		struct hibernate_pci_endpoint *endpoint = &state->endpoints[state->count];

		endpoint->address = 0x80000000U | ((uint32_t)bus << 16) |
		    ((uint32_t)slot << 11) | ((uint32_t)function << 8);
		saved_address = hiber_inl(0xcf8);
		hiber_outl(0xcf8, endpoint->address);
		direct_id = hiber_inl(0xcfc);
		hiber_outl(0xcf8, saved_address);
		if (direct_id != id) {
			error = ENOTSUP;
			break;
		}
		error = hiber_pci_express(pci, &endpoint->express);
		if (error != 0)
			break;
		hibernate_pci_add(&state->fingerprint, segment, bus, slot, function,
		    id, class, subsystem);
		state->count++;
	}
	if (error == 0 && state->count != 0) {
		uint64_t start = hiber_tsc(), elapsed;

		BS->Stall(1000);
		elapsed = hiber_tsc() - start;
		if (elapsed == 0 || elapsed > UINT64_MAX / 1000)
			error = EIO;
		else
			state->timeout = elapsed * 1000;
	}
out:
	BS->FreePool(handles);
	return (error);
}

/*
 * Wait until all firmware ExitBootServices callbacks have completed, since
 * some storage drivers need DMA to shut down. Fence it before copying any
 * staged pages over the firmware's former buffers.
 */
static int
hiber_pci_fence(const struct hibernate_pci_state *state)
{
	uint16_t command, status;
	uint64_t start;

	for (size_t i = 0; i < state->count; i++) {
		const struct hibernate_pci_endpoint *endpoint = &state->endpoints[i];

		command = hiber_pci_read16(endpoint->address, PCIR_COMMAND);
		if (command == UINT16_MAX)
			return (EIO);
		command &= ~PCIM_CMD_BUSMASTEREN;
		hiber_pci_write16(endpoint->address, PCIR_COMMAND, command);
		command = hiber_pci_read16(endpoint->address, PCIR_COMMAND);
		if (command == UINT16_MAX || (command & PCIM_CMD_BUSMASTEREN) != 0)
			return (EIO);
		if (endpoint->express == 0)
			continue;
		start = hiber_tsc();
		for (;;) {
			status = hiber_pci_read16(endpoint->address,
			    endpoint->express + PCIER_DEVICE_STA);
			if (status == UINT16_MAX)
				return (EIO);
			if ((status & PCIEM_STA_TRANSACTION_PND) == 0)
				break;
			if (hiber_tsc() - start >= state->timeout)
				return (ETIMEDOUT);
			__asm __volatile("pause");
		}
	}
	return (0);
}

static void
resume_after_exit(struct hibernate_handoff *handoff,
    void (*entry)(struct hibernate_handoff *),
    const struct hibernate_pci_state *pci) __dead2;

static void
resume_after_exit(struct hibernate_handoff *handoff,
    void (*entry)(struct hibernate_handoff *), const struct hibernate_pci_state *pci)
{
	__asm __volatile("cli" ::: "memory");
	if (hiber_pci_fence(pci) == 0)
		entry(handoff);
	RS->ResetSystem(EfiResetCold, EFI_ABORTED, 0, NULL);
	for (;;)
		__asm __volatile("cli; hlt");
}

static int
hiber_resume(unsigned int unit, unsigned int index, const struct hibernate_resume_request *request)
{
	struct hibernate_disk disk = {0};
	struct hibernate_image_io io = { .arg = &disk, .read = hiber_disk_read,
	    .write = hiber_disk_write, .flush = hiber_disk_flush };
	struct hibernate_workspace work = {0};
	struct hibernate_pci_state pci = {0};
	uint8_t fingerprint[HIBERNATE_PCI_FINGERPRINT_SIZE];
	struct hibernate_image *image = NULL;
	struct hibernate_restore_span *spans = NULL;
	struct hibernate_memory_range *ranges = NULL;
	struct hibernate_handoff *handoff;
	void (*entry)(struct hibernate_handoff *);
	void *map = NULL, *scratch = NULL;
	size_t nspans = HIBER_MAX_SPANS, nranges, reserved_spans = 0;
	uint64_t staged_bytes = 0;
	UINTN key;
	int error;
	bool nx, reserved_work = false;
	const char *phase = "storage";

	/* An integrity digest alone does not authenticate a Secure Boot image. */
	if (hiber_secure_boot()) {
		command_errmsg = "hibernation resume requires authenticated images under Secure Boot";
		return (CMD_ERROR);
	}
	error = hiber_disk_open(&disk, unit, index);
	if (error != 0)
		goto out;
	io.size = disk.size;
	io.block_size = disk.block;
	phase = "loader allocation";
	image = malloc(sizeof(*image));
	scratch = malloc(HIBER_SCRATCH);
	map = malloc(HIBER_MAP_SIZE);
	ranges = malloc((HIBER_MAP_SIZE / sizeof(EFI_MEMORY_DESCRIPTOR)) * sizeof(*ranges));
	spans = malloc(HIBER_MAX_SPANS * sizeof(*spans));
	if (image == NULL || scratch == NULL || map == NULL || ranges == NULL || spans == NULL) {
		error = ENOMEM;
		goto out;
	}
	phase = "image verification";
	error = hibernate_image_verify(&io, image, scratch, HIBER_SCRATCH);
	if (error != 0)
		goto out;
	if (!hiber_request_matches(request, &disk, image)) {
		error = EAUTH;
		goto out;
	}
	if (hibernate_hardware_signature() != image->hardware_signature) {
		error = ENXIO;
		goto out;
	}
	phase = "PCI endpoint identity";
	error = hiber_pci_collect(&pci);
	if (error != 0)
		goto out;
	if (request != NULL && request->version == HIBERNATE_RESUME_TOPOLOGY_VERSION) {
		hibernate_pci_finish(&pci.fingerprint, request->transaction, fingerprint);
		if (memcmp(fingerprint, request->transaction + HIBERNATE_PCI_NONCE_SIZE,
		    sizeof(fingerprint)) != 0) {
			error = ENXIO;
			goto out;
		}
	}
	error = hiber_cpu_check(image, &work, &nx);
	if (error != 0)
		goto out;
	/* AllocatePages itself may grow the firmware's memory-map bookkeeping.
	 * Refresh the plan if an allocation encounters a newly occupied page.
	 * Reserve high target ranges first, and leave unused spare RAM free
	 * for firmware Block I/O. No image bytes are loaded until all ranges
	 * have been reserved successfully. */
	for (unsigned int retry = 0; retry < 4; retry++) {
		phase = "restore planning";
		error = get_map(map, ranges, &nranges, &key);
		if (error != 0)
			goto out;
		nspans = HIBER_MAX_SPANS;
		error = hibernate_image_restore_plan(image, ranges, nranges,
		    HIBER_WORKSPACE, &work.base, spans, &nspans);
		if (error != 0)
			goto out;
		phase = "restore reservation";
		error = reserve_range(work.base, HIBER_WORKSPACE);
		if (error == 0) {
			reserved_work = true;
			while (reserved_spans < nspans) {
				const struct hibernate_restore_span *span =
				    &spans[nspans - reserved_spans - 1];

				error = reserve_range(span->load_addr, span->length);
				if (error != 0)
					break;
				reserved_spans++;
			}
		}
		if (error == 0)
			break;
		while (reserved_spans != 0) {
			const struct hibernate_restore_span *span =
			    &spans[nspans - reserved_spans];

			reserved_spans--;
			if (EFI_ERROR(BS->FreePages(span->load_addr,
			    span->length / HPAGE)))
				goto out;
		}
		if (reserved_work) {
			reserved_work = false;
			if (EFI_ERROR(BS->FreePages(work.base, HIBER_WORKSPACE / HPAGE)))
				goto out;
		}
	}
	if (error != 0)
		goto out;
	phase = "image loading";
	error = hibernate_image_load(&io, image, spans, nspans, write_ram, NULL,
	    scratch, HIBER_SCRATCH);
	if (error != 0)
		goto out;
	work.next = work.base;
	work.end = work.base + HIBER_WORKSPACE;
	phase = "trampoline setup";
	error = prepare_handoff(&work, image, spans, nspans, nx, &handoff, &entry);
	if (error != 0)
		goto out;
	error = get_map(map, ranges, &nranges, &key);
	if (error == 0)
		error = check_final_map(image, ranges, nranges);
	if (error != 0)
		goto out;
	for (size_t i = 0; i < nspans; i++)
		if (spans[i].target != spans[i].load_addr)
			staged_bytes += spans[i].length;
	printf("Restoring verified hibernation image (%ju bytes, %zu spans, %ju staged bytes)\n",
	    (uintmax_t)image->image_length, nspans, (uintmax_t)staged_bytes);
	error = hibernate_image_consume(&io, image, scratch, HIBER_SCRATCH);
	if (error != 0)
		goto out;

	/*
	 * The commit has been consumed. No return to ordinary loader activity
	 * is permitted after attempting ExitBootServices. Retry only with the
	 * preallocated memory map, as required by UEFI.
	 */
	for (unsigned int retry = 0; retry < 3; retry++) {
		if (get_map(map, ranges, &nranges, &key) != 0 ||
		    check_final_map(image, ranges, nranges) != 0)
			break;
		if (!EFI_ERROR(efi_exit_boot_services(key)))
			resume_after_exit(handoff, entry, &pci);
	}
	RS->ResetSystem(EfiResetCold, EFI_ABORTED, 0, NULL);
	for (;;)
		__asm __volatile("cli; hlt");
out:
	for (size_t i = nspans - reserved_spans; i < nspans; i++)
		BS->FreePages(spans[i].load_addr, spans[i].length / HPAGE);
	if (reserved_work)
		BS->FreePages(work.base, HIBER_WORKSPACE / HPAGE);
	free(spans);
	free(ranges);
	free(map);
	free(scratch);
	free(image);
	free(pci.endpoints);
	free(disk.bounce);
	printf("Hibernation resume failed before handoff (%d), %s\n", error, phase);
	return (CMD_ERROR);
}

COMMAND_SET(hibernate_resume, "hibernate_resume",
    "consume and restore a committed image on a dedicated GPT partition", command_hibernate_resume);

static int
command_hibernate_resume(int argc, char *argv[])
{
	unsigned int unit, index;

	if (!hiber_location(argc, argv, &unit, &index)) {
		command_errmsg = "usage: hibernate_resume <disk-unit> <GPT-partition-index>";
		return (CMD_ERROR);
	}
	return (hiber_resume(unit, index, NULL));
}

COMMAND_SET(hibernate_arm, "hibernate_arm",
    "request restoration of a committed image on the next EFI boot", command_hibernate_arm);

static int
command_hibernate_arm(int argc, char *argv[])
{
	struct hibernate_disk disk = {0};
	struct hibernate_image_io io = { .arg = &disk, .read = hiber_disk_read };
	struct hibernate_resume_request request = { .version = HIBERNATE_RESUME_VERSION };
	struct hibernate_image *image = NULL;
	EFI_GUID guid = FREEBSD_BOOT_VAR_GUID;
	void *scratch = NULL;
	unsigned int unit, index;
	int error;

	if (!hiber_location(argc, argv, &unit, &index)) {
		command_errmsg = "usage: hibernate_arm <disk-unit> <GPT-partition-index>";
		return (CMD_ERROR);
	}
	if (hiber_secure_boot()) {
		command_errmsg = "hibernation resume requires authenticated images under Secure Boot";
		return (CMD_ERROR);
	}
	error = hiber_disk_open(&disk, unit, index);
	if (error != 0)
		goto out;
	if (memcmp(disk.partition_id, request.partition_id, sizeof(disk.partition_id)) == 0) {
		error = EINVAL;
		goto out;
	}
	io.size = disk.size;
	io.block_size = disk.block;
	image = malloc(sizeof(*image));
	scratch = malloc(HIBER_SCRATCH);
	if (image == NULL || scratch == NULL) {
		error = ENOMEM;
		goto out;
	}
	error = hibernate_image_verify(&io, image, scratch, HIBER_SCRATCH);
	if (error == 0 && !hiber_request_matches(NULL, &disk, image))
		error = EAUTH;
	if (error == 0 && hibernate_hardware_signature() != image->hardware_signature)
		error = ENXIO;
	if (error != 0)
		goto out;
	memcpy(request.partition_id, disk.partition_id, sizeof(request.partition_id));
	memcpy(request.digest, image->digest, sizeof(request.digest));
	if (EFI_ERROR(efi_setenv(&guid, HIBERNATE_RESUME_VARIABLE,
	    EFI_VARIABLE_NON_VOLATILE | EFI_VARIABLE_BOOTSERVICE_ACCESS |
	    EFI_VARIABLE_RUNTIME_ACCESS, &request, sizeof(request))))
		error = EIO;
out:
	free(scratch);
	free(image);
	free(disk.bounce);
	if (error != 0) {
		printf("Unable to arm hibernation resume (%d)\n", error);
		return (CMD_ERROR);
	}
	printf("Hibernation resume armed for the next EFI boot\n");
	return (CMD_OK);
}

void
hibernate_auto_resume(void)
{
	struct hibernate_resume_request request;
	const uint8_t zero[16] = {0};
	size_t size = sizeof(request);
	unsigned int unit, index;
	EFI_STATUS status;
	int error;

	status = efi_freebsd_getenv(HIBERNATE_RESUME_VARIABLE, &request, &size);
	if (status == EFI_NOT_FOUND)
		return;
	if (status != EFI_SUCCESS && status != EFI_BUFFER_TOO_SMALL) {
		printf("Unable to read the hibernation resume request\n");
		return;
	}
	/* Consume the boot request before inspecting or changing the disk. */
	if (EFI_ERROR(efi_freebsd_delenv(HIBERNATE_RESUME_VARIABLE))) {
		printf("Unable to consume the hibernation resume request\n");
		return;
	}
	if (status != EFI_SUCCESS || size != sizeof(request) ||
	    (request.version != HIBERNATE_RESUME_VERSION &&
	    request.version != HIBERNATE_RESUME_TRANSACTION_VERSION &&
	    request.version != HIBERNATE_RESUME_TOPOLOGY_VERSION) || request.reserved != 0 ||
	    memcmp(request.partition_id, zero, sizeof(zero)) == 0) {
		printf("Invalid hibernation resume request\n");
		return;
	}
	error = hiber_find_partition(request.partition_id, &unit, &index);
	if (error != 0) {
		printf("Unable to locate a unique hibernation partition (%d)\n", error);
		return;
	}
	printf("Attempting one-shot hibernation resume from disk%up%u\n", unit, index);
	if (hiber_resume(unit, index, &request) != CMD_OK)
		printf("Hibernation resume request failed\n");
}
