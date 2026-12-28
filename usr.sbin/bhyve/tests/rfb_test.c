/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#undef NDEBUG
#include <assert.h>
#include <sys/types.h>
#include <sys/uio.h>

static ssize_t test_writev(int, const struct iovec *, int);

#define writev test_writev
#define NO_OPENSSL
#include "../rfb.c"
#undef writev

int raw_stdio;
static struct bhyvegc_image image;

static int writev_error;
static ssize_t writev_limit = -1;

/* Inject a short first write at any byte of a rectangle. */
static ssize_t
test_writev(int fd, const struct iovec *iov, int count)
{
	struct iovec short_iov[3];
	size_t left;
	int i;

	if (writev_error != 0) {
		errno = writev_error;
		writev_error = 0;
		return (-1);
	}
	if (writev_limit < 0)
		return (writev(fd, iov, count));
	assert(count == 2 || count == 3);
	left = writev_limit;
	for (i = 0; i < count; i++) {
		short_iov[i] = iov[i];
		short_iov[i].iov_len = MIN(left, iov[i].iov_len);
		left -= short_iov[i].iov_len;
	}
	return (writev(fd, short_iov, count));
}

struct bhyvegc_image *
console_get_image(void)
{
	return (&image);
}

void
console_refresh(void)
{
}

void
console_key_event(int down __unused, uint32_t keysym __unused,
    uint32_t keycode __unused)
{
}

void
console_ptr_event(uint8_t button __unused, int x __unused, int y __unused)
{
}

const char *
get_config_value(const char *name __unused)
{
	return ("test");
}

int
pci_vtcon_register_cleanup(int fd __unused, const char *path __unused)
{
	return (0);
}

static void
read_bytes(int fd, off_t *offset, void *data, size_t len)
{
	assert(pread(fd, data, len, *offset) == (ssize_t)len);
	*offset += len;
}

static void
read_header(int fd, off_t *offset, int count)
{
	struct rfb_srvr_updt_msg msg;

	read_bytes(fd, offset, &msg, sizeof(msg));
	assert(msg.type == 0);
	assert(ntohs(msg.numrects) == count);
}

static void
read_rect(int fd, off_t *offset, int x, int y, int w, int h, uint32_t encoding)
{
	struct rfb_srvr_rect_hdr hdr;

	read_bytes(fd, offset, &hdr, sizeof(hdr));
	assert(ntohs(hdr.x) == x && ntohs(hdr.y) == y);
	assert(ntohs(hdr.width) == w && ntohs(hdr.height) == h);
	assert(ntohl(hdr.encoding) == encoding);
}

static void
test_rect_writes(bool zlib)
{
	struct rfb_srvr_rect_hdr hdr = {
		.width = htons(1), .height = htons(1),
		.encoding = htonl(zlib ? RFB_ENCODING_ZLIB : RFB_ENCODING_RAW)
	};
	uint32_t data = 0x12345678, value;
	off_t offset = 0;
	FILE *file;
	int fd, total;

	file = tmpfile();
	assert(file != NULL);
	fd = fileno(file);
	total = sizeof(hdr) + (zlib ? sizeof(uint32_t) : 0) + sizeof(data);
	for (writev_limit = 1; writev_limit <= total; writev_limit++) {
		writev_error = EINTR;
		assert(rfb_write_rect(fd, &hdr, &data, sizeof(data)) ==
		    sizeof(data));
		read_rect(fd, &offset, 0, 0, 1, 1, ntohl(hdr.encoding));
		if (zlib) {
			read_bytes(fd, &offset, &value, sizeof(value));
			assert(ntohl(value) == sizeof(data));
		}
		read_bytes(fd, &offset, &value, sizeof(value));
		assert(value == data && lseek(fd, 0, SEEK_CUR) == offset);
	}
	writev_limit = 0;
	assert(rfb_write_rect(fd, &hdr, &data, sizeof(data)) == -1);
	writev_limit = -1;
	writev_error = EAGAIN;
	assert(rfb_write_rect(fd, &hdr, &data, sizeof(data)) == -1);
	assert(lseek(fd, 0, SEEK_CUR) == offset);
	fclose(file);
}

