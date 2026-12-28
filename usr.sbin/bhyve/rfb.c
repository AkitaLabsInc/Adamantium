/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2015 Tycho Nightingale <tycho.nightingale@pluribusnetworks.com>
 * Copyright (c) 2015 Leon Dang
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions
 * are met:
 * 1. Redistributions of source code must retain the above copyright
 *    notice, this list of conditions and the following disclaimer.
 * 2. Redistributions in binary form must reproduce the above copyright
 *    notice, this list of conditions and the following disclaimer in the
 *    documentation and/or other materials provided with the distribution.
 *
 * THIS SOFTWARE IS PROVIDED BY THE AUTHOR ``AS IS'' AND
 * ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
 * ARE DISCLAIMED.  IN NO EVENT SHALL THE AUTHOR OR CONTRIBUTORS BE LIABLE
 * FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
 * DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS
 * OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
 * HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
 * LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY
 * OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF
 * SUCH DAMAGE.
 */

#include <sys/param.h>
#ifndef WITHOUT_CAPSICUM
#include <sys/capsicum.h>
#endif
#include <sys/endian.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/uio.h>
#include <sys/un.h>
#include <arpa/inet.h>
#include <machine/cpufunc.h>
#include <machine/specialreg.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <netdb.h>

#include <assert.h>
#ifndef WITHOUT_CAPSICUM
#include <capsicum_helpers.h>
#endif
#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <libgen.h>
#include <poll.h>
#include <pthread.h>
#include <pthread_np.h>
#include <signal.h>
#include <stdbool.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <sysexits.h>
#include <time.h>
#include <unistd.h>

#include <zlib.h>

#include "bhyvegc.h"
#include "debug.h"
#include "console.h"
#include "config.h"
#include "rfb.h"
#include "pci_virtio_console.h"

#ifndef NO_OPENSSL
#include <openssl/des.h>
#endif

#define RFB_IO_TIMEOUT	5
#define RFB_MAX_CLIPBOARD	(1024 * 1024)
#define RFB_MAX_KEYS	256
#define RFB_IDLE_HZ	15
#define RFB_IDLE_SCANS	8

#define	WPRINTF(params) PRINTLN params

#define VERSION_LENGTH	12
#define AUTH_LENGTH	16
#define PASSWD_LENGTH	8

/* Protocol versions */
#define CVERS_3_3	'3'
#define CVERS_3_7	'7'
#define CVERS_3_8	'8'

/* Client-to-server msg types */
#define CS_SET_PIXEL_FORMAT	0
#define CS_SET_ENCODINGS	2
#define CS_UPDATE_MSG		3
#define CS_KEY_EVENT		4
#define CS_POINTER_EVENT	5
#define CS_CUT_TEXT		6
#define CS_MSG_CLIENT_QEMU	255

#define SECURITY_TYPE_NONE	1
#define SECURITY_TYPE_VNC_AUTH	2

struct pixfmt {
	bool		adjust_pixels;
	bool		bigendian;
	uint8_t		red_shift;
	uint8_t		green_shift;
	uint8_t		blue_shift;
};

struct rfb_options {
	struct pixfmt	pixfmt;
	bool		zlib;
	bool		resize;
	bool		extkeyevent;
	bool		input_only;
};

struct rfb_pressed_key {
	uint32_t	sym;
	uint32_t	code;
};

struct rfb_softc {
	int		sfd;
	pthread_t	tid;
	int		cfd;
	sa_family_t	family;
	int		fps;
	int		width, height;
	const char	*password;

	/* Connection state and client requests are protected by mtx. */
	pthread_mutex_t	mtx;
	pthread_cond_t	cond;
	bool		conn_wait;
	bool		connected;
	bool		pending;
	bool		update_all;
	bool		input_pending;
	struct rfb_options requested;

	/* Only the writer accesses the encoder and framebuffer state. */
	struct rfb_options options;
	bool		extkeyevent_sent;
	bool		force_full;
	bool		dense;
	bool		zlib_initialized;
	z_stream	zstream;
	uint8_t		*zbuf;
	size_t		zbuflen;
	uint32_t	*rectbuf;
	size_t		rectbuflen;
	uint32_t	*framebuf;
	size_t		framebuflen;
	int		hw_crc;
	uint32_t	*crc;
	uint32_t	*crc_tmp;

	/* Only the reader delivers or releases input. */
	struct rfb_pressed_key keys[RFB_MAX_KEYS];
	size_t		nkeys;
	int		buttons;
	uint16_t	ptr_x, ptr_y;
	char		*fbname;
	int		fbnamelen;
};

struct rfb_pixfmt {
	uint8_t		bpp;
	uint8_t		depth;
	uint8_t		bigendian;
	uint8_t		truecolor;
	uint16_t	red_max;
	uint16_t	green_max;
	uint16_t	blue_max;
	uint8_t		red_shift;
	uint8_t		green_shift;
	uint8_t		blue_shift;
	uint8_t		pad[3];
};

struct rfb_srvr_info {
	uint16_t		width;
	uint16_t		height;
	struct rfb_pixfmt	pixfmt;
	uint32_t		namelen;
};

struct rfb_pixfmt_msg {
	uint8_t			type;
	uint8_t			pad[3];
	struct rfb_pixfmt	pixfmt;
};

#define	RFB_ENCODING_RAW		0
#define	RFB_ENCODING_ZLIB		6
#define	RFB_ENCODING_RESIZE		-223
#define	RFB_ENCODING_EXT_KEYEVENT	-258
/* Private SetEncodings hint for the local VM Center console. */
#define	RFB_ENCODING_INPUT_ONLY		0x42485649	/* BHVI */

#define	RFB_CLIENTMSG_EXT_KEYEVENT	0

#define	RFB_MAX_WIDTH			GC_COLS_MAX
#define	RFB_MAX_HEIGHT			GC_ROWS_MAX

#define PIXEL_RED_SHIFT		16
#define PIXEL_GREEN_SHIFT	8
#define PIXEL_BLUE_SHIFT	0

/* percentage changes to screen before sending the entire screen */
#define	RFB_SEND_ALL_THRESH		25

struct rfb_enc_msg {
	uint8_t		type;
	uint8_t		pad;
	uint16_t	numencs;
};

struct rfb_updt_msg {
	uint8_t		type;
	uint8_t		incremental;
	uint16_t	x;
	uint16_t	y;
	uint16_t	width;
	uint16_t	height;
};

