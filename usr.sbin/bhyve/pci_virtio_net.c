/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2011 NetApp, Inc.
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
#include <sys/select.h>
#include <sys/uio.h>
#include <sys/ioctl.h>
#include <machine/vmm_snapshot.h>
#include <net/ethernet.h>
#include <net/if.h> /* IFNAMSIZ */

#include <err.h>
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
#include <pthread_np.h>

#include "bhyverun.h"
#include "config.h"
#include "config_schema.h"
#include "debug.h"
#include "pci_emul.h"
#include "mevent.h"
#include "virtio.h"
#include "net_utils.h"
#include "net_backends.h"
#include "iov.h"

#define VTNET_RINGSZ	1024

#define VTNET_MAXSEGS	256

#define VTNET_MAX_PKT_LEN	(65536 + 64)
#define VTNET_BATCH_DEFAULT	64
#define VTNET_BATCH_MAX		1024

#define VTNET_MIN_MTU	ETHERMIN
#define VTNET_MAX_MTU	65535

#define VTNET_S_HOSTCAPS      \
  ( VIRTIO_NET_F_MAC | VIRTIO_NET_F_STATUS | \
    VIRTIO_F_NOTIFY_ON_EMPTY | VIRTIO_RING_F_INDIRECT_DESC)

static const struct config_option vtnet_config_options[] = {
	{ "modern", CONFIG_OPTION_BOOL },
	{ "batch_size", CONFIG_OPTION_INTEGER },
};

static const struct config_option_set vtnet_config_option_set = {
	.prefix = "pci.B.S.F.",
	.options = vtnet_config_options,
	.count = nitems(vtnet_config_options),
};
CONFIG_OPTION_SET(vtnet_config_option_set);

/*
 * PCI config-space "registers"
 */
struct virtio_net_config {
	uint8_t  mac[6];
	uint16_t status;
	uint16_t max_virtqueue_pairs;
	uint16_t mtu;
} __packed;

/*
 * Queue definitions.
 */
#define VTNET_RXQ	0
#define VTNET_TXQ	1
#define VTNET_CTLQ	2	/* NB: not yet supported */

#define VTNET_MAXQ	3

/*
 * Debug printf
 */
static int pci_vtnet_debug;
#define DPRINTF(params) if (pci_vtnet_debug) PRINTLN params
#define WPRINTF(params) PRINTLN params

/*
 * Per-device softc
 */
struct pci_vtnet_softc {
	struct virtio_softc vsc_vs;
	struct vqueue_info vsc_queues[VTNET_MAXQ - 1];
	pthread_mutex_t vsc_mtx;

	net_backend_t	*vsc_be;
	uint64_t	backend_caps;
	unsigned int	batch_size;
	uint64_t	generation;	/* updated under both queue locks */

	bool    features_negotiated;	/* protected by rx_mtx */

	int		resetting;	/* protected by tx_mtx */

	uint64_t	vsc_features;	/* negotiated features */

	pthread_mutex_t	rx_mtx;
	int		rx_merge;	/* merged rx bufs in use */
	bool		rx_failed;
	bool		rx_waiting;	/* backend packet waiting for guest buffers */

	pthread_t 	tx_tid;
	pthread_mutex_t	tx_mtx;
	pthread_cond_t	tx_cond;
	int		tx_in_progress;
	bool		tx_started;
	bool		tx_failed;

	size_t		vhdrlen;
	size_t		be_vhdrlen;

	struct virtio_net_config vsc_config;
	struct virtio_consts vsc_consts;
};

static void pci_vtnet_reset(void *);
/* static void pci_vtnet_notify(void *, struct vqueue_info *); */
static int pci_vtnet_cfgread(void *, int, int, uint32_t *);
static int pci_vtnet_cfgwrite(void *, int, int, uint32_t);
static void pci_vtnet_neg_features(void *, uint64_t);
#ifdef BHYVE_SNAPSHOT
static void pci_vtnet_pause(void *);
static void pci_vtnet_resume(void *);
static int pci_vtnet_snapshot(void *, struct vm_snapshot_meta *);
#endif