static void
test_delta_and_resize(void)
{
	struct rfb_softc rc = {0};
	uint32_t *pixels, value;
	off_t offset = 0;
	FILE *file;
	int fd, cnt;

	cnt = howmany(RFB_MAX_WIDTH, PIX_PER_CELL) *
	    howmany(RFB_MAX_HEIGHT, PIX_PER_CELL);
	rc.crc = calloc(cnt, sizeof(uint32_t));
	rc.crc_tmp = calloc(cnt, sizeof(uint32_t));
	assert(rc.crc != NULL && rc.crc_tmp != NULL);
	image.width = rc.width = 97;
	image.height = rc.height = 65;
	image.data = calloc(image.width * image.height, sizeof(uint32_t));
	assert(image.data != NULL);
	rc.options.resize = rc.options.extkeyevent = true;
	rc.force_full = true;
	file = tmpfile();
	assert(file != NULL);
	fd = fileno(file);

	/* Extension and pixels are delivered in the same requested update. */
	assert(rfb_send_screen(&rc, fd, true) == 1);
	read_header(fd, &offset, 2);
	read_rect(fd, &offset, 0, 0, 97, 65, RFB_ENCODING_EXT_KEYEVENT);
	read_rect(fd, &offset, 0, 0, 97, 65, RFB_ENCODING_RAW);
	pixels = malloc(97 * 65 * sizeof(uint32_t));
	assert(pixels != NULL);
	read_bytes(fd, &offset, pixels, 97 * 65 * sizeof(uint32_t));
	assert(memcmp(pixels, image.data, 97 * 65 * sizeof(uint32_t)) == 0);

	assert(rfb_send_screen(&rc, fd, false) == 0);
	assert(lseek(fd, 0, SEEK_CUR) == offset);
	/* The final cell is only one pixel wide and one pixel high. */
	image.data[97 * 65 - 1] = 0x102030;
	assert(rfb_send_screen(&rc, fd, false) == 1);
	read_header(fd, &offset, 1);
	read_rect(fd, &offset, 96, 64, 1, 1, RFB_ENCODING_RAW);
	read_bytes(fd, &offset, &value, sizeof(value));
	assert(value == 0x102030);
	assert(rfb_send_screen(&rc, fd, false) == 0);

	/* A shared display needs coordinate changes but no firmware pixels. */
	rc.options.input_only = true;
	image.data[0] = 0xabcd;
	assert(rfb_send_screen(&rc, fd, true) == 0);
	assert(lseek(fd, 0, SEEK_CUR) == offset);
	assert(*(uint32_t *)rc.framebuf != image.data[0]);
	image.width = 64;
	image.height = 32;
	assert(rfb_send_screen(&rc, fd, false) == 1);
	read_header(fd, &offset, 1);
	read_rect(fd, &offset, 0, 0, 64, 32, RFB_ENCODING_RESIZE);
	assert(rfb_send_screen(&rc, fd, false) == 0);
	assert(lseek(fd, 0, SEEK_CUR) == offset);
	rc.options.input_only = false;
	assert(rfb_send_screen(&rc, fd, false) == 1);
	read_header(fd, &offset, 1);
	read_rect(fd, &offset, 0, 0, 64, 32, RFB_ENCODING_RAW);
	read_bytes(fd, &offset, &value, sizeof(value));
	assert(value == image.data[0]);

	free(image.data);
	free(pixels);
	free(rc.crc);
	free(rc.crc_tmp);
	free(rc.framebuf);
	free(rc.rectbuf);
	fclose(file);
}

static void
test_runs(bool hw_crc)
{
	static const struct {
		int x, y, w, h;
	} runs[] = {
		{ 0, 0, 96, 32 }, { 288, 0, 33, 32 },
		{ 0, 32, 32, 32 }, { 256, 128, 65, 1 },
	};
	struct rfb_softc rc = {0};
	uint32_t row[321], *src;
	off_t offset = 0;
	FILE *file;
	int fd, i, x, y;

	rc.hw_crc = hw_crc;
	image.width = rc.width = 321;
	image.height = rc.height = 129;
	image.data = calloc(321 * 129, sizeof(uint32_t));
	rc.crc = calloc(11 * 5, sizeof(uint32_t));
	rc.crc_tmp = calloc(11 * 5, sizeof(uint32_t));
	assert(image.data != NULL && rc.crc != NULL && rc.crc_tmp != NULL);
	file = tmpfile();
	assert(file != NULL);
	fd = fileno(file);
	assert(rfb_send_screen(&rc, fd, true) == 1);
	offset = lseek(fd, 0, SEEK_CUR);
	/* Include disjoint runs, a row boundary and both partial edges. */
	for (i = 0; i < (int)nitems(runs); i++) {
		for (y = runs[i].y; y < runs[i].y + runs[i].h; y++)
			for (x = runs[i].x; x < runs[i].x + runs[i].w; x++)
				image.data[y * 321 + x] = 1 + y * 321 + x;
	}
	assert(rfb_send_screen(&rc, fd, false) == 1);
	read_header(fd, &offset, nitems(runs));
	for (i = 0; i < (int)nitems(runs); i++) {
		read_rect(fd, &offset, runs[i].x, runs[i].y, runs[i].w,
		    runs[i].h, RFB_ENCODING_RAW);
		for (y = runs[i].y; y < runs[i].y + runs[i].h; y++) {
			src = &image.data[y * 321 + runs[i].x];
			read_bytes(fd, &offset, row, runs[i].w * sizeof(*src));
			assert(memcmp(row, src, runs[i].w * sizeof(*src)) == 0);
		}
	}
	assert(rfb_send_screen(&rc, fd, false) == 0);
	assert(lseek(fd, 0, SEEK_CUR) == offset);
	free(image.data);
	free(rc.crc);
	free(rc.crc_tmp);
	free(rc.framebuf);
	free(rc.rectbuf);
	fclose(file);
}