struct rfb_key_msg {
	uint8_t		type;
	uint8_t		down;
	uint16_t	pad;
	uint32_t	sym;
};

struct rfb_client_msg {
	uint8_t		type;
	uint8_t		subtype;
};

struct rfb_extended_key_msg {
	uint8_t		type;
	uint8_t		subtype;
	uint16_t	down;
	uint32_t	sym;
	uint32_t	code;
};

struct rfb_ptr_msg {
	uint8_t		type;
	uint8_t		button;
	uint16_t	x;
	uint16_t	y;
};

struct rfb_srvr_updt_msg {
	uint8_t		type;
	uint8_t		pad;
	uint16_t	numrects;
};

struct rfb_srvr_rect_hdr {
	uint16_t	x;
	uint16_t	y;
	uint16_t	width;
	uint16_t	height;
	uint32_t	encoding;
};

struct rfb_cuttext_msg {
	uint8_t		type;
	uint8_t		padding[3];
	uint32_t	length;
};

/* A short read or write is a protocol failure.  In particular, do not
 * retry EAGAIN indefinitely after a socket timeout. */
static ssize_t
rfb_read(int fd, void *buf, size_t size)
{
	size_t done;
	ssize_t n;

	for (done = 0; done < size; done += n) {
		do {
			n = read(fd, (char *)buf + done, size - done);
		} while (n < 0 && errno == EINTR);
		if (n <= 0)
			return (-1);
	}
	return (done);
}

static ssize_t
rfb_write(int fd, const void *buf, size_t size)
{
	size_t done;
	ssize_t n;

	for (done = 0; done < size; done += n) {
		do {
			n = write(fd, (const char *)buf + done, size - done);
		} while (n < 0 && errno == EINTR);
		if (n <= 0)
			return (-1);
	}
	return (done);
}

/* Send a rectangle's header and pixels together, even with TCP_NODELAY. */
static int
rfb_write_rect(int fd, struct rfb_srvr_rect_hdr *hdr, void *pixels, size_t size)
{
	struct iovec iov[3];
	uint32_t zlen;
	ssize_t sent;
	int i, count;

	iov[0] = (struct iovec){ hdr, sizeof(*hdr) };
	count = 1;
	if (hdr->encoding == htonl(RFB_ENCODING_ZLIB)) {
		zlen = htonl(size);
		iov[count++] = (struct iovec){ &zlen, sizeof(zlen) };
	}
	iov[count++] = (struct iovec){ pixels, size };
	do {
		sent = writev(fd, iov, count);
	} while (sent < 0 && errno == EINTR);
	if (sent <= 0)
		return (-1);

	/* A short write can end anywhere, including inside the length. */
	for (i = 0; i < count; i++) {
		if ((size_t)sent >= iov[i].iov_len) {
			sent -= iov[i].iov_len;
			continue;
		}
		if (rfb_write(fd, (char *)iov[i].iov_base + sent,
		    iov[i].iov_len - sent) < 0)
			return (-1);
		sent = 0;
	}
	return (size);
}

static int
rfb_send_server_init_msg(struct rfb_softc *rc, int cfd)
{
	struct bhyvegc_image *gc_image;
	struct rfb_srvr_info sinfo;

	gc_image = console_get_image();

	if (gc_image == NULL || gc_image->width <= 0 ||
	    gc_image->width > RFB_MAX_WIDTH || gc_image->height <= 0 ||
	    gc_image->height > RFB_MAX_HEIGHT)
		return (-1);
	rc->width = gc_image->width;
	rc->height = gc_image->height;
	sinfo.width = htons(rc->width);
	sinfo.height = htons(gc_image->height);
	sinfo.pixfmt.bpp = 32;
	sinfo.pixfmt.depth = 32;
	sinfo.pixfmt.bigendian = 0;
	sinfo.pixfmt.truecolor = 1;
	sinfo.pixfmt.red_max = htons(255);
	sinfo.pixfmt.green_max = htons(255);
	sinfo.pixfmt.blue_max = htons(255);
	sinfo.pixfmt.red_shift = PIXEL_RED_SHIFT;
	sinfo.pixfmt.green_shift = PIXEL_GREEN_SHIFT;
	sinfo.pixfmt.blue_shift = PIXEL_BLUE_SHIFT;
	sinfo.pixfmt.pad[0] = 0;
	sinfo.pixfmt.pad[1] = 0;
	sinfo.pixfmt.pad[2] = 0;
	sinfo.namelen = htonl(rc->fbnamelen);
	if (rfb_write(cfd, &sinfo, sizeof(sinfo)) <= 0)
		return (-1);
	if (rfb_write(cfd, rc->fbname, rc->fbnamelen) <= 0)
		return (-1);
	return (0);
}

static int
rfb_send_resize_update_msg(struct rfb_softc *rc, int cfd)
{
	struct rfb_srvr_updt_msg supdt_msg;
	struct rfb_srvr_rect_hdr srect_hdr;

	/* Number of rectangles: 1 */
	supdt_msg.type = 0;
	supdt_msg.pad = 0;
	supdt_msg.numrects = htons(1);
	if (rfb_write(cfd, &supdt_msg, sizeof(struct rfb_srvr_updt_msg)) <= 0)
		return (-1);

	/* Rectangle header */
	srect_hdr.x = htons(0);
	srect_hdr.y = htons(0);
	srect_hdr.width = htons(rc->width);
	srect_hdr.height = htons(rc->height);
	srect_hdr.encoding = htonl(RFB_ENCODING_RESIZE);
	if (rfb_write(cfd, &srect_hdr, sizeof(struct rfb_srvr_rect_hdr)) <= 0)
		return (-1);
	return (0);
}

static int
rfb_send_extended_keyevent_rect(struct rfb_softc *rc, int cfd)
{
	struct rfb_srvr_rect_hdr hdr;

	hdr.x = 0;
	hdr.y = 0;
	hdr.width = htons(rc->width);
	hdr.height = htons(rc->height);
	hdr.encoding = htonl(RFB_ENCODING_EXT_KEYEVENT);
	return (rfb_write(cfd, &hdr, sizeof(hdr)));
}

