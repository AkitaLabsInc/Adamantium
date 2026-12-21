/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Bounded, block-aligned hibernation image I/O. The ELF payload follows the
 * FreeBSD Foundation's amd64 hibernation prototype metadata format.
 */
#include <sys/param.h>
#include <sys/elf64.h>
#include <sys/errno.h>
#ifdef _KERNEL
#include <sys/systm.h>
#else
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#endif

#include <crypto/sha2/sha256.h>
#include <machine/hibernate_image.h>

#define HPAGE HIBERNATE_IMAGE_PAGE_SIZE
#define PHYS_LIMIT (UINT64_C(1) << 52)

static bool
physical_range(uint64_t addr, uint64_t length)
{
	return (length != 0 && ((addr | length) & (HPAGE - 1)) == 0 &&
	    addr < PHYS_LIMIT && length <= PHYS_LIMIT - addr);
}

static bool
overlaps(uint64_t a, uint64_t alen, uint64_t b, uint64_t blen)
{
	return (a < b + blen && b < a + alen);
}

static int
check_plan(const struct hibernate_image *image)
{
	const struct hibernate_image_segment *seg;
	const struct hibernate_chunk_desc *chunk;
	uint64_t length, end = 0, cr3, kernel_min;
	bool page_table = false, low_trampoline = false;

	if (image->nsegments == 0 || image->nsegments > HIBERNATE_IMAGE_SEGMENTS ||
	    image->nchunks == 0 || image->nchunks > HCB_MAX_CHUNKS)
		return (EINVAL);
	/* Long-mode paging and a canonical saved kernel entry/stack are required. */
	if ((image->pcb.cr0 & 0x80000001) != 0x80000001 ||
	    (image->pcb.cr4 & 0x20) == 0)
		return (EINVAL);
	kernel_min = (image->pcb.cr4 & 0x1000) != 0 ?
	    UINT64_C(0xff00000000000000) : UINT64_C(0xffff800000000000);
	if (image->pcb.rip < kernel_min || image->pcb.rsp < kernel_min ||
	    image->pcb.r12 < kernel_min)
		return (EINVAL);
	cr3 = image->pcb.cr3 & ~UINT64_C(0xfff);
	for (uint32_t i = 0; i < image->nsegments; i++) {
		seg = &image->segments[i];
		if (!physical_range(seg->paddr, seg->length) || seg->paddr < end)
			return (EINVAL);
		end = seg->paddr + seg->length;
		if (cr3 >= seg->paddr && cr3 < end)
			page_table = true;
	}
	for (uint32_t i = 0; i < image->nchunks; i++) {
		chunk = &image->chunks[i];
		if (chunk->page_count > PHYS_LIMIT / HPAGE)
			return (EINVAL);
		length = chunk->page_count * HPAGE;
		if (!physical_range(chunk->phys_addr, length) || chunk->phys_addr == 0)
			return (EINVAL);
		if (chunk->phys_addr + length <= UINT64_C(1) << 32)
			low_trampoline = true;
		for (uint32_t j = 0; j < image->nsegments; j++) {
			seg = &image->segments[j];
			if (overlaps(chunk->phys_addr, length, seg->paddr, seg->length))
				return (EINVAL);
		}
		for (uint32_t j = 0; j < i; j++)
			if (overlaps(chunk->phys_addr, length, image->chunks[j].phys_addr,
			    image->chunks[j].page_count * HPAGE))
				return (EINVAL);
	}
	return (page_table && low_trampoline ? 0 : EINVAL);
}

static int
layout(struct hibernate_image *image)
{
	uint64_t offset;
	int error;

	error = check_plan(image);
	if (error != 0)
		return (error);
	offset = sizeof(Elf64_Ehdr) + (image->nsegments + 2) * sizeof(Elf64_Phdr) +
	    hcb_size_spec(image->nchunks) + sizeof(image->pcb);
	offset = roundup2(offset, HPAGE);
	for (uint32_t i = 0; i < image->nsegments; i++) {
		image->segments[i].offset = offset;
		if (image->segments[i].length > UINT64_MAX - offset)
			return (EOVERFLOW);
		offset += image->segments[i].length;
	}
	image->image_length = offset;
	return (0);
}

static bool
valid_io(const struct hibernate_image_io *io, size_t scratch_size)
{
	return (io != NULL && io->size >= HIBERNATE_IMAGE_OFFSET &&
	    io->block_size >= 512 && io->block_size <= HPAGE && powerof2(io->block_size) &&
	    scratch_size >= HPAGE && scratch_size % HPAGE == 0);
}

