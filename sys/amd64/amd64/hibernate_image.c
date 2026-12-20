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
	SHA256_Init(&stream.sha);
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
	commit.version = HIBERNATE_IMAGE_VERSION;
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
	}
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
	    commit.version != HIBERNATE_IMAGE_VERSION || commit.block_size != io->block_size ||
	    commit.image_length > io->size - HIBERNATE_IMAGE_OFFSET)
		return (EINVAL);
	error = hibernate_image_inspect(io, HIBERNATE_IMAGE_OFFSET, commit.image_length, image);
	if (error != 0 || image->hardware_signature != commit.hardware_signature)
		return (error != 0 ? error : EINVAL);
	SHA256_Init(&sha);
	for (uint64_t off = 0; off < commit.image_length;) {
		size_t n = MIN(commit.image_length - off, scratch_size);
		error = io->read(io->arg, HIBERNATE_IMAGE_OFFSET + off, scratch, n);
		if (error != 0)
			return (error);
		SHA256_Update(&sha, scratch, n);
		off += n;
	}
	SHA256_Final(digest, &sha);
	return (memcmp(digest, commit.digest, sizeof(digest)) == 0 ? 0 : EIO);
}

static int
memory_coverage(const struct hibernate_memory_range *ranges, size_t nranges,
    uint64_t addr, uint64_t length, bool reserve, uint64_t *staging)
{
	uint64_t end = addr + length, next;
	const struct hibernate_memory_range *range;

	while (addr < end) {
		range = NULL;
		for (size_t i = 0; i < nranges; i++) {
			if (addr >= ranges[i].paddr && addr - ranges[i].paddr < ranges[i].length) {
				range = &ranges[i];
				break;
			}
		}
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