static int
rfb_recv_set_pixfmt_msg(struct rfb_softc *rc, int cfd)
{
	struct rfb_pixfmt_msg msg;
	struct pixfmt fmt;

	if (rfb_read(cfd, (uint8_t *)&msg + 1, sizeof(msg) - 1) < 0)
		return (-1);

	/* The emulated framebuffer has three eight-bit color components. */
	if (msg.pixfmt.bpp != 32 || msg.pixfmt.depth < 24 ||
	    msg.pixfmt.depth > 32 || msg.pixfmt.truecolor != 1 ||
	    msg.pixfmt.bigendian > 1 || ntohs(msg.pixfmt.red_max) != 255 ||
	    ntohs(msg.pixfmt.green_max) != 255 ||
	    ntohs(msg.pixfmt.blue_max) != 255)
		return (-1);

	fmt.red_shift = msg.pixfmt.red_shift;
	fmt.green_shift = msg.pixfmt.green_shift;
	fmt.blue_shift = msg.pixfmt.blue_shift;
	if (fmt.red_shift > 24 || fmt.green_shift > 24 ||
	    fmt.blue_shift > 24 || ((fmt.red_shift | fmt.green_shift |
	    fmt.blue_shift) & 7) != 0 || fmt.red_shift == fmt.green_shift ||
	    fmt.red_shift == fmt.blue_shift || fmt.green_shift == fmt.blue_shift)
		return (-1);

	fmt.bigendian = msg.pixfmt.bigendian != 0;
	fmt.adjust_pixels = fmt.bigendian || fmt.red_shift != PIXEL_RED_SHIFT ||
	    fmt.green_shift != PIXEL_GREEN_SHIFT ||
	    fmt.blue_shift != PIXEL_BLUE_SHIFT;
	pthread_mutex_lock(&rc->mtx);
	rc->requested.pixfmt = fmt;
	rc->update_all = true;
	pthread_cond_signal(&rc->cond);
	pthread_mutex_unlock(&rc->mtx);
	return (0);
}

static int
rfb_recv_set_encodings_msg(struct rfb_softc *rc, int cfd)
{
	struct rfb_enc_msg msg;
	uint32_t encoding;
	bool selected, zlib, resize, extkeyevent, input_only;
	int i;

	if (rfb_read(cfd, (uint8_t *)&msg + 1, sizeof(msg) - 1) < 0)
		return (-1);

	selected = zlib = resize = extkeyevent = input_only = false;
	for (i = 0; i < ntohs(msg.numencs); i++) {
		if (rfb_read(cfd, &encoding, sizeof(encoding)) < 0)
			return (-1);

		switch (ntohl(encoding)) {
		case RFB_ENCODING_RAW:
			selected = true;
			break;
		case RFB_ENCODING_ZLIB:
			if (!selected)
				zlib = true;
			selected = true;
			break;
		case RFB_ENCODING_RESIZE:
			resize = true;
			break;
		case RFB_ENCODING_EXT_KEYEVENT:
			extkeyevent = true;
			break;
		case RFB_ENCODING_INPUT_ONLY:
			input_only = true;
			break;
		}
	}

	pthread_mutex_lock(&rc->mtx);
	rc->requested.zlib = zlib;
	rc->requested.resize = resize;
	rc->requested.extkeyevent = extkeyevent;
	rc->requested.input_only = input_only && resize && rc->family == AF_UNIX;
	pthread_mutex_unlock(&rc->mtx);
	return (0);
}

/*
 * Calculate CRC32 using SSE4.2; Intel or AMD Bulldozer+ CPUs only
 */
static __inline uint32_t
fast_crc32(void *buf, int len, uint32_t crcval)
{
	uint32_t q = len / sizeof(uint32_t);
	uint32_t *p = (uint32_t *)buf;

#ifdef __amd64__
	/* Adjacent rows need not be 64-bit aligned at odd resolutions. */
	uint64_t crc = crcval, pair;

	while (q >= 2) {
		memcpy(&pair, p, sizeof(pair));
		/* Keep the unaligned load in a register instead of spilling
		 * the temporary to the stack for a memory operand. */
		asm("crc32q %1, %0" : "+r" (crc) : "r" (pair));
		p += 2;
		q -= 2;
	}
	crcval = (uint32_t)crc;
#endif
	while (q--) {
		asm volatile (
			".byte 0xf2, 0xf, 0x38, 0xf1, 0xf1;"
			:"=S" (crcval)
			:"0" (crcval), "c" (*p)
		);
		p++;
	}

	return (crcval);
}

static int
rfb_send_update_header(struct rfb_softc *rc __unused, int cfd, int numrects)
{
	struct rfb_srvr_updt_msg supdt_msg;

	supdt_msg.type = 0;
	supdt_msg.pad = 0;
	supdt_msg.numrects = htons(numrects);

	return rfb_write(cfd, &supdt_msg,
	    sizeof(struct rfb_srvr_updt_msg));
}

static uint32_t
rfb_adjust_pixel(const struct pixfmt *fmt, uint32_t pixel)
{
	uint32_t value;

	value = (((pixel >> PIXEL_RED_SHIFT) & 0xff) << fmt->red_shift) |
	    (((pixel >> PIXEL_GREEN_SHIFT) & 0xff) << fmt->green_shift) |
	    (((pixel >> PIXEL_BLUE_SHIFT) & 0xff) << fmt->blue_shift);
	return (fmt->bigendian ? htobe32(value) : htole32(value));
}