static bool
separate_scratch(const struct hibernate_image *image, const void *scratch, size_t size)
{
	uintptr_t a = (uintptr_t)image, b = (uintptr_t)scratch;

	return (a <= UINTPTR_MAX - sizeof(*image) && b <= UINTPTR_MAX - size &&
	    (a + sizeof(*image) <= b || b + size <= a));
}

struct image_stream {
	const struct hibernate_image_io *io;
	uint8_t *buf;
	size_t size, used;
	uint64_t offset;
	SHA256_CTX sha;
};

static bool
has_transaction(const uint8_t transaction[32])
{
	static const uint8_t zero[32];

	return (memcmp(transaction, zero, sizeof(zero)) != 0);
}

static bool
valid_commit_version(const struct hibernate_image_commit *commit)
{
	return (commit->version == HIBERNATE_IMAGE_VERSION ||
	    (commit->version == HIBERNATE_IMAGE_TRANSACTION_VERSION &&
	    has_transaction(commit->transaction)));
}

static void
image_hash_init(SHA256_CTX *sha, const struct hibernate_image_commit *commit)
{
	SHA256_Init(sha);
	if (commit->version == HIBERNATE_IMAGE_TRANSACTION_VERSION)
		SHA256_Update(sha, commit->transaction, sizeof(commit->transaction));
}

static int
stream_flush(struct image_stream *stream)
{
	int error;

	if (stream->used == 0)
		return (0);
	if (stream->used % stream->io->block_size != 0)
		return (EINVAL);
	error = stream->io->write(stream->io->arg, stream->offset, stream->buf, stream->used);
	if (error != 0)
		return (error);
	SHA256_Update(&stream->sha, stream->buf, stream->used);
	stream->offset += stream->used;
	stream->used = 0;
	return (0);
}

static int
stream_append(struct image_stream *stream, const void *data, size_t length)
{
	const uint8_t *p = data;
	int error;

	while (length != 0) {
		size_t n = MIN(stream->size - stream->used, length);
		memcpy(stream->buf + stream->used, p, n);
		stream->used += n;
		p += n;
		length -= n;
		if (stream->used == stream->size && (error = stream_flush(stream)) != 0)
			return (error);
	}
	return (0);
}

static int
write_headers(struct image_stream *stream, const struct hibernate_image *image)
{
	static const uint8_t zeros[HPAGE];
	Elf64_Ehdr ehdr = {0};
	Elf64_Phdr phdr = {0};
	struct hibernate_cb hcb = { .version = HCB_VERSION,
	    .hardware_signature = image->hardware_signature, .chunk_count = image->nchunks };
	uint64_t metadata = sizeof(ehdr) + (image->nsegments + 2) * sizeof(phdr);
	uint64_t end;
	int error;

	memcpy(ehdr.e_ident, ELFMAG, SELFMAG);
	ehdr.e_ident[EI_CLASS] = ELFCLASS64;
	ehdr.e_ident[EI_DATA] = ELFDATA2LSB;
	ehdr.e_ident[EI_VERSION] = EV_CURRENT;
	ehdr.e_ident[EI_OSABI] = ELFOSABI_FREEBSD;
	ehdr.e_type = ET_FREEBSD_HIBERNATE_IMAGE;
	ehdr.e_machine = EM_X86_64;
	ehdr.e_version = EV_CURRENT;
	ehdr.e_ehsize = sizeof(ehdr);
	ehdr.e_phoff = sizeof(ehdr);
	ehdr.e_phentsize = sizeof(phdr);
	ehdr.e_phnum = image->nsegments + 2;
	error = stream_append(stream, &ehdr, sizeof(ehdr));
	if (error != 0)
		return (error);
	phdr.p_type = PT_FREEBSD_HIBERNATE_CB;
	phdr.p_flags = PF_R;
	phdr.p_offset = metadata;
	phdr.p_filesz = phdr.p_memsz = hcb_size_spec(image->nchunks);
	error = stream_append(stream, &phdr, sizeof(phdr));
	if (error != 0)
		return (error);
	phdr.p_type = PT_FREEBSD_HIBERNATE_PCB;
	phdr.p_offset += phdr.p_filesz;
	phdr.p_filesz = phdr.p_memsz = sizeof(image->pcb);
	end = phdr.p_offset + phdr.p_filesz;
	error = stream_append(stream, &phdr, sizeof(phdr));
	if (error != 0)
		return (error);
	for (uint32_t i = 0; i < image->nsegments; i++) {
		const struct hibernate_image_segment *seg = &image->segments[i];
		phdr = (Elf64_Phdr){ .p_type = PT_LOAD, .p_flags = PF_R,
		    .p_offset = seg->offset, .p_vaddr = seg->paddr, .p_paddr = seg->paddr,
		    .p_filesz = seg->length, .p_memsz = seg->length, .p_align = HPAGE };
		error = stream_append(stream, &phdr, sizeof(phdr));
		if (error != 0)
			return (error);
	}
	error = stream_append(stream, &hcb, sizeof(hcb));
	if (error == 0)
		error = stream_append(stream, image->chunks, image->nchunks * sizeof(image->chunks[0]));
	if (error == 0)
		error = stream_append(stream, &image->pcb, sizeof(image->pcb));
	if (error == 0)
		error = stream_append(stream, zeros, image->segments[0].offset - end);
	return (error == 0 ? stream_flush(stream) : error);
}

