/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#include <sys/param.h>
#include <sys/errno.h>
#include <machine/hibernate_image.h>

#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define DISK_SIZE (512 * 1024)
#define PAGE HIBERNATE_IMAGE_PAGE_SIZE

struct test_disk {
	uint8_t data[DISK_SIZE];
	unsigned int writes, flushes, fail_at;
};

static int
read_disk(void *arg, uint64_t off, void *buf, size_t len)
{
	struct test_disk *disk = arg;
	if (off > DISK_SIZE || len > DISK_SIZE - off)
		return (EIO);
	memcpy(buf, disk->data + off, len);
	return (0);
}

static int
write_disk(void *arg, uint64_t off, const void *buf, size_t len)
{
	struct test_disk *disk = arg;
	assert((off | len) % 512 == 0);
	if (off > DISK_SIZE || len > DISK_SIZE - off || ++disk->writes == disk->fail_at)
		return (EIO);
	memcpy(disk->data + off, buf, len);
	return (0);
}

static int
flush_disk(void *arg)
{
	struct test_disk *disk = arg;
	disk->flushes++;
	return (0);
}

static int
read_memory(void *arg __unused, uint64_t addr, void *buf, size_t len)
{
	uint8_t *p = buf;
	for (size_t i = 0; i < len; i++)
		p[i] = (uint8_t)((addr + i) ^ ((addr + i) >> 12));
	return (0);
}

int
main(void)
{
	struct test_disk *disk = calloc(1, sizeof(*disk));
	struct hibernate_image *source = calloc(1, sizeof(*source));
	struct hibernate_image *result = calloc(1, sizeof(*result));
	struct hibernate_image_io io = { .arg = disk, .size = DISK_SIZE, .block_size = 512,
	    .read = read_disk, .write = write_disk, .flush = flush_disk };
	struct hibernate_memory_range ranges[] = {
	    { .paddr = 0x100000, .length = 2 * PAGE, .kind = HIBERNATE_MEMORY_FREE },
	    { .paddr = 0x102000, .length = 2 * PAGE, .kind = HIBERNATE_MEMORY_STAGING },
	    { .paddr = 0x200000, .length = PAGE, .kind = HIBERNATE_MEMORY_FREE },
	    { .paddr = 0x300000, .length = 4 * PAGE, .kind = HIBERNATE_MEMORY_FREE },
	};
	uint8_t scratch[2 * PAGE], expected[PAGE];
	uint64_t staging, offset;

	assert(disk != NULL && source != NULL && result != NULL);
	source->hardware_signature = 1234;
	source->pcb = (struct hibernate_pcb){ .cr0 = 0x80000001, .cr3 = 0x100000,
	    .cr4 = 0x20, .rip = UINT64_C(0xffffffff80201000),
	    .rsp = UINT64_C(0xfffff80000100000), .r12 = UINT64_C(0xfffff80000101000) };
	source->nsegments = 2;
	source->segments[0] = (struct hibernate_image_segment){ 0x100000, 4 * PAGE, 0 };
	source->segments[1] = (struct hibernate_image_segment){ 0x200000, PAGE, 0 };
	source->nchunks = 1;
	source->chunks[0] = (struct hibernate_chunk_desc){ 0x300000, 4 };
	assert(hibernate_image_write(&io, source, read_memory, NULL, scratch, sizeof(scratch)) == 0);
	assert(disk->flushes == 3);
	assert(hibernate_image_verify(&io, result, scratch, sizeof(scratch)) == 0);
	assert(result->image_length == source->image_length && result->nsegments == 2 &&
	    result->hardware_signature == 1234 && result->pcb.cr3 == source->pcb.cr3);
	for (uint32_t i = 0; i < result->nsegments; i++) {
		for (uint64_t n = 0; n < result->segments[i].length; n += PAGE) {
			assert(read_memory(NULL, result->segments[i].paddr + n, expected, PAGE) == 0);
			offset = HIBERNATE_IMAGE_OFFSET + result->segments[i].offset + n;
			assert(memcmp(expected, disk->data + offset, PAGE) == 0);
		}
	}
	assert(hibernate_image_check_memory(result, ranges, nitems(ranges), &staging) == 0);
	assert(staging == 2);
	ranges[1].kind = HIBERNATE_MEMORY_RESERVED;
	assert(hibernate_image_check_memory(result, ranges, nitems(ranges), &staging) == ENXIO);
	ranges[1].kind = HIBERNATE_MEMORY_STAGING;
	ranges[3].kind = HIBERNATE_MEMORY_STAGING;
	assert(hibernate_image_check_memory(result, ranges, nitems(ranges), &staging) == ENXIO);
	ranges[3].kind = HIBERNATE_MEMORY_FREE;
	disk->data[offset] ^= 1;
	assert(hibernate_image_verify(&io, result, scratch, sizeof(scratch)) == EIO);
	disk->data[offset] ^= 1;
	assert(hibernate_image_verify(&io, result, scratch, sizeof(scratch)) == 0);
	io.size = HIBERNATE_IMAGE_OFFSET + PAGE;
	assert(hibernate_image_write(&io, source, read_memory, NULL, scratch, sizeof(scratch)) == ENOSPC);
	io.size = DISK_SIZE;
	assert(hibernate_image_verify(&io, result, scratch, sizeof(scratch)) == 0);
	disk->fail_at = disk->writes + 3;
	assert(hibernate_image_write(&io, source, read_memory, NULL, scratch, sizeof(scratch)) == EIO);
	assert(hibernate_image_verify(&io, result, scratch, sizeof(scratch)) == EINVAL);
	disk->fail_at = 0;
	source->chunks[0].phys_addr = source->segments[0].paddr;
	assert(hibernate_image_write(&io, source, read_memory, NULL, scratch, sizeof(scratch)) == EINVAL);
	free(disk);
	free(source);
	free(result);
	puts("hibernation image write, commit, checksum, capacity, EFI map and failure recovery passed");
	return (0);
}
