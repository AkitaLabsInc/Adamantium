/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2011 NetApp, Inc.
 * All rights reserved.
 * Copyright 2020-2021 Joyent, Inc.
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
 * THIS SOFTWARE IS PROVIDED BY NETAPP, INC ``AS IS'' AND
 * ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
 * ARE DISCLAIMED.  IN NO EVENT SHALL NETAPP, INC OR CONTRIBUTORS BE LIABLE
 * FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
 * DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS
 * OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
 * HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
 * LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY
 * OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF
 * SUCH DAMAGE.
 */

#include <sys/param.h>
#include <sys/linker_set.h>
#include <sys/stat.h>
#include <sys/uio.h>
#include <sys/ioctl.h>
#include <sys/disk.h>

#include <machine/vmm_snapshot.h>

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>
#include <assert.h>
#include <pthread.h>
#include <md5.h>

#include "bhyverun.h"
#include "config.h"
#include "config_schema.h"
#include "debug.h"
#include "pci_emul.h"
#include "virtio.h"
#include "block_if.h"

#define	VTBLK_BSIZE	512
#define	VTBLK_RINGSZ	128

_Static_assert(VTBLK_RINGSZ <= BLOCKIF_RING_MAX, "Each ring entry must be able to queue a request");

#define	VTBLK_S_OK	0
#define	VTBLK_S_IOERR	1
#define	VTBLK_S_UNSUPP	2

#define	VTBLK_BLK_ID_BYTES	20 + 1

static const struct config_option vtblk_config_options[] = {
	{ "modern", CONFIG_OPTION_BOOL },
	{ "num_queues", CONFIG_OPTION_INTEGER },
	{ "serial", CONFIG_OPTION_STRING },
};

static const struct config_option_set vtblk_config_option_set = {
	.prefix = "pci.B.S.F.",
	.base = &blockif_config_option_set,
	.options = vtblk_config_options,
	.count = nitems(vtblk_config_options),
};
CONFIG_OPTION_SET(vtblk_config_option_set);

/* Capability bits */
#define	VTBLK_F_BARRIER		(1 << 0)	/* Does host support barriers? */
#define	VTBLK_F_SIZE_MAX	(1 << 1)	/* Indicates maximum segment size */
#define	VTBLK_F_SEG_MAX		(1 << 2)	/* Indicates maximum # of segments */
#define	VTBLK_F_GEOMETRY	(1 << 4)	/* Legacy geometry available  */
#define	VTBLK_F_RO		(1 << 5)	/* Disk is read-only */
#define	VTBLK_F_BLK_SIZE	(1 << 6)	/* Block size of disk is available*/
#define	VTBLK_F_SCSI		(1 << 7)	/* Supports scsi command passthru */
#define	VTBLK_F_FLUSH		(1 << 9)	/* Writeback mode enabled after reset */
#define	VTBLK_F_WCE		(1 << 9)	/* Legacy alias for FLUSH */
#define	VTBLK_F_TOPOLOGY	(1 << 10)	/* Topology information is available */
#define	VTBLK_F_CONFIG_WCE	(1 << 11)	/* Writeback mode available in config */
#define	VTBLK_F_MQ		(1 << 12)	/* Multi-Queue */
#define	VTBLK_F_DISCARD		(1 << 13)	/* Trim blocks */
#define	VTBLK_F_WRITE_ZEROES	(1 << 14)	/* Write zeros */

/*
 * Host capabilities
 */
#define	VTBLK_S_HOSTCAPS      \
  ( VTBLK_F_SEG_MAX  |						    \
    VTBLK_F_BLK_SIZE |						    \
    VTBLK_F_FLUSH    |						    \
    VTBLK_F_TOPOLOGY |						    \
    VIRTIO_RING_F_INDIRECT_DESC )	/* indirect descriptors */

/*
 * The current blockif_delete() interface only allows a single delete
 * request at a time.
 */
#define	VTBLK_MAX_DISCARD_SEG	1

/*
 * An arbitrary limit to prevent excessive latency due to large
 * delete requests.
 */
#define	VTBLK_MAX_DISCARD_SECT	((16 << 20) / VTBLK_BSIZE)	/* 16 MiB */

/*
 * Config space "registers"
 */