int
hibernate_image_write(const struct hibernate_image_io *io, struct hibernate_image *image,
    hibernate_memory_read_t *read_memory, void *memory_arg, void *scratch, size_t scratch_size)
{
	struct image_stream stream = { .io = io, .buf = scratch, .size = scratch_size,
	    .offset = HIBERNATE_IMAGE_OFFSET };
	struct hibernate_image_commit commit = {0};
	int error;

	if (image == NULL || read_memory == NULL || scratch == NULL ||
	    !valid_io(io, scratch_size) || !separate_scratch(image, scratch, scratch_size) ||
	    io->write == NULL || io->flush == NULL)
		return (EINVAL);
	error = layout(image);
	if (error != 0)
		return (error);
	if (image->image_length > io->size - HIBERNATE_IMAGE_OFFSET)
		return (ENOSPC);
	/* Invalidate an older image before modifying its contents. */
	memset(scratch, 0, io->block_size);
	error = io->write(io->arg, 0, scratch, io->block_size);
	if (error == 0)
		error = io->flush(io->arg);
	if (error != 0)
		return (error);
	commit.version = HIBERNATE_IMAGE_VERSION;
	if (has_transaction(image->transaction)) {
		commit.version = HIBERNATE_IMAGE_TRANSACTION_VERSION;
		memcpy(commit.transaction, image->transaction, sizeof(commit.transaction));
	}
	image_hash_init(&stream.sha, &commit);
	error = write_headers(&stream, image);
	if (error != 0)
		return (error);
	for (uint32_t i = 0; i < image->nsegments; i++) {
		const struct hibernate_image_segment *seg = &image->segments[i];
		for (uint64_t off = 0; off < seg->length;) {
			size_t n = MIN(seg->length - off, scratch_size);
			error = read_memory(memory_arg, seg->paddr + off, scratch, n);
			if (error != 0)
				return (error);
			stream.used = n;
			error = stream_flush(&stream);
			if (error != 0)
				return (error);
			off += n;
		}
	}
	error = io->flush(io->arg);
	if (error != 0)
		return (error);
	memcpy(commit.magic, HIBERNATE_IMAGE_MAGIC, sizeof(commit.magic));
	commit.block_size = io->block_size;
	commit.image_length = image->image_length;
	commit.hardware_signature = image->hardware_signature;
	SHA256_Final(commit.digest, &stream.sha);
	memset(scratch, 0, io->block_size);
	memcpy(scratch, &commit, sizeof(commit));
	error = io->write(io->arg, 0, scratch, io->block_size);
	if (error == 0)
		error = io->flush(io->arg);
	if (error != 0) {
		/* Best effort invalidation after a failed commit. */
		memset(scratch, 0, io->block_size);
		(void)io->write(io->arg, 0, scratch, io->block_size);
		(void)io->flush(io->arg);
	} else
		memcpy(image->digest, commit.digest, sizeof(image->digest));
	return (error);
}