static int
rfb_send_rect(struct rfb_softc *rc, int cfd, struct bhyvegc_image *gc,
    int x, int y, int w, int h)
{
	struct rfb_srvr_rect_hdr hdr;
	const uint32_t *src;
	uint32_t *pixels, *row;
	size_t size, bound;
	int i, j, error;

	hdr.x = htons(x);
	hdr.y = htons(y);
	hdr.width = htons(w);
	hdr.height = htons(h);

	size = (size_t)w * h * sizeof(uint32_t);
	src = gc->data + y * gc->width + x;
	if (w == gc->width && !rc->options.pixfmt.adjust_pixels) {
		pixels = __DECONST(uint32_t *, src);
	} else {
		if (size > rc->rectbuflen) {
			pixels = realloc(rc->rectbuf, size);
			if (pixels == NULL)
				return (-1);
			rc->rectbuf = pixels;
			rc->rectbuflen = size;
		}
		pixels = rc->rectbuf;
		for (i = 0, row = pixels; i < h; i++, row += w, src += gc->width) {
			if (rc->options.pixfmt.adjust_pixels) {
				for (j = 0; j < w; j++)
					row[j] = rfb_adjust_pixel(&rc->options.pixfmt,
					    src[j]);
			} else
				memcpy(row, src, w * sizeof(uint32_t));
		}
	}

	if (rc->options.zlib) {
		if (!rc->zlib_initialized) {
			memset(&rc->zstream, 0, sizeof(rc->zstream));
			if (deflateInit(&rc->zstream, Z_BEST_SPEED) != Z_OK)
				return (-1);
			rc->zlib_initialized = true;
		}
		/* Include room for the sync flush of the persistent zlib stream. */
		bound = deflateBound(&rc->zstream, size) + 64;
		if (bound > rc->zbuflen) {
			uint8_t *buf = realloc(rc->zbuf, bound);
			if (buf == NULL)
				return (-1);
			rc->zbuf = buf;
			rc->zbuflen = bound;
		}
		rc->zstream.next_in = (Bytef *)pixels;
		rc->zstream.avail_in = size;
		rc->zstream.next_out = rc->zbuf;
		rc->zstream.avail_out = rc->zbuflen;
		error = deflate(&rc->zstream, Z_SYNC_FLUSH);
		if (error != Z_OK || rc->zstream.avail_in != 0 ||
		    rc->zstream.avail_out == 0)
			return (-1);
		size = rc->zbuflen - rc->zstream.avail_out;

		hdr.encoding = htonl(RFB_ENCODING_ZLIB);
		return (rfb_write_rect(cfd, &hdr, rc->zbuf, size));
	}

	hdr.encoding = htonl(RFB_ENCODING_RAW);
	return (rfb_write_rect(cfd, &hdr, pixels, size));
}

#define	PIX_PER_CELL	32

/*
 * Compare one horizontal band of cells against the previous snapshot.
 * Once a row differs, copy the rest of the band and checksum the snapshot.
 * Never checksum the live framebuffer, which the guest can change mid-scan.
 */
static bool
rfb_update_band(uint32_t *dst, const uint32_t *src, int width, int rows)
{
	int row;

	for (row = 0; row < rows; row++) {
		if (memcmp(dst, src, width * sizeof(*dst)) != 0) {
			memcpy(dst, src, (rows - row) * width * sizeof(*dst));
			return (true);
		}
		dst += width;
		src += width;
	}
	return (false);
}

/*
 * Both paths use the same contiguous checksum loop.  Keep comparison and
 * copy decisions out of it, and use a constant size for full-width cells.
 */
static void
rfb_checksum_rows(struct rfb_softc *rc, int first, int rows, int xcells)
{
	uint32_t *buf, *crc;
	int x, y, cw, w;

	w = rc->width;
	for (y = first; y < first + rows; y++) {
		crc = rc->crc_tmp + (y / PIX_PER_CELL) * xcells;
		buf = rc->framebuf + y * w;
		if (rc->hw_crc) {
			for (x = 0; x < w / PIX_PER_CELL; x++) {
				crc[x] = fast_crc32(buf,
				    PIX_PER_CELL * sizeof(*buf), crc[x]);
				buf += PIX_PER_CELL;
			}
			cw = w % PIX_PER_CELL;
			if (cw != 0)
				crc[x] = fast_crc32(buf, cw * sizeof(*buf),
				    crc[x]);
		} else {
			for (x = 0; x < xcells; x++) {
				cw = MIN(w - x * PIX_PER_CELL, PIX_PER_CELL);
				crc[x] = (uint32_t)crc32(crc[x],
				    (Bytef *)buf, cw * sizeof(*buf));
				buf += cw;
			}
		}
	}
}

/*
 * Return 1 for a completed update, 0 when the outstanding request still
 * needs a frame, or -1 on connection failure.  The checksum and the wire
 * bytes are derived from the same framebuffer copy.
 */
static int
rfb_send_screen(struct rfb_softc *rc, int cfd, bool full)
{
	struct bhyvegc_image *image, frame;
	uint32_t *buf;
	size_t size;
	int x, y, w, h, xcells, ycells, changes, cw, ch, cell;
	int rects, start, end, bands, next_band;
	bool announce_ext;

	console_refresh();
	image = console_get_image();
	if (image == NULL)
		return (-1);
	frame = *image;
	w = frame.width;
	h = frame.height;
	if (frame.data == NULL || w <= 0 || h <= 0 ||
	    w > RFB_MAX_WIDTH || h > RFB_MAX_HEIGHT) {
		rc->force_full = true;
		return (0);
	}

	if (rc->width != w || rc->height != h) {
		/* The peer needs to know its new framebuffer dimensions first. */
		if (!rc->options.resize)
			return (-1);
		rc->width = w;
		rc->height = h;
		rc->force_full = true;
		if (rfb_send_resize_update_msg(rc, cfd) < 0)
			return (-1);
		return (1);
	}
	/*
	 * Input still uses the firmware coordinate space while a separate
	 * GPU supplies the display. Track resizes above, but avoid copying
	 * or checksumming a hidden framebuffer. Allow one in-flight frame
	 * during handoff and always restore a complete image on return.
	 */
	if (rc->options.input_only) {
		rc->force_full = true;
		return (0);
	}
	announce_ext = rc->options.extkeyevent && !rc->extkeyevent_sent;

	size = (size_t)w * h * sizeof(uint32_t);
	if (size > rc->framebuflen) {
		buf = realloc(rc->framebuf, size);
		if (buf == NULL)
			return (-1);
		rc->framebuf = buf;
		rc->framebuflen = size;
		full = true;
	}
	full |= rc->force_full || announce_ext;
	xcells = howmany(w, PIX_PER_CELL);
	ycells = howmany(h, PIX_PER_CELL);
	memset(rc->crc_tmp, 0, sizeof(uint32_t) * xcells * ycells);
	if (full || rc->dense) {
		memcpy(rc->framebuf, frame.data, size);
		rfb_checksum_rows(rc, 0, h, xcells);
	} else {
		for (y = 0; y < h; y += PIX_PER_CELL) {
			ch = MIN(h - y, PIX_PER_CELL);
			if (rfb_update_band(rc->framebuf + y * w,
			    frame.data + y * w, w, ch)) {
				rfb_checksum_rows(rc, y, ch, xcells);
			} else {
				cell = (y / PIX_PER_CELL) * xcells;
				memcpy(rc->crc_tmp + cell, rc->crc + cell,
				    xcells * sizeof(*rc->crc));
			}
		}
	}
	changes = 0;
	frame.data = rc->framebuf;
	/*
	 * Count modified cells for the full-frame threshold, but send only
	 * one rectangle per horizontal run within each row of cells.
	 */
	bands = next_band = rects = 0;
	for (cell = 0; cell < xcells * ycells; cell++) {
		if (rc->crc[cell] != rc->crc_tmp[cell]) {
			if (cell % xcells == 0 || rc->crc_tmp[cell - 1] == 0)
				rects++;
			if (cell >= next_band) {
				bands++;
				next_band = cell - cell % xcells + xcells;
			}
			rc->crc[cell] = rc->crc_tmp[cell];
			rc->crc_tmp[cell] = 1;
			changes++;
		} else
			rc->crc_tmp[cell] = 0;
	}

	/*
	 * Widespread changes make row comparisons extra work on the next
	 * scan.  A quiet scan restores the incremental path automatically.
	 */
	rc->dense = !full && bands * 2 >= ycells;
	if (full || changes * 100 >= xcells * ycells * RFB_SEND_ALL_THRESH) {
		if (rfb_send_update_header(rc, cfd, 1 + announce_ext) < 0)
			return (-1);
		if (announce_ext &&
		    rfb_send_extended_keyevent_rect(rc, cfd) < 0)
			return (-1);
		if (rfb_send_rect(rc, cfd, &frame, 0, 0, w, h) < 0)
			return (-1);
		if (announce_ext)
			rc->extkeyevent_sent = true;
		rc->force_full = false;
		return (1);
	}
	if (changes == 0)
		return (0);
	if (rfb_send_update_header(rc, cfd, rects) < 0)
		return (-1);

	cell = 0;
	for (y = 0; y < h; y += PIX_PER_CELL) {
		ch = MIN(h - y, PIX_PER_CELL);
		end = cell + xcells;
		while (cell < end) {
			if (rc->crc_tmp[cell] == 0) {
				cell++;
				continue;
			}
			start = cell;
			x = (start % xcells) * PIX_PER_CELL;
			do {
				cell++;
			} while (cell < end && rc->crc_tmp[cell] != 0);
			cw = MIN(w - x, (cell - start) * PIX_PER_CELL);
			if (rfb_send_rect(rc, cfd, &frame, x, y, cw, ch) < 0)
				return (-1);
		}
	}
	return (1);
}