struct vtblk_config {
	uint64_t	vbc_capacity;
	uint32_t	vbc_size_max;
	uint32_t	vbc_seg_max;
	struct {
		uint16_t cylinders;
		uint8_t heads;
		uint8_t sectors;
	} vbc_geometry;
	uint32_t	vbc_blk_size;
	struct {
		uint8_t physical_block_exp;
		uint8_t alignment_offset;
		uint16_t min_io_size;
		uint32_t opt_io_size;
	} vbc_topology;
	uint8_t		vbc_writeback;
	uint8_t		unused0[1];
	uint16_t	num_queues;
	uint32_t	max_discard_sectors;
	uint32_t	max_discard_seg;
	uint32_t	discard_sector_alignment;
	uint32_t	max_write_zeroes_sectors;
	uint32_t	max_write_zeroes_seg;
	uint8_t		write_zeroes_may_unmap;
	uint8_t		unused1[3];
} __packed;

/*
 * Fixed-size block header
 */
struct virtio_blk_hdr {
#define	VBH_OP_READ		0
#define	VBH_OP_WRITE		1
#define	VBH_OP_SCSI_CMD		2
#define	VBH_OP_SCSI_CMD_OUT	3
#define	VBH_OP_FLUSH		4
#define	VBH_OP_FLUSH_OUT	5
#define	VBH_OP_IDENT		8
#define	VBH_OP_DISCARD		11
#define	VBH_OP_WRITE_ZEROES	13

#define	VBH_FLAG_BARRIER	0x80000000	/* OR'ed into vbh_type */
	uint32_t	vbh_type;
	uint32_t	vbh_ioprio;
	uint64_t	vbh_sector;
} __packed;

/*
 * Debug printf
 */
static int pci_vtblk_debug;
#define	DPRINTF(params) if (pci_vtblk_debug) PRINTLN params
#define	WPRINTF(params) PRINTLN params

struct pci_vtblk_ioreq {
	struct blockif_req		io_req;
	struct pci_vtblk_softc		*io_sc;
	struct vqueue_info		*io_vq;
	uint8_t				*io_status;
	uint16_t			io_idx;
	uint32_t			io_read_len;
	bool				io_pending;
};

struct virtio_blk_discard_write_zeroes {
	uint64_t	sector;
	uint32_t	num_sectors;
	struct {
		uint32_t unmap:1;
		uint32_t reserved:31;
	} flags;
};

/*
 * Per-device softc
 */
struct pci_vtblk_softc {
	struct virtio_softc vbsc_vs;
	pthread_mutex_t vsc_mtx;
	pthread_cond_t vbsc_idle;
	unsigned int vbsc_pending;
	struct vqueue_info *vbsc_vqs;
	struct vtblk_config vbsc_cfg;
	struct virtio_consts vbsc_consts;
	struct blockif_ctxt *bc;
	char vbsc_ident[VTBLK_BLK_ID_BYTES];
	struct pci_vtblk_ioreq *vbsc_ios;
};

static void pci_vtblk_reset(void *);
static void pci_vtblk_notify(void *, struct vqueue_info *);
static int pci_vtblk_cfgread(void *, int, int, uint32_t *);
static int pci_vtblk_cfgwrite(void *, int, int, uint32_t);
#ifdef BHYVE_SNAPSHOT
static void pci_vtblk_pause(void *);
static void pci_vtblk_resume(void *);
static int pci_vtblk_snapshot(void *, struct vm_snapshot_meta *);
#endif

static struct virtio_consts vtblk_vi_consts = {
	.vc_name =	"vtblk",
	.vc_nvq =	1,
	.vc_cfgsize =	sizeof(struct vtblk_config),
	.vc_reset =	pci_vtblk_reset,
	.vc_qnotify =	pci_vtblk_notify,
	.vc_cfgread =	pci_vtblk_cfgread,
	.vc_cfgwrite =	pci_vtblk_cfgwrite,
	.vc_apply_features = NULL,
	.vc_hv_caps =	VTBLK_S_HOSTCAPS,
#ifdef BHYVE_SNAPSHOT
	.vc_pause =	pci_vtblk_pause,
	.vc_resume =	pci_vtblk_resume,
	.vc_snapshot =	pci_vtblk_snapshot,
#endif
};