int
hibernate_image_inspect(const struct hibernate_image_io *io, uint64_t base,
    uint64_t length, struct hibernate_image *image)
{
	Elf64_Ehdr ehdr;
	Elf64_Phdr phdr;
	struct hibernate_cb hcb;
	uint64_t expected, metadata;
	int error;

	if (io == NULL || io->read == NULL || image == NULL || base > io->size ||
	    length > io->size - base || length < sizeof(ehdr))
		return (EINVAL);
	memset(image, 0, sizeof(*image));
	error = io->read(io->arg, base, &ehdr, sizeof(ehdr));
	if (error != 0)
		return (error);
	if (memcmp(ehdr.e_ident, ELFMAG, SELFMAG) != 0 || ehdr.e_ident[EI_CLASS] != ELFCLASS64 ||
	    ehdr.e_ident[EI_DATA] != ELFDATA2LSB || ehdr.e_ident[EI_VERSION] != EV_CURRENT ||
	    ehdr.e_ident[EI_OSABI] != ELFOSABI_FREEBSD || ehdr.e_type != ET_FREEBSD_HIBERNATE_IMAGE ||
	    ehdr.e_machine != EM_X86_64 || ehdr.e_ehsize != sizeof(ehdr) || ehdr.e_phoff != sizeof(ehdr) ||
	    ehdr.e_phentsize != sizeof(phdr) || ehdr.e_phnum < 3 ||
	    ehdr.e_phnum > HIBERNATE_IMAGE_SEGMENTS + 2)
		return (EINVAL);
	metadata = sizeof(ehdr) + ehdr.e_phnum * sizeof(phdr);
	if (metadata > length || length - metadata < sizeof(hcb) + sizeof(image->pcb))
		return (EINVAL);
	error = io->read(io->arg, base + sizeof(ehdr), &phdr, sizeof(phdr));
	if (error != 0)
		return (error);
	if (phdr.p_type != PT_FREEBSD_HIBERNATE_CB || phdr.p_offset != metadata ||
	    phdr.p_filesz < sizeof(hcb) || phdr.p_filesz > length - metadata)
		return (EINVAL);
	error = io->read(io->arg, base + metadata, &hcb, sizeof(hcb));
	if (error != 0)
		return (error);
	if (hcb.version != HCB_VERSION || hcb.chunk_count == 0 ||
	    hcb.chunk_count > HCB_MAX_CHUNKS || phdr.p_filesz != hcb_size_spec(hcb.chunk_count))
		return (EINVAL);
	image->nchunks = hcb.chunk_count;
	image->hardware_signature = hcb.hardware_signature;
	error = io->read(io->arg, base + metadata + sizeof(hcb), image->chunks,
	    image->nchunks * sizeof(image->chunks[0]));
	if (error != 0)
		return (error);
	metadata += phdr.p_filesz;
	error = io->read(io->arg, base + sizeof(ehdr) + sizeof(phdr), &phdr, sizeof(phdr));
	if (error != 0)
		return (error);
	if (phdr.p_type != PT_FREEBSD_HIBERNATE_PCB || phdr.p_offset != metadata ||
	    phdr.p_filesz != sizeof(image->pcb) || phdr.p_filesz > length - metadata)
		return (EINVAL);
	error = io->read(io->arg, base + metadata, &image->pcb, sizeof(image->pcb));
	if (error != 0)
		return (error);
	expected = roundup2(metadata + sizeof(image->pcb), HPAGE);
	image->nsegments = ehdr.e_phnum - 2;
	for (uint32_t i = 0; i < image->nsegments; i++) {
		error = io->read(io->arg, base + sizeof(ehdr) + (i + 2) * sizeof(phdr), &phdr, sizeof(phdr));
		if (error != 0)
			return (error);
		if (phdr.p_type != PT_LOAD || phdr.p_align != HPAGE || phdr.p_offset != expected ||
		    phdr.p_filesz != phdr.p_memsz || expected > length || phdr.p_filesz > length - expected)
			return (EINVAL);
		image->segments[i] = (struct hibernate_image_segment){ phdr.p_paddr, phdr.p_filesz, expected };
		expected += phdr.p_filesz;
	}
	image->image_length = expected;
	if (expected != length)
		return (EINVAL);
	return (check_plan(image));
}

