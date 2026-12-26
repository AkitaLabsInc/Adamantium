/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#undef NDEBUG
#include <assert.h>
#include "../pci_virtio_gpu.c"
#define VMFRAME_LIBRARY
#include "vmframe.c"

static _Alignas(16) uint8_t pool[1024 * 1024];
static _Alignas(16) uint8_t region[1024 * 1024];
static _Alignas(16) uint8_t guest[65536];
static _Alignas(16) uint8_t image[64 * 64 * 4];
static bool needs_reset;

void *
paddr_guest2host(struct vmctx *ctx __unused, uintptr_t addr, size_t len)
{
	if (addr > sizeof(guest) || len > sizeof(guest) - addr)
		return (NULL);
	return (guest + addr);
}

void
vi_needs_reset(struct virtio_softc *vs __unused)
{
	needs_reset = true;
}

static uint32_t
command(struct pci_gpu_softc *sc, void *request, size_t length, void *response,
    size_t capacity, bool cursor)
{
	struct virtio_gpu_ctrl_hdr *hdr = request;
	struct virtio_gpu_ctrl_hdr *reply = response;
	struct vi_req req = { .readable = 3, .writable = capacity != 0 ? 2 : 0 };
	struct iovec iov[5] = {
		{ .iov_base = request, .iov_len = 3 },
		{ .iov_base = (uint8_t *)request + 3, .iov_len = 13 },
		{ .iov_base = (uint8_t *)request + 16, .iov_len = length - 16 },
		{ .iov_base = response, .iov_len = MIN(capacity, 7) },
		{ .iov_base = capacity == 0 ? NULL : (uint8_t *)response + 7,
		  .iov_len = capacity > 7 ? capacity - 7 : 0 },
	};
	size_t used;
	uint64_t token;

	if (capacity != 0)
		memset(response, 0xa5, capacity);
	used = gpu_request(sc, cursor, iov, &req, &token);
	assert(token == 0);
	if (capacity == 0 || needs_reset) {
		assert(used == 0);
		return (0);
	}
	assert(used == (reply->type == VIRTIO_GPU_RESP_OK_DISPLAY_INFO ?
	    sizeof(struct virtio_gpu_resp_display_info) : sizeof(*reply)));
	assert(reply->flags == (hdr->flags & VIRTIO_GPU_FLAG_FENCE));
	if (reply->flags != 0)
		assert(reply->fence_id == hdr->fence_id);
	return (reply->type);
}

#define CMD(sc, cmd, reply) command((sc), &(cmd), sizeof(cmd), &(reply), sizeof(reply), false)

static void
read_frame(struct pci_gpu_softc *sc, struct vmframe_reader *reader,
    uint32_t width, uint32_t height, uint32_t *target)
{
	struct vmframe_info info;

	gpu_present(sc, 123);
	assert(vmframe_read(reader, &info, NULL, 0) == 2);
	assert(info.width == width && info.height == height && info.capture_ns == 123);
	assert(vmframe_read(reader, &info, target, (size_t)width * height * 4) == 1);
	assert(vmframe_read(reader, &info, target, (size_t)width * height * 4) == 0);
}