static void
pci_vtblk_reset(void *vsc)
{
	struct pci_vtblk_softc *sc = vsc;

	DPRINTF(("vtblk: device reset requested !"));
	/* The driver may reuse all of its DMA buffers once reset completes. */
	while (sc->vbsc_pending != 0)
		pthread_cond_wait(&sc->vbsc_idle, &sc->vsc_mtx);
	vi_reset_dev(&sc->vbsc_vs);
}

static void
pci_vtblk_done_locked(struct pci_vtblk_ioreq *io, int err, uint32_t written)
{
	/* convert errno into a virtio block error return */
	if (err == EOPNOTSUPP || err == ENOSYS)
		*io->io_status = VTBLK_S_UNSUPP;
	else if (err != 0)
		*io->io_status = VTBLK_S_IOERR;
	else
		*io->io_status = VTBLK_S_OK;

	/*
	 * Return the descriptor back to the host.
	 * Include the device-written data and status byte in the used length.
	 */
	vq_relchain(io->io_vq, io->io_idx, written + 1);
}

#ifdef BHYVE_SNAPSHOT
static void
pci_vtblk_pause(void *vsc)
{
	struct pci_vtblk_softc *sc = vsc;

	DPRINTF(("vtblk: device pause requested !\n"));
	blockif_pause(sc->bc);
}

static void
pci_vtblk_resume(void *vsc)
{
	struct pci_vtblk_softc *sc = vsc;

	DPRINTF(("vtblk: device resume requested !\n"));
	blockif_resume(sc->bc);
}

static int
pci_vtblk_snapshot(void *vsc, struct vm_snapshot_meta *meta)
{
	int ret;
	struct pci_vtblk_softc *sc = vsc;

	SNAPSHOT_VAR_OR_LEAVE(sc->vbsc_cfg, meta, ret, done);
	SNAPSHOT_BUF_OR_LEAVE(sc->vbsc_ident, sizeof(sc->vbsc_ident),
			      meta, ret, done);

done:
	return (ret);
}
#endif

static void
pci_vtblk_done(struct blockif_req *br, int err)
{
	struct pci_vtblk_ioreq *io = br->br_param;
	struct pci_vtblk_softc *sc = io->io_sc;
	uint32_t written;

	pthread_mutex_lock(&sc->vsc_mtx);
	assert(io->io_pending);
	if (!sc->vbsc_vs.vs_resetting) {
		written = 0;
		if (io->io_read_len != 0 && br->br_resid >= 0 &&
		    br->br_resid <= io->io_read_len)
			written = io->io_read_len - br->br_resid;
		if (err == 0 && br->br_resid != 0)
			err = EIO;
		pci_vtblk_done_locked(io, err, written);
		vq_endchains(io->io_vq, 0);
	}
	io->io_pending = false;
	if (--sc->vbsc_pending == 0)
		pthread_cond_signal(&sc->vbsc_idle);
	pthread_mutex_unlock(&sc->vsc_mtx);
}

static bool
pci_vtblk_range_valid(struct pci_vtblk_softc *sc, uint64_t sector,
    size_t length)
{
	uint64_t capacity, offset;
	uint32_t sectsz;

	capacity = sc->vbsc_cfg.vbc_capacity;
	sectsz = sc->vbsc_cfg.vbc_blk_size;
	if (sectsz == 0 || capacity > OFF_MAX / VTBLK_BSIZE ||
	    sector > capacity || length > (capacity - sector) * VTBLK_BSIZE)
		return (false);
	offset = sector * VTBLK_BSIZE;
	return (offset % sectsz == 0 && length % sectsz == 0);
}