static void
test_band_refresh(bool hw_crc)
{
	struct rfb_softc rc = {0};
	uint32_t row[32];
	off_t offset;
	size_t size;
	FILE *file;
	int fd, y;

	/* Three bands with partial right and bottom edges. */
	rc.hw_crc = hw_crc;
	image.width = rc.width = 129;
	image.height = rc.height = 75;
	size = image.width * image.height * sizeof(*image.data);
	image.data = malloc(size);
	rc.crc = calloc(15, sizeof(*rc.crc));
	rc.crc_tmp = calloc(15, sizeof(*rc.crc_tmp));
	assert(image.data != NULL && rc.crc != NULL && rc.crc_tmp != NULL);
	for (y = 0; y < image.height * image.width; y++)
		image.data[y] = y + 1;
	file = tmpfile();
	assert(file != NULL);
	fd = fileno(file);
	assert(rfb_send_screen(&rc, fd, true) == 1);
	offset = lseek(fd, 0, SEEK_CUR);
	assert(rfb_send_screen(&rc, fd, false) == 0);

	/*
	 * Keep the middle band intact.  The top and bottom bands first
	 * differ on their last row, well after the cell origin.
	 */
	image.data[31 * image.width + 37]++;
	image.data[74 * image.width + 128]++;
	assert(rfb_send_screen(&rc, fd, false) == 1);
	read_header(fd, &offset, 2);
	read_rect(fd, &offset, 32, 0, 32, 32, RFB_ENCODING_RAW);
	for (y = 0; y < 32; y++) {
		read_bytes(fd, &offset, row, sizeof(row));
		assert(memcmp(row, &image.data[y * image.width + 32],
		    sizeof(row)) == 0);
	}
	read_rect(fd, &offset, 128, 64, 1, 11, RFB_ENCODING_RAW);
	for (y = 64; y < 75; y++) {
		read_bytes(fd, &offset, row, sizeof(*row));
		assert(*row == image.data[y * image.width + 128]);
	}
	assert(memcmp(rc.framebuf, image.data, size) == 0);
	/* The next scan takes the dense path, then switches back. */
	assert(rc.dense);
	assert(rfb_send_screen(&rc, fd, false) == 0);
	assert(!rc.dense);
	assert(lseek(fd, 0, SEEK_CUR) == offset);

	/* Even an identical image must satisfy a non-incremental request. */
	assert(rfb_send_screen(&rc, fd, true) == 1);
	read_header(fd, &offset, 1);
	read_rect(fd, &offset, 0, 0, 129, 75, RFB_ENCODING_RAW);
	assert(lseek(fd, 0, SEEK_CUR) == offset + (off_t)size);
	assert(rfb_send_screen(&rc, fd, false) == 0);
	free(image.data);
	free(rc.crc);
	free(rc.crc_tmp);
	free(rc.framebuf);
	free(rc.rectbuf);
	fclose(file);
}

static void
test_local_hint(void)
{
	struct rfb_softc rc = {0};
	struct rfb_enc_msg msg = { .numencs = htons(2) };
	uint32_t flags[2];
	int pipes[2];

	assert(pthread_mutex_init(&rc.mtx, NULL) == 0);
	assert(pipe(pipes) == 0);
	for (int i = 0; i < 4; i++) {
		rc.family = i == 0 ? AF_INET : AF_UNIX;
		flags[0] = htonl(i == 1 ? RFB_ENCODING_RAW : RFB_ENCODING_RESIZE);
		flags[1] = htonl(i == 3 ? RFB_ENCODING_RAW : RFB_ENCODING_INPUT_ONLY);
		assert(write(pipes[1], (uint8_t *)&msg + 1, sizeof(msg) - 1) ==
		    sizeof(msg) - 1);
		assert(write(pipes[1], flags, sizeof(flags)) == sizeof(flags));
		assert(rfb_recv_set_encodings_msg(&rc, pipes[0]) == 0);
		assert(rc.requested.input_only == (i == 2));
	}
	close(pipes[0]);
	close(pipes[1]);
	pthread_mutex_destroy(&rc.mtx);
}