int
hibernate_image_verify(const struct hibernate_image_io *io, struct hibernate_image *image,
    void *scratch, size_t scratch_size)
{
	struct hibernate_image_commit commit;
	SHA256_CTX sha;
	uint8_t digest[32];
	int error;

	if (image == NULL || scratch == NULL || !valid_io(io, scratch_size) ||
	    !separate_scratch(image, scratch, scratch_size) || io->read == NULL)
		return (EINVAL);
	error = io->read(io->arg, 0, &commit, sizeof(commit));
	if (error != 0)
		return (error);
	if (memcmp(commit.magic, HIBERNATE_IMAGE_MAGIC, sizeof(commit.magic)) != 0 ||
	    !valid_commit_version(&commit) || commit.block_size != io->block_size ||
	    commit.image_length > io->size - HIBERNATE_IMAGE_OFFSET)
		return (EINVAL);
	error = hibernate_image_inspect(io, HIBERNATE_IMAGE_OFFSET, commit.image_length, image);
	if (error != 0 || image->hardware_signature != commit.hardware_signature)
		return (error != 0 ? error : EINVAL);
	image_hash_init(&sha, &commit);
	for (uint64_t off = 0; off < commit.image_length;) {
		size_t n = MIN(commit.image_length - off, scratch_size);
		error = io->read(io->arg, HIBERNATE_IMAGE_OFFSET + off, scratch, n);
		if (error != 0)
			return (error);
		SHA256_Update(&sha, scratch, n);
		off += n;
	}
	SHA256_Final(digest, &sha);
	if (memcmp(digest, commit.digest, sizeof(digest)) != 0)
		return (EIO);
	memcpy(image->digest, digest, sizeof(digest));
	if (commit.version == HIBERNATE_IMAGE_TRANSACTION_VERSION)
		memcpy(image->transaction, commit.transaction, sizeof(image->transaction));
	return (0);
}

static const struct hibernate_memory_range *
memory_range_at(const struct hibernate_memory_range *ranges, size_t nranges,
    uint64_t addr)
{
	for (size_t i = 0; i < nranges; i++)
		if (addr >= ranges[i].paddr && addr - ranges[i].paddr < ranges[i].length)
			return (&ranges[i]);
	return (NULL);
}

static int
memory_coverage(const struct hibernate_memory_range *ranges, size_t nranges,
    uint64_t addr, uint64_t length, bool reserve, uint64_t *staging)
{
	uint64_t end = addr + length, next;
	const struct hibernate_memory_range *range;

	while (addr < end) {
		range = memory_range_at(ranges, nranges, addr);
		if (range == NULL || range->kind == HIBERNATE_MEMORY_RESERVED ||
		    (reserve && range->kind != HIBERNATE_MEMORY_FREE))
			return (ENXIO);
		next = MIN(end, range->paddr + range->length);
		if (range->kind == HIBERNATE_MEMORY_STAGING)
			*staging += (next - addr) / HPAGE;
		addr = next;
	}
	return (0);
}

int
hibernate_image_check_memory(const struct hibernate_image *image,
    const struct hibernate_memory_range *ranges, size_t nranges, uint64_t *staging)
{
	uint64_t available = 0;
	int error;

	if (image == NULL || ranges == NULL || staging == NULL || nranges == 0)
		return (EINVAL);
	*staging = 0;
	error = check_plan(image);
	if (error != 0)
		return (error);
	for (size_t i = 0; i < nranges; i++) {
		if (!physical_range(ranges[i].paddr, ranges[i].length) ||
		    ranges[i].kind > HIBERNATE_MEMORY_RESERVED)
			return (EINVAL);
		for (size_t j = 0; j < i; j++)
			if (overlaps(ranges[i].paddr, ranges[i].length, ranges[j].paddr, ranges[j].length))
				return (EINVAL);
	}
	for (uint32_t i = 0; i < image->nsegments; i++) {
		error = memory_coverage(ranges, nranges, image->segments[i].paddr,
		    image->segments[i].length, false, staging);
		if (error != 0)
			return (error);
	}
	for (uint32_t i = 0; i < image->nchunks; i++) {
		error = memory_coverage(ranges, nranges, image->chunks[i].phys_addr,
		    image->chunks[i].page_count * HPAGE, true, staging);
		if (error != 0)
			return (error);
		available += image->chunks[i].page_count;
	}
	/* Retain at least one page for the final restore trampoline itself. */
	return (*staging >= available ? ENOSPC : 0);
}