static bool
pci_vtblk_proc(struct pci_vtblk_softc *sc, struct vqueue_info *vq)
{
	struct virtio_blk_hdr vbh;
	struct pci_vtblk_ioreq *io;
	struct virtio_blk_discard_write_zeroes discard;
	struct blockif_req *br;
	struct vi_req req;
	struct iovec iov[BLOCKIF_IOV_MAX + 2];
	size_t copied, len, iolen, readable, writable;
	uint8_t *status;
	int i, n, err;

	n = vq_getchain(vq, iov, nitems(iov), &req);
	if (n == 0)
		return (false);
	if (n < 2 || n > (int)nitems(iov) || req.readable == 0 ||
	    req.writable == 0 || req.readable + req.writable != n ||
	    vq->vq_num >= sc->vbsc_consts.vc_nvq ||
	    req.idx >= VTBLK_RINGSZ || req.idx >= vq->vq_qsize)
		goto malformed;

	io = &sc->vbsc_ios[vq->vq_num * VTBLK_RINGSZ + req.idx];
	if (io->io_pending)
		goto malformed;

	/* The header and trailing status may share descriptors with data. */
	copied = 0;
	for (i = 0; i < req.readable && copied < sizeof(vbh); i++) {
		len = MIN(iov[i].iov_len, sizeof(vbh) - copied);
		memcpy((uint8_t *)&vbh + copied, iov[i].iov_base, len);
		iov[i].iov_base = (uint8_t *)iov[i].iov_base + len;
		iov[i].iov_len -= len;
		copied += len;
	}
	if (copied != sizeof(vbh))
		goto malformed;
	for (i = n - 1; i >= req.readable; i--) {
		if (iov[i].iov_len != 0)
			break;
	}
	if (i < req.readable)
		goto malformed;
	status = (uint8_t *)iov[i].iov_base + --iov[i].iov_len;

	io->io_status = status;
	io->io_read_len = 0;
	br = &io->io_req;
	br->br_iovcnt = 0;
	br->br_offset = 0;
	br->br_resid = 0;
	readable = writable = iolen = 0;
	for (i = 0; i < n; i++) {
		len = iov[i].iov_len;
		if (len == 0)
			continue;
		if (br->br_iovcnt == BLOCKIF_IOV_MAX || len > UINT32_MAX - 1 - iolen)
			goto invalid;
		br->br_iov[br->br_iovcnt++] = iov[i];
		iolen += len;
		if (i < req.readable)
			readable += len;
		else
			writable += len;
	}
	br->br_resid = iolen;

	switch (vbh.vbh_type) {
	case VBH_OP_READ:
	case VBH_OP_WRITE:
		if ((vbh.vbh_type == VBH_OP_READ ? readable : writable) != 0 ||
		    !pci_vtblk_range_valid(sc, vbh.vbh_sector, iolen))
			goto invalid;
		br->br_offset = vbh.vbh_sector * VTBLK_BSIZE;
		if (vbh.vbh_type == VBH_OP_READ) {
			io->io_read_len = iolen;
			err = blockif_read(sc->bc, br);
		} else {
			err = blockif_write(sc->bc, br);
		}
		break;
	case VBH_OP_DISCARD:
		if (writable != 0 || readable != sizeof(discard))
			goto invalid;
		copied = 0;
		for (i = 0; i < br->br_iovcnt; i++) {
			len = br->br_iov[i].iov_len;
			if (len > sizeof(discard) - copied)
				goto invalid;
			memcpy((uint8_t *)&discard + copied,
			    br->br_iov[i].iov_base, len);
			copied += len;
		}
		if (copied != sizeof(discard))
			goto invalid;
		if (discard.flags.unmap != 0 || discard.flags.reserved != 0) {
			pci_vtblk_done_locked(io, EOPNOTSUPP, 0);
			return (true);
		}
		if (discard.num_sectors > VTBLK_MAX_DISCARD_SECT ||
		    !pci_vtblk_range_valid(sc, discard.sector,
		    discard.num_sectors * VTBLK_BSIZE))
			goto invalid;
		br->br_offset = discard.sector * VTBLK_BSIZE;
		br->br_resid = discard.num_sectors * VTBLK_BSIZE;
		br->br_iovcnt = 0;
		err = blockif_delete(sc->bc, br);
		break;
	case VBH_OP_FLUSH:
	case VBH_OP_FLUSH_OUT:
		if (iolen != 0)
			goto invalid;
		err = blockif_flush(sc->bc, br);
		break;
	case VBH_OP_IDENT:
		if (readable != 0 || writable < VTBLK_BLK_ID_BYTES - 1)
			goto invalid;
		copied = 0;
		for (i = 0; i < br->br_iovcnt && copied < VTBLK_BLK_ID_BYTES - 1;
		    i++) {
			len = MIN(br->br_iov[i].iov_len, VTBLK_BLK_ID_BYTES - 1 - copied);
			memcpy(br->br_iov[i].iov_base, sc->vbsc_ident + copied, len);
			copied += len;
		}
		pci_vtblk_done_locked(io, 0, copied);
		return (true);
	default:
		pci_vtblk_done_locked(io, EOPNOTSUPP, 0);
		return (true);
	}
	if (err != 0) {
		pci_vtblk_done_locked(io, err, 0);
		return (true);
	}
	io->io_pending = true;
	sc->vbsc_pending++;
	return (true);

invalid:
	pci_vtblk_done_locked(io, EINVAL, 0);
	return (true);
malformed:
	WPRINTF(("vtblk: malformed or busy descriptor on queue %u", vq->vq_num));
	vi_needs_reset(&sc->vbsc_vs);
	return (false);
}