static struct virtio_consts vtnet_vi_consts = {
	.vc_name =	"vtnet",
	.vc_nvq =	VTNET_MAXQ - 1,
	.vc_cfgsize =	sizeof(struct virtio_net_config),
	.vc_reset =	pci_vtnet_reset,
	.vc_cfgread =	pci_vtnet_cfgread,
	.vc_cfgwrite =	pci_vtnet_cfgwrite,
	.vc_apply_features = pci_vtnet_neg_features,
	.vc_hv_caps =	VTNET_S_HOSTCAPS,
#ifdef BHYVE_SNAPSHOT
	.vc_pause =	pci_vtnet_pause,
	.vc_resume =	pci_vtnet_resume,
	.vc_snapshot =	pci_vtnet_snapshot,
#endif
};

static void
pci_vtnet_reset(void *vsc)
{
	struct pci_vtnet_softc *sc = vsc;

	DPRINTF(("vtnet: device reset requested !"));

	/* Acquire the RX lock to block RX processing. */
	pthread_mutex_lock(&sc->rx_mtx);

	/*
	 * Make sure receive operation is disabled at least until we
	 * re-negotiate the features, since receive operation depends
	 * on the value of sc->rx_merge and the header length, which
	 * are both set in pci_vtnet_neg_features().
	 * Receive operation will be enabled again once the guest adds
	 * the first receive buffers and kicks us.
	 */
	if (sc->vsc_be != NULL)
		netbe_rx_disable(sc->vsc_be);

	/* Set sc->resetting and give a chance to the TX thread to stop. */
	pthread_mutex_lock(&sc->tx_mtx);
	sc->resetting = 1;
	while (sc->tx_in_progress)
		pthread_cond_wait(&sc->tx_cond, &sc->tx_mtx);
	sc->features_negotiated = false;

	/*
	 * Now reset rings, MSI-X vectors, and negotiated capabilities.
	 * Do that with the TX lock held, since we need to reset
	 * sc->resetting.
	 */
	vi_reset_dev(&sc->vsc_vs);
	sc->generation++;
	sc->rx_failed = false;
	sc->rx_waiting = false;
	sc->tx_failed = false;
	sc->tx_started = false;

	sc->resetting = 0;
	pthread_mutex_unlock(&sc->tx_mtx);
	pthread_mutex_unlock(&sc->rx_mtx);
}

static __inline struct iovec *
iov_trim_hdr(struct iovec *iov, int *iovcnt, unsigned int hlen)
{
	while (*iovcnt > 0 && hlen >= iov->iov_len) {
		hlen -= iov->iov_len;
		iov++;
		(*iovcnt)--;
	}
	if (*iovcnt == 0)
		return (NULL);
	iov->iov_base = (uint8_t *)iov->iov_base + hlen;
	iov->iov_len -= hlen;
	return (iov);
}

struct virtio_mrg_rxbuf_info {
	uint16_t idx;
	uint16_t pad;
	uint32_t len;
};