int
main(void)
{
	struct pci_devinst pi = {0};
	struct pci_gpu_softc sc = { .image = image };
	struct vmframe_reader reader = { .header = (const void *)region,
	    .size = sizeof(region) };
	struct vmframe_info unavailable;
	struct virtio_gpu_resp_display_info display;
	struct virtio_gpu_ctrl_hdr reply;
	struct virtio_gpu_ctrl_hdr info = { .type = VIRTIO_GPU_CMD_GET_DISPLAY_INFO,
	    .flags = VIRTIO_GPU_FLAG_FENCE, .fence_id = 0x123456789abcdef0ULL };
	struct virtio_gpu_resource_create_2d create = {
	    .hdr.type = VIRTIO_GPU_CMD_RESOURCE_CREATE_2D, .resource_id = 1,
	    .format = VIRTIO_GPU_FORMAT_B8G8R8X8_UNORM, .width = 8, .height = 4 };
	struct {
		struct virtio_gpu_resource_attach_backing cmd;
		struct virtio_gpu_mem_entry entries[3];
	} attach = {
		.cmd = { .hdr.type = VIRTIO_GPU_CMD_RESOURCE_ATTACH_BACKING,
		    .resource_id = 1, .nr_entries = 3 },
		.entries = { { .addr = 100, .length = 17 },
		    { .addr = 256, .length = 54 }, { .addr = 512, .length = 57 } },
	};
	struct virtio_gpu_transfer_to_host_2d transfer = {
	    .hdr = { .type = VIRTIO_GPU_CMD_TRANSFER_TO_HOST_2D,
	        .flags = VIRTIO_GPU_FLAG_FENCE, .fence_id = 42 },
	    .resource_id = 1, .r = { .width = 8, .height = 4 } };
	struct virtio_gpu_set_scanout scanout = { .hdr.type = VIRTIO_GPU_CMD_SET_SCANOUT,
	    .resource_id = 1, .r = { .x = 1, .y = 1, .width = 4, .height = 2 } };
	struct virtio_gpu_resource_flush flush = { .hdr.type = VIRTIO_GPU_CMD_RESOURCE_FLUSH,
	    .resource_id = 1, .r = { .x = 2, .y = 1, .width = 1, .height = 1 } };
	struct virtio_gpu_resource_detach_backing detach = {
	    .hdr.type = VIRTIO_GPU_CMD_RESOURCE_DETACH_BACKING, .resource_id = 1 };
	struct virtio_gpu_resource_unref unref = {
	    .hdr.type = VIRTIO_GPU_CMD_RESOURCE_UNREF, .resource_id = 1 };
	struct virtio_gpu_update_cursor cursor = { .hdr.type = VIRTIO_GPU_CMD_UPDATE_CURSOR,
	    .resource_id = 2, .hot_x = 63, .hot_y = 63 };
	struct gpu_resource *res;
	uint32_t source[32], frame[8];
	uint32_t *cursor_pixels;
	unsigned int i;

	gpu_options.pool = pool;
	gpu_options.resource_size = sizeof(pool);
	gpu_options.region_size = sizeof(region);
	gpu_options.width = 320;
	gpu_options.height = 240;
	sc.vs.vs_pi = &pi;
	TAILQ_INIT(&sc.allocations);
	assert(vmframe_writer_init(&sc.writer, region, sizeof(region), 1) == 0);
	assert(CMD(&sc, info, display) == VIRTIO_GPU_RESP_OK_DISPLAY_INFO);
	assert(display.pmodes[0].enabled == 1 && display.pmodes[0].r.width == 320);
	assert(display.pmodes[1].enabled == 0);
	assert(CMD(&sc, create, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	assert(CMD(&sc, create, reply) == VIRTIO_GPU_RESP_ERR_INVALID_RESOURCE_ID);
	attach.entries[2].addr = sizeof(guest) - 1;
	assert(CMD(&sc, attach, reply) == VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	attach.entries[2].addr = 512;
	assert(CMD(&sc, attach, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	assert(CMD(&sc, attach, reply) == VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	for (i = 0; i < nitems(source); i++)
		source[i] = i;
	memcpy(guest + 100, source, 17);
	memcpy(guest + 256, (uint8_t *)source + 17, 54);
	memcpy(guest + 512, (uint8_t *)source + 71, 57);
	assert(CMD(&sc, transfer, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	gpu_options.damage = true;
	assert(CMD(&sc, scanout, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	read_frame(&sc, &reader, 4, 2, frame);
	assert(frame[0] == 0xff000009 && frame[3] == 0xff00000c && frame[7] == 0xff000014);

	/* Transfer changes the resource. Only a flush changes its visible pixels. */
	memset(guest + 256, 0xa5, 54);
	transfer.r = (struct virtio_gpu_rect){ .x = 2, .y = 1, .width = 2, .height = 2 };
	transfer.offset = UINT64_MAX;
	assert(CMD(&sc, transfer, reply) == VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	transfer.offset = 40;
	assert(CMD(&sc, transfer, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	assert(!sc.dirty && ((uint32_t *)image)[1] == 0xff00000a);
	assert(CMD(&sc, flush, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	read_frame(&sc, &reader, 4, 2, frame);
	assert(frame[1] == 0xffa5a5a5 && frame[2] == 0xff00000b);

	/* A partially off-screen hardware cursor must not modify scanout storage. */
	create.resource_id = 2;
	create.width = create.height = GPU_CURSOR_DIM;
	create.format = VIRTIO_GPU_FORMAT_B8G8R8A8_UNORM;
	assert(CMD(&sc, create, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	res = gpu_find(&sc, 2);
	cursor_pixels = (uint32_t *)(pool + res->pixels.offset);
	cursor_pixels[GPU_CURSOR_DIM * GPU_CURSOR_DIM - 1] = 0xffff0000;
	assert(command(&sc, &cursor, sizeof(cursor), &reply, sizeof(reply), true) ==
	    VIRTIO_GPU_RESP_OK_NODATA);
	read_frame(&sc, &reader, 4, 2, frame);
	assert(frame[0] == 0xffff0000 && ((uint32_t *)image)[0] == 0xff000009);
	cursor.hdr.type = VIRTIO_GPU_CMD_MOVE_CURSOR;
	cursor.pos.x = 3;
	cursor.pos.y = 1;
	assert(command(&sc, &cursor, sizeof(cursor), NULL, 0, true) == 0);
	read_frame(&sc, &reader, 4, 2, frame);
	assert(frame[7] == 0xffff0000 && frame[0] == 0xff000009);
	/* Alternate back to both stale slots. Each needs a different cursor
	 * erased, and both must include the partial flush from above. */
	cursor.hdr.type = VIRTIO_GPU_CMD_UPDATE_CURSOR;
	cursor.resource_id = 0;
	assert(command(&sc, &cursor, sizeof(cursor), NULL, 0, true) == 0);
	for (int i = 0; i < 2; i++) {
		read_frame(&sc, &reader, 4, 2, frame);
		assert(memcmp(frame, image, 4 * 2 * 4) == 0);
		assert(frame[1] == 0xffa5a5a5);
	}
	assert(sc.damage[0].width == 0 && sc.damage[1].width == 0);
	/* Resizing with pending damage cannot use coordinates from the old mode. */
	assert(CMD(&sc, flush, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	scanout.r.width = scanout.r.height = 1;
	assert(CMD(&sc, scanout, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	for (int i = 0; i < 2; i++) {
		read_frame(&sc, &reader, 1, 1, frame);
		assert(frame[0] == 0xff000009);
	}
	scanout.r.width = 4;
	scanout.r.height = 2;
	gpu_options.damage = false;

	assert(CMD(&sc, detach, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	assert(CMD(&sc, transfer, reply) == VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER);
	assert(CMD(&sc, unref, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	assert(vmframe_read(&reader, &unavailable, NULL, 0) == 3);
	assert(vmframe_read(&reader, &unavailable, NULL, 0) == 0);
	unref.resource_id = 2;
	assert(CMD(&sc, unref, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	assert(TAILQ_EMPTY(&sc.allocations));
	assert(CMD(&sc, create, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	res = gpu_find(&sc, 2);
	assert(res->pixels.offset == 0 && *(uint32_t *)pool == 0);
	cursor.hdr.type = VIRTIO_GPU_CMD_UPDATE_CURSOR;
	cursor.resource_id = 0;
	assert(command(&sc, &cursor, sizeof(cursor), NULL, 0, true) == 0);
	scanout.resource_id = 2;
	assert(CMD(&sc, scanout, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	read_frame(&sc, &reader, 4, 2, frame);
	assert(frame[0] == 0xff000000 && frame[7] == 0xff000000);
	assert(CMD(&sc, unref, reply) == VIRTIO_GPU_RESP_OK_NODATA);
	assert(command(&sc, &info, sizeof(info), &reply, 7, false) == 0 && needs_reset);
	puts("VirtIO GPU fenced commands, fragmented backing, cropped scanout, cursor and bounds passed");
	return (0);
}