int
hibernate_image_restore_plan(const struct hibernate_image *image,
    const struct hibernate_memory_range *ranges, size_t nranges,
    size_t workspace_size, uint64_t *workspace, struct hibernate_restore_span *spans,
    size_t *nspans)
{
	const struct hibernate_image_segment *seg;
	const struct hibernate_memory_range *range, *load_range;
	uint64_t staging, available, addr, next, load_addr, length, used = 0;
	uint64_t work_offset = 0, chunk_end;
	size_t count = 0, capacity;
	uint32_t work_chunk, chunk = 0;
	int error;

	if (workspace == NULL || spans == NULL || nspans == NULL ||
	    workspace_size == 0 || workspace_size % HPAGE != 0)
		return (EINVAL);
	capacity = *nspans;
	*nspans = 0;
	*workspace = 0;
	error = hibernate_image_check_memory(image, ranges, nranges, &staging);
	if (error != 0)
		return (error);
	available = 0;
	work_chunk = image->nchunks;
	for (uint32_t i = 0; i < image->nchunks; i++) {
		const struct hibernate_chunk_desc *c = &image->chunks[i];

		available += c->page_count;
		if (work_chunk != image->nchunks)
			continue;
		chunk_end = MIN(c->phys_addr + c->page_count * HPAGE,
		    UINT64_C(1) << 32);
		for (addr = c->phys_addr; addr < chunk_end; addr = next) {
			range = memory_range_at(ranges, nranges, addr);
			next = MIN(chunk_end, range->paddr + range->length);
			if (next - addr >= workspace_size) {
				work_chunk = i;
				work_offset = addr - c->phys_addr;
				break;
			}
		}
	}
	if (work_chunk == image->nchunks || workspace_size / HPAGE > available - staging)
		return (ENOSPC);
	*workspace = image->chunks[work_chunk].phys_addr + work_offset;
	for (uint32_t i = 0; i < image->nsegments; i++) {
		seg = &image->segments[i];
		for (addr = seg->paddr; addr < seg->paddr + seg->length; addr = next) {
			range = memory_range_at(ranges, nranges, addr);
			/* All target ranges were checked above. */
			next = MIN(seg->paddr + seg->length, range->paddr + range->length);
			load_addr = addr;
			if (range->kind == HIBERNATE_MEMORY_STAGING) {
				/* Allocate staged data from spare pages, excluding the workspace. */
				for (; chunk < image->nchunks; chunk++, used = 0) {
					if (chunk == work_chunk && used == work_offset)
						used += workspace_size;
					length = image->chunks[chunk].page_count * HPAGE;
					if (used < length)
						break;
				}
				if (chunk == image->nchunks)
					return (ENOSPC);
				load_addr = image->chunks[chunk].phys_addr + used;
				if (chunk == work_chunk && used < work_offset)
					length = work_offset;
				/* EFI AllocateAddress operates on conventional memory.
				 * Keep each load reservation inside one descriptor. */
				load_range = memory_range_at(ranges, nranges, load_addr);
				length = MIN(length, used + load_range->paddr +
				    load_range->length - load_addr);
				next = MIN(next, addr + length - used);
				used += next - addr;
			}
			if (count == capacity)
				return (ENOSPC);
			spans[count++] = (struct hibernate_restore_span){
			    .target = addr, .load_addr = load_addr, .length = next - addr,
			    .offset = seg->offset + addr - seg->paddr };
		}
	}
	*nspans = count;
	return (0);
}

static int
read_verified_commit(const struct hibernate_image_io *io,
    const struct hibernate_image *image, struct hibernate_image_commit *commit)
{
	int error;

	error = io->read(io->arg, 0, commit, sizeof(*commit));
	if (error != 0)
		return (error);
	if (memcmp(commit->magic, HIBERNATE_IMAGE_MAGIC, sizeof(commit->magic)) != 0 ||
	    !valid_commit_version(commit) || commit->block_size != io->block_size ||
	    (commit->version == HIBERNATE_IMAGE_TRANSACTION_VERSION) !=
	    has_transaction(image->transaction) ||
	    (commit->version == HIBERNATE_IMAGE_TRANSACTION_VERSION &&
	    memcmp(commit->transaction, image->transaction, sizeof(image->transaction)) != 0) ||
	    commit->hardware_signature != image->hardware_signature ||
	    commit->image_length != image->image_length ||
	    memcmp(commit->digest, image->digest, sizeof(image->digest)) != 0 ||
	    image->image_length > io->size - HIBERNATE_IMAGE_OFFSET)
		return (EINVAL);
	return (0);
}

/*
 * Recheck the digest while loading the reserved destinations. A successful
 * preflight alone does not authorize a different image read from storage.
 */