static void
pci_vtblk_notify(void *vsc, struct vqueue_info *vq)
{
	struct pci_vtblk_softc *sc = vsc;
	struct virtio_softc *vs = &sc->vbsc_vs;
	bool event_idx;

	if (vq->vq_num != 0 && (vs->vs_negotiated_caps & VTBLK_F_MQ) == 0) {
		vi_needs_reset(vs);
		return;
	}
	event_idx = (vs->vs_negotiated_caps & VIRTIO_RING_F_EVENT_IDX) != 0;
	do {
		if (event_idx)
			atomic_store_rel_16(&VQ_AVAIL_EVENT_IDX(vq), vq->vq_last_avail - 1);
		while (vq_has_descs(vq)) {
			if (!pci_vtblk_proc(sc, vq))
				return;
		}
		if (event_idx) {
			atomic_store_rel_16(&VQ_AVAIL_EVENT_IDX(vq), vq->vq_last_avail);
			atomic_thread_fence_seq_cst();
		}
	} while (vq_has_descs(vq));
	vq_endchains(vq, 1);
}

static void
pci_vtblk_resized(struct blockif_ctxt *bctxt __unused, void *arg,
    size_t new_size)
{
	struct pci_vtblk_softc *sc;

	sc = arg;

	pthread_mutex_lock(&sc->vsc_mtx);
	sc->vbsc_cfg.vbc_capacity = new_size / VTBLK_BSIZE; /* 512-byte units */
	sc->vbsc_vs.vs_config_generation++;
	vi_interrupt(&sc->vbsc_vs, VIRTIO_PCI_ISR_CONFIG,
	    sc->vbsc_vs.vs_msix_cfg_idx);
	pthread_mutex_unlock(&sc->vsc_mtx);
}