/* Process a bounded batch so other mevent users can make progress. */
static bool
pci_vtnet_rx(struct pci_vtnet_softc *sc)
{
	struct virtio_mrg_rxbuf_info info[VTNET_MAXSEGS];
	struct iovec iov[VTNET_MAXSEGS + 1];
	struct virtio_net_rxhdr hdr;
	struct vqueue_info *vq;
	struct iovec *riov;
	struct vi_req req;
	size_t capacity, length, nsend, unused;
	ssize_t plen, rlen;
	uint16_t buffers;
	uint32_t ulen, iolen;
	unsigned int batch;
	int prepend_hdr_len, n, niov, nchains, i;

	vq = &sc->vsc_queues[VTNET_RXQ];
	if (!sc->features_negotiated || sc->rx_failed || sc->vsc_be == NULL ||
	    !vq_ring_ready(vq))
		return (true);
	sc->rx_waiting = false;
	prepend_hdr_len = sc->vhdrlen - sc->be_vhdrlen;

	for (batch = 0; batch < sc->batch_size; batch++) {
		plen = netbe_peek_recvlen(sc->vsc_be);
		if (plen <= 0)
			break;
		if ((size_t)plen > VTNET_MAX_PKT_LEN + VNET_HDR_LEN ||
		    (size_t)plen < sc->be_vhdrlen + ETHER_HDR_LEN) {
			if (netbe_rx_discard(sc->vsc_be) <= 0)
				break;
			continue;
		}
		plen += prepend_hdr_len;

		capacity = 0;
		niov = nchains = 0;
		for (;;) {
			n = vq_getchain(vq, iov + niov, VTNET_MAXSEGS - niov,
			    &req);
			if (n == 0) {
				/* Recheck the ring after enabling notifications. */
				vq_kick_enable(vq);
				if (vq_has_descs(vq)) {
					vq_kick_disable(vq);
					continue;
				}
				vq_retchains(vq, nchains);
				vq_endchains(vq, 1);
				sc->rx_waiting = true;
				netbe_rx_disable(sc->vsc_be);
				return (true);
			}
			if (n < 0 || n > VTNET_MAXSEGS - niov ||
			    req.readable != 0 || req.writable != n)
				goto malformed;
			length = count_iov(iov + niov, n);
			if (length == 0 || length > UINT32_MAX)
				goto malformed;
			info[nchains].idx = req.idx;
			info[nchains].len = length;
			nchains++;
			niov += n;
			capacity += length;
			if (!sc->rx_merge || capacity >= (size_t)plen ||
			    niov == VTNET_MAXSEGS)
				break;
		}

		if (capacity < (size_t)plen) {
			/* A short receive buffer cannot be reused for this frame. */
			for (i = 0; i < nchains; i++)
				vq_relchain_prepare(vq, info[i].idx, 0);
			vq_relchain_publish(vq);
			if (netbe_rx_discard(sc->vsc_be) <= 0)
				break;
			continue;
		}

		buffers = htole16(nchains);
		riov = iov;
		if (prepend_hdr_len != 0) {
			/* Tap and slirp carry Ethernet frames without a virtio header. */
			memset(&hdr, 0, sizeof(hdr));
			hdr.vrh_bufs = buffers;
			buf_to_iov(&hdr, prepend_hdr_len, iov, niov);
			riov = iov_trim_hdr(iov, &niov, prepend_hdr_len);
			if (riov == NULL)
				goto malformed;
		}

		/* Do not pass oversized guest buffers to the network backend. */
		nsend = niov;
		split_iov(riov, &nsend, plen - prepend_hdr_len, &unused);
		rlen = netbe_recv(sc->vsc_be, riov, nsend);
		if (rlen != plen - prepend_hdr_len) {
			WPRINTF(("netbe_recv: expected %zd bytes, got %zd",
			    plen - prepend_hdr_len, rlen));
			vq_retchains(vq, nchains);
			break;
		}

		if (prepend_hdr_len == 0 && sc->vhdrlen == VNET_HDR_LEN) {
			niov = nsend;
			riov = iov_trim_hdr(iov, &niov,
			    offsetof(struct virtio_net_rxhdr, vrh_bufs));
			if (riov == NULL)
				goto malformed;
			buf_to_iov(&buffers, sizeof(buffers), riov, niov);
		}

		ulen = (uint32_t)plen;
		for (i = 0; i < nchains; i++) {
			iolen = MIN(ulen, info[i].len);
			vq_relchain_prepare(vq, info[i].idx, iolen);
			ulen -= iolen;
		}
		vq_relchain_publish(vq);
	}
	vq_endchains(vq, batch != 0 && !vq_has_descs(vq));
	return (true);

malformed:
	WPRINTF(("vtnet: malformed receive descriptor"));
	vq_endchains(vq, 0);
	return (false);
}

/* Report a queue fault after releasing its worker lock. */
static void
pci_vtnet_queue_fault(struct pci_vtnet_softc *sc, uint64_t generation)
{
	pthread_mutex_lock(&sc->vsc_mtx);
	if (sc->generation == generation && !sc->vsc_vs.vs_resetting)
		vi_needs_reset(&sc->vsc_vs);
	pthread_mutex_unlock(&sc->vsc_mtx);
}

static void
pci_vtnet_rx_callback(int fd __unused, enum ev_type type __unused, void *param)
{
	struct pci_vtnet_softc *sc = param;
	uint64_t generation;
	bool failed;

	pthread_mutex_lock(&sc->rx_mtx);
	generation = sc->generation;
	failed = !pci_vtnet_rx(sc);
	if (failed) {
		sc->rx_failed = true;
		netbe_rx_disable(sc->vsc_be);
	}
	pthread_mutex_unlock(&sc->rx_mtx);
	if (failed)
		pci_vtnet_queue_fault(sc, generation);
}