int
hibernate_image_load(const struct hibernate_image_io *io,
    const struct hibernate_image *image, const struct hibernate_restore_span *spans,
    size_t nspans, hibernate_memory_write_t *write_memory, void *arg,
    void *scratch, size_t scratch_size)
{
	struct hibernate_image_commit commit;
	SHA256_CTX sha;
	uint8_t digest[32];
	uint64_t offset, addr, len;
	size_t s = 0, n;
	int error;

	if (image == NULL || spans == NULL || nspans == 0 || write_memory == NULL ||
	    scratch == NULL || !valid_io(io, scratch_size) || io->read == NULL ||
	    !separate_scratch(image, scratch, scratch_size) || check_plan(image) != 0)
		return (EINVAL);
	error = read_verified_commit(io, image, &commit);
	if (error != 0)
		return (error);
	/* Require an exact, ordered cover of every RAM segment. */
	offset = image->segments[0].offset;
	if (offset == 0 || offset > image->image_length || offset % HPAGE != 0)
		return (EINVAL);
	for (uint32_t i = 0; i < image->nsegments; i++) {
		const struct hibernate_image_segment *seg = &image->segments[i];

		if (offset != seg->offset)
			return (EINVAL);
		for (addr = seg->paddr; addr < seg->paddr + seg->length;) {
			if (s == nspans || spans[s].target != addr || spans[s].offset != offset ||
			    !physical_range(spans[s].load_addr, spans[s].length) ||
			    spans[s].length > seg->paddr + seg->length - addr)
				return (EINVAL);
			if (spans[s].target != spans[s].load_addr) {
				bool spare = false;

				for (uint32_t j = 0; j < image->nchunks; j++) {
					const struct hibernate_chunk_desc *c = &image->chunks[j];
					uint64_t bytes = c->page_count * HPAGE;
					if (spans[s].load_addr >= c->phys_addr &&
					    spans[s].load_addr - c->phys_addr < bytes &&
					    spans[s].length <= bytes - (spans[s].load_addr - c->phys_addr)) {
						spare = true;
						break;
					}
				}
				if (!spare)
					return (EINVAL);
				for (size_t j = 0; j < s; j++)
					if (overlaps(spans[s].load_addr, spans[s].length,
					    spans[j].load_addr, spans[j].length))
						return (EINVAL);
			}
			len = spans[s++].length;
			if (len > image->image_length - offset)
				return (EINVAL);
			addr += len;
			offset += len;
		}
	}
	if (s != nspans || offset != image->image_length)
		return (EINVAL);
	image_hash_init(&sha, &commit);
	for (offset = 0; offset < image->segments[0].offset; offset += n) {
		n = MIN(image->segments[0].offset - offset, scratch_size);
		error = io->read(io->arg, HIBERNATE_IMAGE_OFFSET + offset, scratch, n);
		if (error != 0)
			return (error);
		SHA256_Update(&sha, scratch, n);
	}
	for (s = 0; s < nspans; s++) {
		for (len = 0; len < spans[s].length; len += n) {
			n = MIN(spans[s].length - len, scratch_size);
			error = io->read(io->arg, HIBERNATE_IMAGE_OFFSET + spans[s].offset + len,
			    scratch, n);
			if (error != 0)
				return (error);
			SHA256_Update(&sha, scratch, n);
			error = write_memory(arg, spans[s].load_addr + len, scratch, n);
			if (error != 0)
				return (error);
		}
	}
	SHA256_Final(digest, &sha);
	return (memcmp(digest, image->digest, sizeof(digest)) == 0 ? 0 : EIO);
}

int
hibernate_image_consume(const struct hibernate_image_io *io,
    const struct hibernate_image *image, void *scratch, size_t scratch_size)
{
	struct hibernate_image_commit commit;
	int error;

	if (image == NULL || scratch == NULL || !valid_io(io, scratch_size) ||
	    !separate_scratch(image, scratch, scratch_size) || io->read == NULL ||
	    io->write == NULL || io->flush == NULL)
		return (EINVAL);
	error = read_verified_commit(io, image, &commit);
	if (error != 0)
		return (error);
	memset(scratch, 0, io->block_size);
	error = io->write(io->arg, 0, scratch, io->block_size);
	if (error == 0)
		error = io->flush(io->arg);
	if (error == 0)
		error = io->read(io->arg, 0, scratch, io->block_size);
	if (error != 0)
		return (error);
	for (size_t i = 0; i < io->block_size; i++)
		if (((const uint8_t *)scratch)[i] != 0)
			return (EIO);
	return (0);
}