static int
pci_vtblk_init(struct pci_devinst *pi, nvlist_t *nvl)
{
	char bident[sizeof("XXX:XXX")];
	struct blockif_ctxt *bctxt;
	const char *path, *serial, *value, *errstr;
	MD5_CTX mdctx;
	u_char digest[16];
	struct pci_vtblk_softc *sc;
	off_t size;
	unsigned int queues, i;
	int sectsz, sts, sto, err;
	bool modern;

	queues = 1;
	value = get_config_value_node(nvl, "num_queues");
	if (value != NULL) {
		queues = strtonum(value, 1, BLOCKIF_MAX_QUEUES, &errstr);
		if (errstr != NULL) {
			EPRINTLN("virtio-blk: invalid number of queues: %s", value);
			return (1);
		}
	}
	modern = get_config_bool_node_default(nvl, "modern", queues > 1);

	/*
	 * The supplied backing file has to exist
	 */
	snprintf(bident, sizeof(bident), "%u:%u", pi->pi_slot, pi->pi_func);
	bctxt = blockif_open_queues(nvl, bident, queues);
	if (bctxt == NULL) {
		perror("Could not open backing file");
		return (1);
	}

	if (blockif_add_boot_device(pi, bctxt)) {
		perror("Invalid boot device");
		blockif_close(bctxt);
		return (1);
	}

	size = blockif_size(bctxt);
	sectsz = blockif_sectsz(bctxt);
	blockif_psectsz(bctxt, &sts, &sto);

	sc = calloc(1, sizeof(struct pci_vtblk_softc));
	if (sc == NULL) {
		blockif_close(bctxt);
		return (1);
	}
	sc->bc = bctxt;
	sc->vbsc_vqs = calloc(queues, sizeof(*sc->vbsc_vqs));
	sc->vbsc_ios = calloc(queues * VTBLK_RINGSZ, sizeof(*sc->vbsc_ios));
	if (sc->vbsc_vqs == NULL || sc->vbsc_ios == NULL)
		goto fail;
	for (i = 0; i < queues * VTBLK_RINGSZ; i++) {
		struct pci_vtblk_ioreq *io = &sc->vbsc_ios[i];
		io->io_req.br_callback = pci_vtblk_done;
		io->io_req.br_param = io;
		io->io_sc = sc;
		io->io_vq = &sc->vbsc_vqs[i / VTBLK_RINGSZ];
		io->io_idx = i % VTBLK_RINGSZ;
	}

	bcopy(&vtblk_vi_consts, &sc->vbsc_consts, sizeof (vtblk_vi_consts));
	if (blockif_candelete(sc->bc))
		sc->vbsc_consts.vc_hv_caps |= VTBLK_F_DISCARD;
	sc->vbsc_consts.vc_nvq = queues;
	if (queues > 1)
		sc->vbsc_consts.vc_hv_caps |= VTBLK_F_MQ;
	if (blockif_is_ro(sc->bc))
		sc->vbsc_consts.vc_hv_caps |= VTBLK_F_RO;
	if (modern) {
		sc->vbsc_consts.vc_hv_caps |= VIRTIO_F_VERSION_1 |
		    VIRTIO_RING_F_EVENT_IDX;
	}

	if (pthread_mutex_init(&sc->vsc_mtx, NULL) != 0)
		goto fail;
	if (pthread_cond_init(&sc->vbsc_idle, NULL) != 0)
		goto fail_mutex;

	/* init virtio softc and virtqueues */
	vi_softc_linkup(&sc->vbsc_vs, &sc->vbsc_consts, sc, pi, sc->vbsc_vqs);
	sc->vbsc_vs.vs_mtx = &sc->vsc_mtx;

	for (i = 0; i < queues; i++)
		sc->vbsc_vqs[i].vq_qsize = VTBLK_RINGSZ;

	/*
	 * If an explicit identifier is not given, create an
	 * identifier using parts of the md5 sum of the filename.
	 */
	bzero(sc->vbsc_ident, VTBLK_BLK_ID_BYTES);
	if ((serial = get_config_value_node(nvl, "serial")) != NULL ||
	    (serial = get_config_value_node(nvl, "ser")) != NULL) {
		strlcpy(sc->vbsc_ident, serial, VTBLK_BLK_ID_BYTES);
	} else {
		path = get_config_value_node(nvl, "path");
		MD5Init(&mdctx);
		MD5Update(&mdctx, path, strlen(path));
		MD5Final(digest, &mdctx);
		snprintf(sc->vbsc_ident, VTBLK_BLK_ID_BYTES,
		    "BHYVE-%02X%02X-%02X%02X-%02X%02X",
		    digest[0], digest[1], digest[2], digest[3], digest[4],
		    digest[5]);
	}

	/* setup virtio block config space */
	sc->vbsc_cfg.vbc_capacity = size / VTBLK_BSIZE; /* 512-byte units */
	sc->vbsc_cfg.vbc_size_max = 0;	/* not negotiated */

	/*
	 * If Linux is presented with a seg_max greater than the virtio queue
	 * size, it can stumble into situations where it violates its own
	 * invariants and panics.  For safety, we keep seg_max clamped, paying
	 * heed to the two extra descriptors needed for the header and status
	 * of a request.
	 */
	sc->vbsc_cfg.vbc_seg_max = MIN(VTBLK_RINGSZ - 2, BLOCKIF_IOV_MAX);
	sc->vbsc_cfg.vbc_geometry.cylinders = 0;	/* no geometry */
	sc->vbsc_cfg.vbc_geometry.heads = 0;
	sc->vbsc_cfg.vbc_geometry.sectors = 0;
	sc->vbsc_cfg.vbc_blk_size = sectsz;
	sc->vbsc_cfg.vbc_topology.physical_block_exp =
	    (sts > sectsz) ? (ffsll(sts / sectsz) - 1) : 0;
	sc->vbsc_cfg.vbc_topology.alignment_offset =
	    (sto != 0) ? ((sts - sto) / sectsz) : 0;
	sc->vbsc_cfg.vbc_topology.min_io_size = 0;
	sc->vbsc_cfg.vbc_topology.opt_io_size = 0;
	sc->vbsc_cfg.vbc_writeback = 0;
	if (queues > 1 || modern)
		sc->vbsc_cfg.num_queues = queues;
	sc->vbsc_cfg.max_discard_sectors = VTBLK_MAX_DISCARD_SECT;
	sc->vbsc_cfg.max_discard_seg = VTBLK_MAX_DISCARD_SEG;
	sc->vbsc_cfg.discard_sector_alignment = MAX(sectsz, sts) / VTBLK_BSIZE;

	/*
	 * Should we move some of this into virtio.c?  Could
	 * have the device, class, and subdev_0 as fields in
	 * the virtio constants structure.
	 */
	pci_set_cfgdata16(pi, PCIR_DEVICE,
	    modern ? VIRTIO_DEV_BLOCK_MODERN : VIRTIO_DEV_BLOCK);
	pci_set_cfgdata16(pi, PCIR_VENDOR, VIRTIO_VENDOR);
	pci_set_cfgdata8(pi, PCIR_CLASS, PCIC_STORAGE);
	pci_set_cfgdata16(pi, PCIR_SUBDEV_0,
	    modern ? VIRTIO_DEV_BLOCK_MODERN : VIRTIO_ID_BLOCK);
	pci_set_cfgdata16(pi, PCIR_SUBVEND_0, VIRTIO_VENDOR);
	if (modern)
		pci_set_cfgdata8(pi, PCIR_REVID, 1);

	if (vi_intr_init(&sc->vbsc_vs, 1, fbsdrun_virtio_msix()))
		goto fail_link;
	if (modern) {
		if (vi_set_modern_bar(&sc->vbsc_vs, 0) != 0)
			goto fail_link;
	} else {
		vi_set_io_bar(&sc->vbsc_vs, 0);
	}
	if ((err = blockif_register_resize_callback(sc->bc, pci_vtblk_resized,
	    sc)) != 0) {
		WPRINTF(("vtblk: resize callback registration failed: %s",
		    strerror(err)));
	}
	return (0);

fail_link:
	pi->pi_arg = NULL;
	pthread_mutex_destroy(&sc->vbsc_vs.vs_isr_mtx);
fail_cond:
	pthread_cond_destroy(&sc->vbsc_idle);
fail_mutex:
	pthread_mutex_destroy(&sc->vsc_mtx);
fail:
	blockif_close(sc->bc);
	free(sc->vbsc_vqs);
	free(sc->vbsc_ios);
	free(sc);
	return (1);
}