/* Called on RX kick. */
static void
pci_vtnet_ping_rxq(void *vsc, struct vqueue_info *vq)
{
	struct pci_vtnet_softc *sc = vsc;
	bool failed = false;

	pthread_mutex_lock(&sc->rx_mtx);
	if (sc->features_negotiated && !sc->rx_failed && sc->vsc_be != NULL) {
		vq_kick_disable(vq);
		netbe_rx_enable(sc->vsc_be);
		/*
		 * A tap packet may already be in the backend's bounce buffer,
		 * leaving its descriptor unreadable to the event loop.
		 */
		if (sc->rx_waiting && !pci_vtnet_rx(sc)) {
			sc->rx_failed = failed = true;
			netbe_rx_disable(sc->vsc_be);
		}
	}
	pthread_mutex_unlock(&sc->rx_mtx);
	if (failed)
		vi_needs_reset(&sc->vsc_vs);
}

/* TX virtqueue processing, called by the TX thread. */
static bool
pci_vtnet_proctx(struct pci_vtnet_softc *sc, struct vqueue_info *vq)
{
	struct iovec iov[VTNET_MAXSEGS];
	struct iovec *siov = iov;
	struct vi_req req;
	size_t length;
	int n;

	n = vq_getchain(vq, iov, VTNET_MAXSEGS, &req);
	if (n <= 0 || n > VTNET_MAXSEGS || req.readable != n || req.writable != 0)
		return (false);
	length = count_iov(iov, n);
	if (length < sc->vhdrlen + ETHER_HDR_LEN ||
	    length > VTNET_MAX_PKT_LEN + sc->vhdrlen) {
		vq_relchain(vq, req.idx, 0);
		return (true);
	}
	if (sc->be_vhdrlen == 0)
		siov = iov_trim_hdr(iov, &n, sc->vhdrlen);
	if (siov != NULL && sc->vsc_be != NULL)
		(void)netbe_send_deferred(sc->vsc_be, siov, n);

	/* TX chains contain no device-writable buffers. */
	vq_relchain(vq, req.idx, 0);
	return (true);
}

/* Called on TX kick. The worker owns the queue indexes. */
static void
pci_vtnet_ping_txq(void *vsc, struct vqueue_info *vq __unused)
{
	struct pci_vtnet_softc *sc = vsc;

	pthread_mutex_lock(&sc->tx_mtx);
	if (sc->features_negotiated && !sc->tx_failed) {
		sc->tx_started = true;
		pthread_cond_signal(&sc->tx_cond);
	}
	pthread_mutex_unlock(&sc->tx_mtx);
}

static void *
pci_vtnet_tx_thread(void *param)
{
	struct pci_vtnet_softc *sc = param;
	struct vqueue_info *vq = &sc->vsc_queues[VTNET_TXQ];
	uint64_t generation;
	unsigned int batch;
	bool failed;

	pthread_mutex_lock(&sc->tx_mtx);
	for (;;) {
		while (sc->resetting || !sc->tx_started || sc->tx_failed ||
		    !vq_has_descs(vq)) {
			if (!sc->resetting && sc->tx_started && !sc->tx_failed &&
			    vq_ring_ready(vq)) {
				vq_kick_enable(vq);
				if (vq_has_descs(vq))
					break;
			}
			pthread_cond_wait(&sc->tx_cond, &sc->tx_mtx);
		}
		vq_kick_disable(vq);
		sc->tx_in_progress = 1;
		generation = sc->generation;
		pthread_mutex_unlock(&sc->tx_mtx);

		failed = false;
		for (batch = 0; batch < sc->batch_size && vq_has_descs(vq); batch++) {
			if (!pci_vtnet_proctx(sc, vq)) {
				failed = true;
				break;
			}
		}
		/* Publish any deferred packets before sleeping or reporting a fault. */
		if (netbe_tx_flush(sc->vsc_be) < 0)
			failed = true;
		vq_endchains(vq, !failed && !vq_has_descs(vq));

		pthread_mutex_lock(&sc->tx_mtx);
		sc->tx_in_progress = 0;
		if (failed)
			sc->tx_failed = true;
		pthread_cond_broadcast(&sc->tx_cond);
		if (failed) {
			pthread_mutex_unlock(&sc->tx_mtx);
			pci_vtnet_queue_fault(sc, generation);
			pthread_mutex_lock(&sc->tx_mtx);
		}
	}
}

#ifdef notyet
static void
pci_vtnet_ping_ctlq(void *vsc, struct vqueue_info *vq)
{

	DPRINTF(("vtnet: control qnotify!"));
}
#endif