static void
inflate_rect(int fd, off_t *offset, z_stream *inflate_stream,
    const uint32_t *expected, size_t len)
{
	uint32_t wirelen;
	uint8_t *compressed, *output;
	size_t size;

	read_bytes(fd, offset, &wirelen, sizeof(wirelen));
	size = ntohl(wirelen);
	assert(size != 0 && size <= compressBound(len) + 64);
	compressed = malloc(size);
	output = malloc(len + 1);
	assert(compressed != NULL && output != NULL);
	read_bytes(fd, offset, compressed, size);

	inflate_stream->next_in = compressed;
	inflate_stream->avail_in = size;
	inflate_stream->next_out = output;
	inflate_stream->avail_out = len + 1;
	assert(inflate(inflate_stream, Z_SYNC_FLUSH) == Z_OK);
	assert(inflate_stream->avail_in == 0 && inflate_stream->avail_out == 1);
	assert(memcmp(output, expected, len) == 0);
	free(compressed);
	free(output);
}

static void
test_zlib(void)
{
	struct rfb_softc rc = {0};
	struct bhyvegc_image frame = {0};
	z_stream inflater = {0};
	off_t offset = 0;
	uint32_t random = 0x12345678, part[33 * 17];
	size_t size;
	FILE *file;
	int fd, y;

	rc.options.zlib = true;
	frame.width = RFB_MAX_WIDTH;
	frame.height = RFB_MAX_HEIGHT;
	size = (size_t)frame.width * frame.height;
	frame.data = malloc(size * sizeof(uint32_t));
	assert(frame.data != NULL);
	/* A high-entropy 4K frame exceeds the old raw-sized zlib allocation. */
	for (size_t i = 0; i < size; i++) {
		random ^= random << 13;
		random ^= random >> 17;
		random ^= random << 5;
		frame.data[i] = random;
	}
	file = tmpfile();
	assert(file != NULL);
	fd = fileno(file);
	assert(inflateInit(&inflater) == Z_OK);
	assert(rfb_send_rect(&rc, fd, &frame, 0, 0, frame.width, frame.height) > 0);
	read_rect(fd, &offset, 0, 0, frame.width, frame.height, RFB_ENCODING_ZLIB);
	inflate_rect(fd, &offset, &inflater, frame.data, size * sizeof(uint32_t));

	/* Continue the same compressor/decompressor stream on a partial rect. */
	for (y = 0; y < 17; y++)
		memcpy(part + y * 33, frame.data + (y + 4) * frame.width + 3,
		    33 * sizeof(uint32_t));
	assert(rfb_send_rect(&rc, fd, &frame, 3, 4, 33, 17) > 0);
	read_rect(fd, &offset, 3, 4, 33, 17, RFB_ENCODING_ZLIB);
	inflate_rect(fd, &offset, &inflater, part, sizeof(part));

	inflateEnd(&inflater);
	deflateEnd(&rc.zstream);
	free(rc.rectbuf);
	free(rc.zbuf);
	free(frame.data);
	fclose(file);
}

static void
test_invalid_messages(void)
{
	struct rfb_softc rc = {0};
	struct rfb_pixfmt_msg msg = {0};
	struct pixfmt fmt = {
		.adjust_pixels = true, .bigendian = true,
		.red_shift = 16, .green_shift = 8, .blue_shift = 0,
	};
	uint32_t pixel;
	unsigned char bytes[4];
	int pipes[2];

	assert(pipe(pipes) == 0);
	assert(write(pipes[1], "x", 1) == 1);
	close(pipes[1]);
	assert(rfb_read(pipes[0], bytes, sizeof(bytes)) == -1);
	close(pipes[0]);
	assert(pipe(pipes) == 0);
	msg.pixfmt.bpp = 32;
	msg.pixfmt.depth = 24;
	msg.pixfmt.truecolor = 1;
	msg.pixfmt.red_max = msg.pixfmt.green_max = msg.pixfmt.blue_max = htons(255);
	msg.pixfmt.red_shift = 32;
	msg.pixfmt.green_shift = 8;
	msg.pixfmt.blue_shift = 0;
	assert(write(pipes[1], (uint8_t *)&msg + 1, sizeof(msg) - 1) ==
	    sizeof(msg) - 1);
	close(pipes[1]);
	assert(rfb_recv_set_pixfmt_msg(&rc, pipes[0]) == -1);
	close(pipes[0]);

	pixel = rfb_adjust_pixel(&fmt, 0x00112233);
	memcpy(bytes, &pixel, sizeof(bytes));
	assert(bytes[0] == 0 && bytes[1] == 0x11 &&
	    bytes[2] == 0x22 && bytes[3] == 0x33);
}

int
main(void)
{
	test_rect_writes(false);
	test_rect_writes(true);
	test_delta_and_resize();
	test_runs(false);
	test_band_refresh(false);
	if (sse42_supported()) {
		test_runs(true);
		test_band_refresh(true);
	}
	test_local_hint();
	test_zlib();
	test_invalid_messages();
	puts("RFB framing, delta updates, 4K zlib, resizing and validation passed");
	return (0);
}