static int
rfb_recv_update_msg(struct rfb_softc *rc, int cfd)
{
	struct rfb_updt_msg msg;

	if (rfb_read(cfd, (uint8_t *)&msg + 1, sizeof(msg) - 1) < 0)
		return (-1);

	pthread_mutex_lock(&rc->mtx);
	rc->update_all |= !msg.incremental;
	rc->pending = true;
	pthread_cond_signal(&rc->cond);
	pthread_mutex_unlock(&rc->mtx);
	return (0);
}

static void
rfb_input_received(struct rfb_softc *rc)
{
	pthread_mutex_lock(&rc->mtx);
	rc->input_pending = true;
	pthread_cond_signal(&rc->cond);
	pthread_mutex_unlock(&rc->mtx);
}

static int
rfb_key_event(struct rfb_softc *rc, bool down, uint32_t sym, uint32_t code)
{
	size_t i;

	for (i = 0; i < rc->nkeys; i++) {
		if (rc->keys[i].sym == sym && rc->keys[i].code == code)
			break;
	}
	if (down && i == rc->nkeys) {
		if (i == nitems(rc->keys))
			return (-1);
		rc->keys[rc->nkeys++] = (struct rfb_pressed_key){sym, code};
	} else if (!down && i < rc->nkeys) {
		rc->keys[i] = rc->keys[--rc->nkeys];
	}
	console_key_event(down, sym, code);
	rfb_input_received(rc);
	return (0);
}

static int
rfb_recv_key_msg(struct rfb_softc *rc, int cfd)
{
	struct rfb_key_msg msg;

	if (rfb_read(cfd, (uint8_t *)&msg + 1, sizeof(msg) - 1) < 0)
		return (-1);
	return (rfb_key_event(rc, msg.down != 0, ntohl(msg.sym), 0));
}

static int
rfb_recv_client_msg(struct rfb_softc *rc, int cfd)
{
	struct rfb_client_msg msg;
	struct rfb_extended_key_msg ext;

	if (rfb_read(cfd, (uint8_t *)&msg + 1, sizeof(msg) - 1) < 0 ||
	    msg.subtype != RFB_CLIENTMSG_EXT_KEYEVENT)
		return (-1);
	if (rfb_read(cfd, (uint8_t *)&ext + 2, sizeof(ext) - 2) < 0)
		return (-1);
	return (rfb_key_event(rc, ntohs(ext.down) != 0, ntohl(ext.sym),
	    ntohl(ext.code)));
}

static int
rfb_recv_ptr_msg(struct rfb_softc *rc, int cfd)
{
	struct rfb_ptr_msg msg;

	if (rfb_read(cfd, (uint8_t *)&msg + 1, sizeof(msg) - 1) < 0)
		return (-1);
	rc->buttons = msg.button;
	rc->ptr_x = ntohs(msg.x);
	rc->ptr_y = ntohs(msg.y);
	console_ptr_event(rc->buttons, rc->ptr_x, rc->ptr_y);
	rfb_input_received(rc);
	return (0);
}

static int
rfb_recv_cuttext_msg(struct rfb_softc *rc __unused, int cfd)
{
	struct rfb_cuttext_msg msg;
	unsigned char buf[4096];
	uint32_t remaining;
	size_t len;

	if (rfb_read(cfd, (uint8_t *)&msg + 1, sizeof(msg) - 1) < 0)
		return (-1);
	remaining = ntohl(msg.length);
	if (remaining > RFB_MAX_CLIPBOARD)
		return (-1);
	while (remaining != 0) {
		len = MIN(remaining, sizeof(buf));
		if (rfb_read(cfd, buf, len) < 0)
			return (-1);
		remaining -= len;
	}
	return (0);
}

static struct timespec
rfb_next_scan(struct timespec previous, int fps)
{
	previous.tv_nsec += 1000000000 / fps;
	if (previous.tv_nsec >= 1000000000) {
		previous.tv_sec++;
		previous.tv_nsec -= 1000000000;
	}
	return (previous);
}