static int
pci_vtnet_init(struct pci_devinst *pi, nvlist_t *nvl)
{
	struct pci_vtnet_softc *sc;
	const char *value, *errstr;
	char tname[MAXCOMLEN + 1];
	unsigned long mtu = ETHERMTU;
	bool modern;
	int err;

	sc = calloc(1, sizeof(*sc));
	if (sc == NULL)
		return (ENOMEM);
	sc->vsc_consts = vtnet_vi_consts;
	modern = get_config_bool_node_default(nvl, "modern", false);
	if (modern) {
		sc->vsc_consts.vc_hv_caps &= ~VIRTIO_F_NOTIFY_ON_EMPTY;
		sc->vsc_consts.vc_hv_caps |= VIRTIO_F_VERSION_1 |
		    VIRTIO_RING_F_EVENT_IDX;
	}
	sc->batch_size = VTNET_BATCH_DEFAULT;
	value = get_config_value_node(nvl, "batch_size");
	if (value != NULL) {
		sc->batch_size = strtonum(value, 1, VTNET_BATCH_MAX, &errstr);
		if (errstr != NULL) {
			EPRINTLN("virtio-net: invalid batch size: %s", value);
			err = EINVAL;
			goto fail;
		}
	}
	sc->vsc_queues[VTNET_RXQ].vq_qsize = VTNET_RINGSZ;
	sc->vsc_queues[VTNET_RXQ].vq_notify = pci_vtnet_ping_rxq;
	sc->vsc_queues[VTNET_TXQ].vq_qsize = VTNET_RINGSZ;
	sc->vsc_queues[VTNET_TXQ].vq_notify = pci_vtnet_ping_txq;

	value = get_config_value_node(nvl, "mac");
	if (value != NULL) {
		err = net_parsemac(value, sc->vsc_config.mac);
		if (err != 0)
			goto fail;
	} else
		net_genmac(pi, sc->vsc_config.mac);

	value = get_config_value_node(nvl, "mtu");
	if (value != NULL) {
		err = net_parsemtu(value, &mtu);
		if (err != 0)
			goto fail;
		if (mtu < VTNET_MIN_MTU || mtu > VTNET_MAX_MTU) {
			err = errno = EINVAL;
			goto fail;
		}
		sc->vsc_consts.vc_hv_caps |= VIRTIO_NET_F_MTU;
	}
	sc->vsc_config.mtu = mtu;
	sc->vhdrlen = modern ? VNET_HDR_LEN : VNET_HDR_LEN - sizeof(uint16_t);

	err = pthread_mutex_init(&sc->vsc_mtx, NULL);
	if (err != 0)
		goto fail;
	err = pthread_mutex_init(&sc->rx_mtx, NULL);
	if (err != 0)
		goto fail_device_mutex;
	err = pthread_mutex_init(&sc->tx_mtx, NULL);
	if (err != 0)
		goto fail_rx_mutex;
	err = pthread_cond_init(&sc->tx_cond, NULL);
	if (err != 0)
		goto fail_tx_mutex;

	/* An interface with no backend represents a disconnected link. */
	if (get_config_value_node(nvl, "backend") != NULL) {
		err = netbe_init(&sc->vsc_be, nvl, pci_vtnet_rx_callback, sc);
		if (err != 0)
			goto fail_cond;
		sc->backend_caps = netbe_get_cap(sc->vsc_be);
		sc->be_vhdrlen = netbe_get_vnet_hdr_len(sc->vsc_be);
		sc->vsc_config.status = 1;
	}
	sc->vsc_consts.vc_hv_caps |= VIRTIO_NET_F_MRG_RXBUF | sc->backend_caps;
	sc->vsc_config.max_virtqueue_pairs = 1;

	pci_set_cfgdata16(pi, PCIR_DEVICE,
	    modern ? VIRTIO_DEV_NET_MODERN : VIRTIO_DEV_NET);
	pci_set_cfgdata16(pi, PCIR_VENDOR, VIRTIO_VENDOR);
	pci_set_cfgdata8(pi, PCIR_CLASS, PCIC_NETWORK);
	pci_set_cfgdata16(pi, PCIR_SUBDEV_0,
	    modern ? VIRTIO_DEV_NET_MODERN : VIRTIO_ID_NETWORK);
	pci_set_cfgdata16(pi, PCIR_SUBVEND_0, VIRTIO_VENDOR);
	if (modern)
		pci_set_cfgdata8(pi, PCIR_REVID, 1);

	vi_softc_linkup(&sc->vsc_vs, &sc->vsc_consts, sc, pi, sc->vsc_queues);
	sc->vsc_vs.vs_mtx = &sc->vsc_mtx;
	if (vi_intr_init(&sc->vsc_vs, 1, fbsdrun_virtio_msix()) != 0) {
		err = ENXIO;
		goto fail_linked;
	}
	if (modern) {
		if (vi_set_modern_bar(&sc->vsc_vs, 0) != 0) {
			err = ENXIO;
			goto fail_linked;
		}
	} else
		vi_set_io_bar(&sc->vsc_vs, 0);

	err = pthread_create(&sc->tx_tid, NULL, pci_vtnet_tx_thread, sc);
	if (err != 0)
		goto fail_linked;
	snprintf(tname, sizeof(tname), "vtnet-%d:%d tx", pi->pi_slot,
	    pi->pi_func);
	pthread_set_name_np(sc->tx_tid, tname);
	return (0);

fail_linked:
	netbe_cleanup(sc->vsc_be);
	pthread_mutex_destroy(&sc->vsc_vs.vs_isr_mtx);
	pi->pi_arg = NULL;
fail_cond:
	pthread_cond_destroy(&sc->tx_cond);
fail_tx_mutex:
	pthread_mutex_destroy(&sc->tx_mtx);
fail_rx_mutex:
	pthread_mutex_destroy(&sc->rx_mtx);
fail_device_mutex:
	pthread_mutex_destroy(&sc->vsc_mtx);
fail:
	free(sc);
	return (err);
}