static int
pci_vtblk_cfgwrite(void *vsc __unused, int offset, int size __unused,
    uint32_t value __unused)
{

	DPRINTF(("vtblk: write to readonly reg %d", offset));
	return (1);
}

static int
pci_vtblk_cfgread(void *vsc, int offset, int size, uint32_t *retval)
{
	struct pci_vtblk_softc *sc = vsc;
	void *ptr;

	if (offset < 0 || size <= 0 || (size_t)size > sizeof(*retval) ||
	    (size_t)offset > sizeof(sc->vbsc_cfg) ||
	    (size_t)size > sizeof(sc->vbsc_cfg) - (size_t)offset)
		return (1);
	ptr = (uint8_t *)&sc->vbsc_cfg + offset;
	memset(retval, 0, sizeof(*retval));
	memcpy(retval, ptr, size);
	return (0);
}

static const struct pci_devemu pci_de_vblk = {
	.pe_emu =	"virtio-blk",
	.pe_init =	pci_vtblk_init,
	.pe_legacy_config = blockif_legacy_config,
	.pe_cfgread = vi_pci_modern_cfgread,
	.pe_cfgwrite = vi_pci_modern_cfgwrite,
	.pe_barwrite =	vi_pci_write,
	.pe_barread =	vi_pci_read,
#ifdef BHYVE_SNAPSHOT
	.pe_snapshot =	vi_pci_snapshot,
	.pe_pause =     vi_pci_pause,
	.pe_resume =    vi_pci_resume,
#endif
};
PCI_EMUL_SET(pci_de_vblk);