static void *
rfb_wr_thr(void *arg)
{
	struct rfb_softc *rc = arg;
	struct timespec now, last = {0}, next = {0};
	unsigned int idle = 0;
	bool full;
	int cfd = rc->cfd, result;

	pthread_mutex_lock(&rc->mtx);
	while (rc->connected) {
		if (!rc->pending) {
			pthread_cond_wait(&rc->cond, &rc->mtx);
			continue;
		}
		if (rc->input_pending || rc->update_all) {
			idle = 0;
			rc->input_pending = false;
			next = rfb_next_scan(last, rc->fps);
		}
		clock_gettime(CLOCK_MONOTONIC, &now);
		if (timespeccmp(&now, &next, <)) {
			pthread_cond_timedwait(&rc->cond, &rc->mtx, &next);
			continue;
		}
		last = now;
		rc->pending = false;
		full = rc->update_all;
		rc->update_all = false;
		rc->options = rc->requested;
		pthread_mutex_unlock(&rc->mtx);

		result = rfb_send_screen(rc, cfd, full);

		pthread_mutex_lock(&rc->mtx);
		if (result < 0) {
			rc->connected = false;
			shutdown(cfd, SHUT_RDWR);
		} else if (result == 0) {
			/* Preserve any newer request from the reader. */
			rc->pending = true;
			rc->update_all |= full && !rc->options.input_only;
			if (idle < RFB_IDLE_SCANS)
				idle++;
		} else
			idle = 0;
		next = rfb_next_scan(last, idle >= RFB_IDLE_SCANS ?
		    MIN(rc->fps, RFB_IDLE_HZ) : rc->fps);
	}
	pthread_mutex_unlock(&rc->mtx);
	return (NULL);
}