static int
pci_vtnet_cfgwrite(void *vsc, int offset, int size, uint32_t value)
{
	struct pci_vtnet_softc *sc = vsc;
	void *ptr;

	if ((sc->vsc_consts.vc_hv_caps & VIRTIO_F_VERSION_1) == 0 &&
	    offset >= 0 && offset + size <= (int)sizeof(sc->vsc_config.mac)) {
		/*
		 * The driver is allowed to change the MAC address
		 */
		ptr = &sc->vsc_config.mac[offset];
		memcpy(ptr, &value, size);
	} else {
		/* silently ignore other writes */
		DPRINTF(("vtnet: write to readonly reg %d", offset));
	}

	return (0);
}

static int
pci_vtnet_cfgread(void *vsc, int offset, int size, uint32_t *retval)
{
	struct pci_vtnet_softc *sc = vsc;
	void *ptr;

	ptr = (uint8_t *)&sc->vsc_config + offset;
	memcpy(retval, ptr, size);
	return (0);
}

/* Both queue locks must be held and TX must be idle. */
static int
pci_vtnet_apply_features(struct pci_vtnet_softc *sc,
    uint64_t negotiated_features)
{
	uint64_t offloads;
	int error = 0;

	sc->rx_merge = (negotiated_features & VIRTIO_NET_F_MRG_RXBUF) != 0;
	if (sc->rx_merge || (negotiated_features & VIRTIO_F_VERSION_1) != 0)
		sc->vhdrlen = VNET_HDR_LEN;
	else
		sc->vhdrlen = VNET_HDR_LEN - sizeof(uint16_t);

	offloads = negotiated_features & sc->backend_caps;
	if (sc->vsc_be != NULL && (offloads != 0 || sc->be_vhdrlen != 0)) {
		error = netbe_set_cap(sc->vsc_be, offloads,
		    offloads != 0 ? sc->vhdrlen : 0);
		sc->be_vhdrlen = netbe_get_vnet_hdr_len(sc->vsc_be);
		if ((offloads != 0 && sc->be_vhdrlen != sc->vhdrlen) ||
		    (offloads == 0 && sc->be_vhdrlen != 0))
			error = EIO;
	}
	sc->vsc_features = negotiated_features;
	sc->features_negotiated = error == 0;
	if (error != 0) {
		sc->tx_started = false;
		netbe_rx_disable(sc->vsc_be);
	}
	return (error);
}