static void
rfb_handle(struct rfb_softc *rc, int cfd)
{
	const char *vbuf = "RFB 003.008\n";
	unsigned char buf[80];
	const char *message = "Authentication failed";
	struct pollfd pfd = { .fd = cfd, .events = POLLIN };
	struct timeval timeout = { .tv_sec = RFB_IO_TIMEOUT };
	int on = 1;
	size_t i_key;

#ifndef NO_OPENSSL
	unsigned char challenge[AUTH_LENGTH];
	unsigned char keystr[PASSWD_LENGTH];
	unsigned char crypt_expected[AUTH_LENGTH];

	DES_key_schedule ks;
	int i;
#endif
	uint8_t client_ver;
	uint8_t auth_type;
	pthread_t tid;
	uint32_t sres = 0;
	int len;
	bool writer_started = false;

	rc->cfd = cfd;
	rc->requested = (struct rfb_options){0};
	rc->pending = false;
	rc->update_all = false;
	rc->input_pending = false;
	rc->extkeyevent_sent = false;
	rc->force_full = true;
	rc->nkeys = 0;
	rc->buttons = 0;
	if (setsockopt(cfd, SOL_SOCKET, SO_RCVTIMEO, &timeout,
	    sizeof(timeout)) < 0 ||
	    setsockopt(cfd, SOL_SOCKET, SO_SNDTIMEO, &timeout,
	    sizeof(timeout)) < 0)
		goto done;
	if (rc->family != AF_UNIX &&
	    setsockopt(cfd, IPPROTO_TCP, TCP_NODELAY, &on, sizeof(on)) < 0)
		goto done;

	/* 1a. Send server version */
	if (rfb_write(cfd, vbuf, strlen(vbuf)) <= 0)
		goto done;

	/* 1b. Read client version */
	len = rfb_read(cfd, buf, VERSION_LENGTH);
	if (len != VERSION_LENGTH ||
	    memcmp(vbuf, buf, VERSION_LENGTH - 2) != 0 ||
	    buf[VERSION_LENGTH - 1] != '\n') {
		goto done;
	}

	client_ver = buf[VERSION_LENGTH - 2];
	if (client_ver != CVERS_3_8 && client_ver != CVERS_3_7) {
		/* only recognize 3.3, 3.7 & 3.8. Others dflt to 3.3 */
		client_ver = CVERS_3_3;
	}

	/* 2a. Send security type */
	buf[0] = 1;

	/* In versions 3.7 & 3.8, it's 2-way handshake */
	/* For version 3.3, server says what the authentication type must be */
#ifndef NO_OPENSSL
	if (rc->password) {
		auth_type = SECURITY_TYPE_VNC_AUTH;
	} else {
		auth_type = SECURITY_TYPE_NONE;
	}
#else
	auth_type = SECURITY_TYPE_NONE;
#endif

	switch (client_ver) {
	case CVERS_3_7:
	case CVERS_3_8:
		buf[0] = 1;
		buf[1] = auth_type;
		if (rfb_write(cfd, buf, 2) <= 0)
			goto done;

		/* 2b. Read agreed security type */
		len = rfb_read(cfd, buf, 1);
		if (len <= 0)
			goto done;

		if (buf[0] != auth_type) {
			/* deny */
			sres = htonl(1);
			message = "Auth failed: authentication type mismatch";
			goto report_and_done;
		}
		break;
	case CVERS_3_3:
	default:
		be32enc(buf, auth_type);
		if (rfb_write(cfd, buf, 4) <= 0)
			goto done;
		break;
	}

	/* 2c. Do VNC authentication */
	switch (auth_type) {
	case SECURITY_TYPE_NONE:
		break;
	case SECURITY_TYPE_VNC_AUTH:
		/*
		 * The client encrypts the challenge with DES, using a password
		 * supplied by the user as the key.
		 * To form the key, the password is truncated to
		 * eight characters, or padded with null bytes on the right.
		 * The client then sends the resulting 16-bytes response.
		 */
#ifndef NO_OPENSSL
		strncpy(keystr, rc->password, PASSWD_LENGTH);

		/* VNC clients encrypts the challenge with all the bit fields
		 * in each byte of the password mirrored.
		 * Here we flip each byte of the keystr.
		 */
		for (i = 0; i < PASSWD_LENGTH; i++) {
			keystr[i] = (keystr[i] & 0xF0) >> 4
				  | (keystr[i] & 0x0F) << 4;
			keystr[i] = (keystr[i] & 0xCC) >> 2
				  | (keystr[i] & 0x33) << 2;
			keystr[i] = (keystr[i] & 0xAA) >> 1
				  | (keystr[i] & 0x55) << 1;
		}

		/* Initialize a 16-byte random challenge */
		arc4random_buf(challenge, sizeof(challenge));
		if (rfb_write(cfd, challenge, AUTH_LENGTH) <= 0)
			goto done;

		/* Receive the 16-byte challenge response */
		len = rfb_read(cfd, buf, AUTH_LENGTH);
		if (len <= 0)
			goto done;

		memcpy(crypt_expected, challenge, AUTH_LENGTH);

		/* Encrypt the Challenge with DES */
		DES_set_key((const_DES_cblock *)keystr, &ks);
		DES_ecb_encrypt((const_DES_cblock *)challenge,
				(const_DES_cblock *)crypt_expected,
				&ks, DES_ENCRYPT);
		DES_ecb_encrypt((const_DES_cblock *)(challenge + PASSWD_LENGTH),
				(const_DES_cblock *)(crypt_expected +
				PASSWD_LENGTH),
				&ks, DES_ENCRYPT);

		if (timingsafe_bcmp(crypt_expected, buf, AUTH_LENGTH) != 0) {
			message = "Auth Failed: Invalid Password.";
			sres = htonl(1);
		} else {
			sres = 0;
		}
#else
		sres = htonl(1);
		WPRINTF(("Auth not supported, no OpenSSL in your system"));
#endif

		break;
	}

	switch (client_ver) {
	case CVERS_3_7:
	case CVERS_3_8:
report_and_done:
		if (client_ver == CVERS_3_7 && auth_type == SECURITY_TYPE_NONE &&
		    sres == 0)
			break;
		/* 2d. Write back a status */
		if (rfb_write(cfd, &sres, 4) <= 0)
			goto done;

		if (sres) {
			/* 3.7 does not want string explaining cause */
			if (client_ver == CVERS_3_8) {
				be32enc(buf, strlen(message));
				if (rfb_write(cfd, buf, 4) <= 0)
					goto done;
				if (rfb_write(cfd, message, strlen(message)) <= 0)
					goto done;
			}
			goto done;
		}
		break;
	case CVERS_3_3:
	default:
		/* for VNC auth case send status */
		if (auth_type == SECURITY_TYPE_VNC_AUTH) {
			/* 2d. Write back a status */
			if (rfb_write(cfd, &sres, 4) <= 0)
				goto done;
		}
		if (sres) {
			goto done;
		}
		break;
	}
	/* 3a. Read client shared-flag byte */
	len = rfb_read(cfd, buf, 1);
	if (len <= 0)
		goto done;

	/* 4a. Write server-init info */
	if (rfb_send_server_init_msg(rc, cfd) < 0)
		goto done;

	rc->connected = true;
	if (pthread_create(&tid, NULL, rfb_wr_thr, rc) != 0)
		goto done;
	writer_started = true;
	pthread_set_name_np(tid, "rfbout");

	/* An idle connection may wait indefinitely for a message type. Once
	 * the message starts, the socket timeout bounds a stalled transfer. */
	for (;;) {
		do {
			len = poll(&pfd, 1, -1);
		} while (len < 0 && errno == EINTR);
		if (len <= 0 || rfb_read(cfd, buf, 1) < 0)
			break;

		switch (buf[0]) {
		case CS_SET_PIXEL_FORMAT:
			if (rfb_recv_set_pixfmt_msg(rc, cfd) < 0)
				goto done;
			break;
		case CS_SET_ENCODINGS:
			if (rfb_recv_set_encodings_msg(rc, cfd) < 0)
				goto done;
			break;
		case CS_UPDATE_MSG:
			if (rfb_recv_update_msg(rc, cfd) < 0)
				goto done;
			break;
		case CS_KEY_EVENT:
			if (rfb_recv_key_msg(rc, cfd) < 0)
				goto done;
			break;
		case CS_POINTER_EVENT:
			if (rfb_recv_ptr_msg(rc, cfd) < 0)
				goto done;
			break;
		case CS_CUT_TEXT:
			if (rfb_recv_cuttext_msg(rc, cfd) < 0)
				goto done;
			break;
		case CS_MSG_CLIENT_QEMU:
			if (rfb_recv_client_msg(rc, cfd) < 0)
				goto done;
			break;
		default:
			WPRINTF(("rfb unknown cli-code %d!", buf[0] & 0xff));
			goto done;
		}
	}
done:
	pthread_mutex_lock(&rc->mtx);
	rc->connected = false;
	pthread_cond_signal(&rc->cond);
	pthread_mutex_unlock(&rc->mtx);
	shutdown(cfd, SHUT_RDWR);
	if (writer_started)
		pthread_join(tid, NULL);
	if (rc->zlib_initialized) {
		deflateEnd(&rc->zstream);
		rc->zlib_initialized = false;
	}
	for (i_key = 0; i_key < rc->nkeys; i_key++)
		console_key_event(0, rc->keys[i_key].sym, rc->keys[i_key].code);
	if (rc->buttons != 0)
		console_ptr_event(0, rc->ptr_x, rc->ptr_y);
	rc->cfd = -1;
	/* Reclaim the large buffers when there is no viewer. */
	free(rc->framebuf);
	free(rc->rectbuf);
	free(rc->zbuf);
	rc->framebuf = rc->rectbuf = NULL;
	rc->zbuf = NULL;
	rc->framebuflen = rc->rectbuflen = rc->zbuflen = 0;
}

static void *
rfb_thr(void *arg)
{
	struct rfb_softc *rc = arg;
	sigset_t set;
	int cfd;

	sigemptyset(&set);
	sigaddset(&set, SIGPIPE);
	if (pthread_sigmask(SIG_BLOCK, &set, NULL) != 0)
		return (NULL);

	for (;;) {
		cfd = accept(rc->sfd, NULL, NULL);
		if (cfd < 0) {
			if (errno == EINTR || errno == ECONNABORTED)
				continue;
			warn("rfb: accept");
			break;
		}
		pthread_mutex_lock(&rc->mtx);
		rc->conn_wait = false;
		pthread_cond_signal(&rc->cond);
		pthread_mutex_unlock(&rc->mtx);
		rfb_handle(rc, cfd);
		close(cfd);
	}
	return (NULL);
}