static void
pci_vtnet_neg_features(void *vsc, uint64_t negotiated_features)
{
	struct pci_vtnet_softc *sc = vsc;
	int error;

	/* Quiesce both queues before changing the backend header format. */
	pthread_mutex_lock(&sc->rx_mtx);
	pthread_mutex_lock(&sc->tx_mtx);
	sc->resetting = 1;
	while (sc->tx_in_progress)
		pthread_cond_wait(&sc->tx_cond, &sc->tx_mtx);
	error = pci_vtnet_apply_features(sc, negotiated_features);
	sc->resetting = 0;
	pthread_cond_broadcast(&sc->tx_cond);
	pthread_mutex_unlock(&sc->tx_mtx);
	pthread_mutex_unlock(&sc->rx_mtx);
	if (error != 0) {
		EPRINTLN("virtio-net: backend rejected negotiated features");
		vi_needs_reset(&sc->vsc_vs);
	}
}

#ifdef BHYVE_SNAPSHOT
static void
pci_vtnet_pause(void *vsc)
{
	struct pci_vtnet_softc *sc = vsc;

	DPRINTF(("vtnet: device pause requested !\n"));

	pthread_mutex_lock(&sc->vsc_mtx);
	/* Acquire the RX lock to block RX processing. */
	pthread_mutex_lock(&sc->rx_mtx);

	/* Wait for the transmit thread to finish its processing. */
	pthread_mutex_lock(&sc->tx_mtx);
	sc->resetting = 1;
	while (sc->tx_in_progress)
		pthread_cond_wait(&sc->tx_cond, &sc->tx_mtx);
}

static void
pci_vtnet_resume(void *vsc)
{
	struct pci_vtnet_softc *sc = vsc;

	DPRINTF(("vtnet: device resume requested !\n"));

	sc->resetting = 0;
	pthread_cond_broadcast(&sc->tx_cond);
	pthread_mutex_unlock(&sc->tx_mtx);
	/* The RX lock should have been acquired in vtnet_pause. */
	pthread_mutex_unlock(&sc->rx_mtx);
	pthread_mutex_unlock(&sc->vsc_mtx);
}

static int
pci_vtnet_snapshot(void *vsc, struct vm_snapshot_meta *meta)
{
	int ret;
	struct pci_vtnet_softc *sc = vsc;
	size_t be_vhdrlen;

	DPRINTF(("vtnet: device snapshot requested !\n"));

	/*
	 * Queues and consts should have been saved by the more generic
	 * vi_pci_snapshot function. We need to save only our features and
	 * config.
	 */

	SNAPSHOT_VAR_OR_LEAVE(sc->vsc_features, meta, ret, done);
	SNAPSHOT_VAR_OR_LEAVE(sc->features_negotiated, meta, ret, done);

	SNAPSHOT_VAR_OR_LEAVE(sc->vsc_config, meta, ret, done);
	SNAPSHOT_VAR_OR_LEAVE(sc->rx_merge, meta, ret, done);

	SNAPSHOT_VAR_OR_LEAVE(sc->vhdrlen, meta, ret, done);
	/* The restored backend may require a different header length. */
	be_vhdrlen = sc->be_vhdrlen;
	SNAPSHOT_VAR_OR_LEAVE(be_vhdrlen, meta, ret, done);

	if (meta->op == VM_SNAPSHOT_RESTORE && sc->features_negotiated) {
		ret = pci_vtnet_apply_features(sc, sc->vsc_features);
		if (ret != 0)
			goto done;
		sc->tx_started = vq_ring_ready(&sc->vsc_queues[VTNET_TXQ]);
		if (sc->vsc_be != NULL &&
		    vq_ring_ready(&sc->vsc_queues[VTNET_RXQ]))
			netbe_rx_enable(sc->vsc_be);
	}

done:
	return (ret);
}
#endif

static const struct pci_devemu pci_de_vnet = {
	.pe_emu = 	"virtio-net",
	.pe_init =	pci_vtnet_init,
	.pe_legacy_config = netbe_legacy_config,
	.pe_cfgread =	vi_pci_modern_cfgread,
	.pe_cfgwrite =	vi_pci_modern_cfgwrite,
	.pe_barwrite =	vi_pci_write,
	.pe_barread =	vi_pci_read,
#ifdef BHYVE_SNAPSHOT
	.pe_snapshot =	vi_pci_snapshot,
	.pe_pause =	vi_pci_pause,
	.pe_resume =	vi_pci_resume,
#endif
};
PCI_EMUL_SET(pci_de_vnet);