static int
sse42_supported(void)
{
	u_int cpu_registers[4], ecx;

	do_cpuid(1, cpu_registers);

	ecx = cpu_registers[2];

	return ((ecx & CPUID2_SSE42) != 0);
}

int
rfb_init(sa_family_t family, const char *hostname, int port, int wait,
    const char *password, int fps, mode_t mode)
{
	struct rfb_softc *rc;
	struct addrinfo *ai = NULL, hints;
	struct sockaddr_un sun = { .sun_family = AF_UNIX };
	pthread_condattr_t attr;
	char servname[6], *pathcopy = NULL;
	int e, on = 1, dirfd = -1, pathfd = -1, cnt;
#ifndef WITHOUT_CAPSICUM
	cap_rights_t rights;
#endif

#ifdef NO_OPENSSL
	if (password != NULL) {
		EPRINTLN("rfb: password authentication requires OpenSSL");
		return (-1);
	}
#endif
	rc = calloc(1, sizeof(*rc));
	if (rc == NULL)
		return (-1);
	rc->sfd = -1;
	rc->cfd = -1;
	rc->family = family;
	rc->fps = fps;
	rc->password = password;

	cnt = howmany(RFB_MAX_WIDTH, PIX_PER_CELL) *
	    howmany(RFB_MAX_HEIGHT, PIX_PER_CELL);
	rc->crc = calloc(cnt, sizeof(uint32_t));
	rc->crc_tmp = calloc(cnt, sizeof(uint32_t));
	rc->fbnamelen = asprintf(&rc->fbname, "bhyve:%s",
	    get_config_value("name"));
	if (rc->crc == NULL || rc->crc_tmp == NULL || rc->fbnamelen < 0)
		goto error;

	snprintf(servname, sizeof(servname), "%d", port ? port : 5900);
	if (hostname == NULL || *hostname == '\0') {
		if (family == AF_UNIX)
			goto error;
#if defined(INET6) && !defined(INET)
		hostname = "::1";
#else
		hostname = family == AF_INET6 ? "::1" : "127.0.0.1";
#endif
	}

	if (family == AF_UNIX) {
		pathcopy = strdup(hostname);
		if (pathcopy == NULL)
			goto error;
		dirfd = open(dirname(pathcopy), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
		if (dirfd < 0)
			goto error;
		strcpy(pathcopy, hostname);
		if (strlcpy(sun.sun_path, basename(pathcopy),
		    sizeof(sun.sun_path)) >= sizeof(sun.sun_path)) {
			EPRINTLN("rfb: socket path too long");
			goto error;
		}
		sun.sun_len = SUN_LEN(&sun);
		rc->sfd = socket(AF_UNIX, SOCK_STREAM, 0);
	} else {
		memset(&hints, 0, sizeof(hints));
		hints.ai_socktype = SOCK_STREAM;
		hints.ai_family = family;
		hints.ai_flags = AI_NUMERICHOST | AI_NUMERICSERV | AI_PASSIVE;
		e = getaddrinfo(hostname, servname, &hints, &ai);
		if (e != 0) {
			EPRINTLN("getaddrinfo: %s", gai_strerror(e));
			goto error;
		}
		rc->sfd = socket(ai->ai_family, ai->ai_socktype, 0);
	}
	if (rc->sfd < 0)
		goto error;

	if (family == AF_UNIX) {
		/* Refuse an existing endpoint. The monitor owns socket cleanup. */
		if (bindat(dirfd, rc->sfd, (struct sockaddr *)&sun,
		    sun.sun_len) < 0)
			goto error;
		pathfd = openat(dirfd, sun.sun_path,
		    O_PATH | O_NOFOLLOW | O_CLOEXEC);
		if (pathfd < 0 ||
		    fchmodat(pathfd, "", mode, AT_EMPTY_PATH) < 0 ||
		    pci_vtcon_register_cleanup(dirfd, sun.sun_path) < 0)
			goto error;
	} else {
		setsockopt(rc->sfd, SOL_SOCKET, SO_REUSEADDR, &on, sizeof(on));
		if (bind(rc->sfd, ai->ai_addr, ai->ai_addrlen) < 0)
			goto error;
	}
	if (listen(rc->sfd, 1) < 0)
		goto error;

#ifndef WITHOUT_CAPSICUM
	cap_rights_init(&rights, CAP_ACCEPT, CAP_EVENT, CAP_READ, CAP_WRITE,
	    CAP_SETSOCKOPT, CAP_SHUTDOWN);
	if (caph_rights_limit(rc->sfd, &rights) == -1)
		errx(EX_OSERR, "Unable to apply rights for sandbox");
#endif

	rc->hw_crc = sse42_supported();
	rc->conn_wait = wait != 0;
	if (pthread_mutex_init(&rc->mtx, NULL) != 0)
		goto error;
	if (pthread_condattr_init(&attr) != 0)
		goto mutex_error;
	e = pthread_condattr_setclock(&attr, CLOCK_MONOTONIC);
	if (e == 0)
		e = pthread_cond_init(&rc->cond, &attr);
	pthread_condattr_destroy(&attr);
	if (e != 0)
		goto mutex_error;
	if (pthread_create(&rc->tid, NULL, rfb_thr, rc) != 0)
		goto cond_error;
	pthread_set_name_np(rc->tid, "rfb");

	if (wait) {
		pthread_mutex_lock(&rc->mtx);
		while (rc->conn_wait)
			pthread_cond_wait(&rc->cond, &rc->mtx);
		pthread_mutex_unlock(&rc->mtx);
	}
	if (pathfd >= 0)
		close(pathfd);
	if (dirfd >= 0)
		close(dirfd);
	free(pathcopy);
	if (ai != NULL)
		freeaddrinfo(ai);
	return (0);

cond_error:
	pthread_cond_destroy(&rc->cond);
mutex_error:
	pthread_mutex_destroy(&rc->mtx);
error:
	warn("rfb: initialization failed");
	if (pathfd >= 0) {
		(void)funlinkat(dirfd, sun.sun_path, pathfd, 0);
		close(pathfd);
	}
	if (dirfd >= 0)
		close(dirfd);
	free(pathcopy);
	if (ai != NULL)
		freeaddrinfo(ai);
	if (rc->sfd != -1)
		close(rc->sfd);
	free(rc->crc);
	free(rc->crc_tmp);
	free(rc->fbname);
	free(rc);
	return (-1);
}
