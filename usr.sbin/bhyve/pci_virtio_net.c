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
#include <net/toeplitz.h>
#include <netinet/in.h>
#include <netinet/if_ether.h>

#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdatomic.h>
#include <string.h>
#include <strings.h>
#include <time.h>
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
#define VTNET_MAX_PAIRS		16
#define VTNET_FLOW_SLOTS		1024
#define VTNET_FLOW_PREFIX	256
#define VTNET_RSS_TABLE_SIZE	128
#define VTNET_RSS_KEY_SIZE	40
#define VTNET_RSS_IPV4		(1U << 0)
#define VTNET_RSS_TCPV4		(1U << 1)
#define VTNET_RSS_UDPV4		(1U << 2)
#define VTNET_RSS_IPV6		(1U << 3)
#define VTNET_RSS_TCPV6		(1U << 4)
#define VTNET_RSS_UDPV6		(1U << 5)
#define VTNET_RSS_TYPES		(VTNET_RSS_IPV4 | VTNET_RSS_TCPV4 | \
    VTNET_RSS_UDPV4 | VTNET_RSS_IPV6 | VTNET_RSS_TCPV6 | VTNET_RSS_UDPV6)
#define VTNET_MULTIQUEUE	(VIRTIO_NET_F_MQ | VIRTIO_NET_F_RSS)

#define VTNET_MIN_MTU	ETHERMIN
#define VTNET_MAX_MTU	65535

#define VTNET_S_HOSTCAPS      \
  ( VIRTIO_NET_F_MAC | VIRTIO_NET_F_STATUS | \
    VIRTIO_F_NOTIFY_ON_EMPTY | VIRTIO_RING_F_INDIRECT_DESC)

static const struct config_option vtnet_config_options[] = {
	{ "modern", CONFIG_OPTION_BOOL },
	{ "batch_size", CONFIG_OPTION_INTEGER },
	{ "adaptive_batch", CONFIG_OPTION_BOOL },
	{ "queues", CONFIG_OPTION_INTEGER },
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
	uint32_t speed;
	uint8_t duplex;
	uint8_t rss_max_key_size;
	uint16_t rss_max_indirection_table_length;
	uint32_t supported_hash_types;
} __packed;

struct vtnet_rss {
	uint32_t types;
	uint16_t entries;	/* zero selects automatic flow steering */
	uint16_t fallback;
	uint16_t table[VTNET_RSS_TABLE_SIZE];
	uint8_t key[VTNET_RSS_KEY_SIZE];
};

/*
 * Queue definitions.
 */
#define VTNET_RXQ	0
#define VTNET_TXQ	1

#define VTNET_MAXQ	(2 * VTNET_MAX_PAIRS + 1)

/*
 * Debug printf
 */
static int pci_vtnet_debug;
#define DPRINTF(params) if (pci_vtnet_debug) PRINTLN params
#define WPRINTF(params) PRINTLN params

struct pci_vtnet_softc;

struct vtnet_moderation {
	uint64_t last;
	unsigned int limit;
};

struct vtnet_pair {
	struct pci_vtnet_softc *sc;
	unsigned int index;
	pthread_mutex_t rx_mtx;
	pthread_t tx_tid;
	pthread_mutex_t tx_mtx;
	pthread_cond_t tx_cond;
	bool tx_in_progress, tx_started, tx_failed, stop;
	struct vtnet_moderation tx_batch;
};

struct vtnet_backend {
	struct pci_vtnet_softc *sc;
	net_backend_t *be;
	pthread_mutex_t tx_mtx;
	size_t vhdrlen;
	int waiting_pair;
	struct vtnet_moderation rx_batch;
};

struct pci_vtnet_softc {
	struct virtio_softc vsc_vs;
	struct vqueue_info vsc_queues[VTNET_MAXQ];
	pthread_mutex_t vsc_mtx;

	struct vtnet_pair pairs[VTNET_MAX_PAIRS];
	struct vtnet_backend backends[VTNET_MAX_PAIRS];
	unsigned int max_pairs, active_pairs, nbackends;
	unsigned int active_tx;
	struct vtnet_rss rss;
	_Atomic uint64_t flows[VTNET_FLOW_SLOTS];
	uint64_t	backend_caps;
	unsigned int	batch_size;
	bool		adaptive_batch;
	uint64_t	generation;	/* updated with every queue lock held */

	bool	features_negotiated;	/* protected by RX and TX locks */
#ifdef BHYVE_SNAPSHOT
	bool	announce_on_resume;	/* destination only, never serialized */
	bool	rx_held;	/* buffered frames need an explicit poll */
	size_t	saved_mac_offset;	/* relative to the PCI device record */
#endif

	bool	resetting;		/* protected by every TX lock */

	uint64_t	vsc_features;	/* negotiated features */

	/* Readers each own a backend. Writers drain every RX callback. */
	pthread_rwlock_t rx_lock;
	int		rx_merge;	/* merged rx bufs in use */
	bool		rx_failed;
	bool		rx_started;

	size_t		vhdrlen;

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
	.vc_nvq =	2,
	.vc_cfgsize =	offsetof(struct virtio_net_config, speed),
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

/* Called with the virtio device mutex held. Reserve all rings before changing
 * negotiated features, queue counts, or reset state. */
static void
pci_vtnet_quiesce(struct pci_vtnet_softc *sc)
{
	pthread_rwlock_wrlock(&sc->rx_lock);
	for (unsigned int i = 0; i < sc->max_pairs; i++)
		pthread_mutex_lock(&sc->pairs[i].tx_mtx);
	sc->resetting = true;
	for (unsigned int i = 0; i < sc->max_pairs; i++) {
		struct vtnet_pair *pair = &sc->pairs[i];

		while (pair->tx_in_progress)
			pthread_cond_wait(&pair->tx_cond, &pair->tx_mtx);
	}
}

static void
pci_vtnet_unquiesce(struct pci_vtnet_softc *sc)
{
	sc->resetting = false;
	for (unsigned int i = sc->max_pairs; i > 0; i--) {
		struct vtnet_pair *pair = &sc->pairs[i - 1];

		pthread_cond_broadcast(&pair->tx_cond);
		pthread_mutex_unlock(&pair->tx_mtx);
	}
	pthread_rwlock_unlock(&sc->rx_lock);
}

static void
pci_vtnet_clear_flows(struct pci_vtnet_softc *sc)
{
	for (unsigned int i = 0; i < VTNET_FLOW_SLOTS; i++)
		atomic_store_explicit(&sc->flows[i], 0, memory_order_relaxed);
}

static void
pci_vtnet_disable_rx(struct pci_vtnet_softc *sc)
{
	for (unsigned int i = 0; i < sc->nbackends; i++)
		netbe_rx_disable(sc->backends[i].be);
}

static void
pci_vtnet_reset(void *vsc)
{
	struct pci_vtnet_softc *sc = vsc;

	DPRINTF(("vtnet: device reset requested !"));
	pci_vtnet_quiesce(sc);
	pci_vtnet_disable_rx(sc);
	sc->features_negotiated = false;
	sc->vsc_features = 0;
	vi_reset_dev(&sc->vsc_vs);
	sc->generation++;
	sc->active_pairs = sc->active_tx = 1;
	memset(&sc->rss, 0, sizeof(sc->rss));
	sc->rx_failed = false;
	sc->rx_started = false;
	for (unsigned int i = 0; i < sc->nbackends; i++) {
		sc->backends[i].waiting_pair = -1;
		sc->backends[i].rx_batch = (struct vtnet_moderation){0};
	}
	for (unsigned int i = 0; i < sc->max_pairs; i++) {
		sc->pairs[i].tx_batch = (struct vtnet_moderation){0};
		sc->pairs[i].tx_failed = false;
		sc->pairs[i].tx_started = false;
	}
	pci_vtnet_clear_flows(sc);
	pci_vtnet_unquiesce(sc);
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

static uint64_t
vtnet_hash_bytes(uint64_t hash, const void *data, size_t len)
{
	const uint8_t *p = data;

	for (size_t i = 0; i < len; i++)
		hash = (hash ^ p[i]) * UINT64_C(1099511628211);
	return (hash);
}

/* A symmetric layer 3/4 flow key lets a TX queue teach the device where
 * to deliver that connection's replies. Fragmented packets use just the
 * address pair and protocol, so fragments cannot select different queues. */
static uint64_t
vtnet_flow_hash(const uint8_t *frame, size_t len)
{
	const uint8_t *src, *dst, *data, *ports = NULL;
	uint64_t hash = UINT64_C(14695981039346656037);
	size_t offset = ETHER_HDR_LEN, addrlen = ETHER_ADDR_LEN;
	uint16_t type;
	uint8_t proto = 0;
	bool fragmented = false;
	int order;

	if (len < ETHER_HDR_LEN)
		return (vtnet_hash_bytes(hash, frame, len));
	dst = frame;
	src = frame + ETHER_ADDR_LEN;
	type = be16dec(frame + 12);
	while ((type == 0x8100 || type == 0x88a8) && len - offset >= 4) {
		uint16_t vlan = be16dec(frame + offset) & 0x0fff;
		hash = vtnet_hash_bytes(hash, &vlan, sizeof(vlan));
		type = be16dec(frame + offset + 2);
		offset += 4;
	}
	hash = vtnet_hash_bytes(hash, &type, sizeof(type));
	data = frame + offset;
	len -= offset;
	if (type == ETHERTYPE_IP && len >= 20 && data[0] >> 4 == 4) {
		size_t hlen = (data[0] & 15) * 4;

		if (hlen < 20 || hlen > len)
			goto finish;
		src = data + 12;
		dst = data + 16;
		addrlen = 4;
		proto = data[9];
		fragmented = (be16dec(data + 6) & 0x3fff) != 0;
		data += hlen;
		len -= hlen;
	} else if (type == ETHERTYPE_IPV6 && len >= 40 && data[0] >> 4 == 6) {
		src = data + 8;
		dst = data + 24;
		addrlen = 16;
		proto = data[6];
		data += 40;
		len -= 40;
		/* Bounded by the captured prefix. Handle the extension headers
		 * whose lengths are encoded before the transport header. */
		while (proto == 0 || proto == 43 || proto == 60 || proto == 51 ||
		    proto == 44) {
			size_t hlen;

			if (len < 2)
				goto finish;
			if (proto == 44) {
				proto = data[0];
				fragmented = true;
				break;
			}
			hlen = proto == 51 ? ((size_t)data[1] + 2) * 4 :
			    ((size_t)data[1] + 1) * 8;
			if (hlen > len)
				goto finish;
			proto = data[0];
			data += hlen;
			len -= hlen;
		}
	}
	if (addrlen != ETHER_ADDR_LEN && !fragmented &&
	    (proto == IPPROTO_TCP || proto == IPPROTO_UDP) && len >= 4)
		ports = data;
finish:
	hash = vtnet_hash_bytes(hash, &proto, sizeof(proto));
	order = memcmp(src, dst, addrlen);
	if (order == 0 && ports != NULL)
		order = memcmp(ports, ports + 2, 2);
	hash = vtnet_hash_bytes(hash, order > 0 ? dst : src, addrlen);
	hash = vtnet_hash_bytes(hash, order > 0 ? src : dst, addrlen);
	if (ports != NULL) {
		hash = vtnet_hash_bytes(hash, ports + (order > 0 ? 2 : 0), 2);
		hash = vtnet_hash_bytes(hash, ports + (order > 0 ? 0 : 2), 2);
	}
	return (hash);
}

/* VirtIO RSS uses the original network byte order and directional tuples.
 * Only advertise IPv6 hash types without extension headers. */
static unsigned int
vtnet_rss_queue(const struct vtnet_rss *rss, const uint8_t *frame, size_t len)
{
	uint8_t tuple[36], protocol;
	uint32_t ip, tcp, udp, hash;
	size_t offset = ETHER_HDR_LEN, size, hlen;
	const uint8_t *data;
	uint16_t type;

	if (len < offset)
		return (rss->fallback);
	type = be16dec(frame + 12);
	while ((type == ETHERTYPE_VLAN || type == 0x88a8) && len - offset >= 4) {
		type = be16dec(frame + offset + 2);
		offset += 4;
	}
	data = frame + offset;
	len -= offset;
	if (type == ETHERTYPE_IP && len >= 20 && data[0] >> 4 == 4) {
		hlen = (data[0] & 15) * 4;
		len = MIN(len, be16dec(data + 2));
		if (hlen < 20 || hlen > len)
			return (rss->fallback);
		protocol = (be16dec(data + 6) & 0x3fff) == 0 ? data[9] : 0;
		size = 8;
		memcpy(tuple, data + 12, size);
		ip = VTNET_RSS_IPV4;
		tcp = VTNET_RSS_TCPV4;
		udp = VTNET_RSS_UDPV4;
	} else if (type == ETHERTYPE_IPV6 && len >= 40 && data[0] >> 4 == 6) {
		hlen = 40;
		len = MIN(len, hlen + be16dec(data + 4));
		protocol = data[6];
		switch (protocol) {
		case IPPROTO_HOPOPTS:
		case IPPROTO_ROUTING:
		case IPPROTO_FRAGMENT:
		case IPPROTO_AH:
		case IPPROTO_ESP:
		case IPPROTO_DSTOPTS:
			return (rss->fallback);
		}
		size = 32;
		memcpy(tuple, data + 8, size);
		ip = VTNET_RSS_IPV6;
		tcp = VTNET_RSS_TCPV6;
		udp = VTNET_RSS_UDPV6;
	} else
		return (rss->fallback);

	if ((protocol == IPPROTO_TCP && len - hlen >= 20 && (rss->types & tcp)) ||
	    (protocol == IPPROTO_UDP && len - hlen >= 8 && (rss->types & udp))) {
		memcpy(tuple + size, data + hlen, 4);
		size += 4;
	} else if ((rss->types & ip) == 0)
		return (rss->fallback);
	hash = toeplitz_hash(sizeof(rss->key), rss->key, size, tuple);
	return (rss->table[hash & (rss->entries - 1)]);
}

static void
vtnet_learn_flow(struct pci_vtnet_softc *sc, unsigned int pair,
    const struct iovec *iov, int n)
{
	uint8_t prefix[VTNET_FLOW_PREFIX];
	size_t skip = sc->vhdrlen, copied = 0;
	uint64_t hash;

	for (int i = 0; i < n && copied < sizeof(prefix); i++) {
		size_t count, offset = MIN(skip, iov[i].iov_len);

		skip -= offset;
		count = MIN(sizeof(prefix) - copied, iov[i].iov_len - offset);
		memcpy(prefix + copied, (uint8_t *)iov[i].iov_base + offset, count);
		copied += count;
	}
	hash = vtnet_flow_hash(prefix, copied);
	atomic_store_explicit(&sc->flows[hash % VTNET_FLOW_SLOTS],
	    (hash & ~UINT64_C(31)) | (pair + 1), memory_order_relaxed);
}

static unsigned int
vtnet_flow_queue(struct pci_vtnet_softc *sc, struct vtnet_backend *backend)
{
	uint8_t prefix[VTNET_FLOW_PREFIX + VNET_HDR_LEN];
	uint64_t hash, learned;
	unsigned int pair;
	ssize_t len;

	if (sc->active_pairs == 1)
		return (0);
	len = netbe_peek_prefix(backend->be, prefix, sizeof(prefix));
	if (len < 0 || (size_t)len <= backend->vhdrlen)
		return (sc->rss.fallback);
	if (sc->rss.entries != 0)
		return (vtnet_rss_queue(&sc->rss, prefix + backend->vhdrlen,
		    len - backend->vhdrlen));
	hash = vtnet_flow_hash(prefix + backend->vhdrlen,
	    len - backend->vhdrlen);
	learned = atomic_load_explicit(&sc->flows[hash % VTNET_FLOW_SLOTS],
	    memory_order_relaxed);
	pair = learned & 31;
	if ((learned & ~UINT64_C(31)) == (hash & ~UINT64_C(31)) &&
	    pair > 0 && pair <= sc->active_pairs)
		return (pair - 1);
	return (hash % sc->active_pairs);
}

struct virtio_mrg_rxbuf_info {
	uint16_t idx;
	uint16_t pad;
	uint32_t len;
};

/*
 * Publish the first packet after a quiet interval immediately.  Increase
 * the notification budget only for consecutive full batches.  Never
 * wait for another packet or change the guest's event index policy.
 */
static unsigned int
vtnet_batch_limit(struct vtnet_moderation *state, uint64_t now,
    unsigned int maximum)
{
	if (state->limit == 0 || now - state->last >= 1000000)
		state->limit = 1;
	state->last = now;
	return (MIN(state->limit, maximum));
}

static unsigned int
vtnet_batch_start(struct pci_vtnet_softc *sc, struct vtnet_moderation *state)
{
	struct timespec ts;

	if (!sc->adaptive_batch || clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		return (sc->batch_size);
	return (vtnet_batch_limit(state, ts.tv_sec * 1000000000ULL +
	    ts.tv_nsec, sc->batch_size));
}

static void
vtnet_batch_finish(struct vtnet_moderation *state, unsigned int count,
    unsigned int limit, unsigned int maximum)
{
	state->limit = count == limit ? MIN(2 * limit, maximum) :
	    MAX(1U, limit / 2);
}

/* Publish at most one notification per touched queue in each batch. */
static void
pci_vtnet_rx_complete(struct pci_vtnet_softc *sc, uint32_t touched)
{
	for (unsigned int i = 0; i < sc->active_pairs; i++) {
		struct vqueue_info *vq = &sc->vsc_queues[2 * i];

		if ((touched & (1U << i)) == 0)
			continue;
		if (sc->nbackends > 1)
			pthread_mutex_lock(&sc->pairs[i].rx_mtx);
		if (vq_ring_ready(vq))
			vq_endchains(vq, !vq_has_descs(vq));
		if (sc->nbackends > 1)
			pthread_mutex_unlock(&sc->pairs[i].rx_mtx);
	}
}

static bool
pci_vtnet_rx(struct vtnet_backend *backend)
{
	struct pci_vtnet_softc *sc = backend->sc;
	struct virtio_mrg_rxbuf_info info[VTNET_MAXSEGS];
	struct iovec iov[VTNET_MAXSEGS + 1];
	struct virtio_net_rxhdr hdr;
	struct vqueue_info *vq;
	pthread_mutex_t *locked = NULL;
	struct iovec *riov;
	struct vi_req req;
	size_t capacity, length, nsend, unused;
	ssize_t plen, rlen;
	uint16_t buffers;
	uint32_t ulen, iolen, touched = 0;
	unsigned int batch, pair, limit;
	int prepend_hdr_len, n, niov, nchains, i;
	bool valid = true;

	if (!sc->features_negotiated || sc->rx_failed || backend->be == NULL)
		return (true);
	backend->waiting_pair = -1;
	prepend_hdr_len = sc->vhdrlen - backend->vhdrlen;

	limit = vtnet_batch_start(sc, &backend->rx_batch);
#ifdef BHYVE_SNAPSHOT
	/* A full ring may defer the batch until the next guest RX kick. */
	if (sc->rx_held)
		limit = MAX(limit, NETBE_TAP_FRAMES);
#endif
	for (batch = 0; batch < limit; batch++) {
		plen = netbe_peek_recvlen(backend->be);
		if (plen <= 0)
			break;
		if ((size_t)plen > VTNET_MAX_PKT_LEN + VNET_HDR_LEN ||
		    (size_t)plen < backend->vhdrlen + ETHER_HDR_LEN) {
			if (netbe_rx_discard(backend->be) <= 0)
				break;
			continue;
		}
		plen += prepend_hdr_len;
		pair = vtnet_flow_queue(sc, backend);
		/*
		 * RSS can send two physical rings to the same guest queue,
		 * even when the counts match. Keep a lock across adjacent
		 * packets for one destination but never hold two at once.
		 * Single-backend devices have just one receive callback.
		 */
		if (sc->nbackends > 1 && locked != &sc->pairs[pair].rx_mtx) {
			if (locked != NULL)
				pthread_mutex_unlock(locked);
			locked = &sc->pairs[pair].rx_mtx;
			pthread_mutex_lock(locked);
		}
		vq = &sc->vsc_queues[2 * pair];
		if (!vq_ring_ready(vq)) {
			backend->waiting_pair = pair;
			netbe_rx_disable(backend->be);
			break;
		}
		touched |= 1U << pair;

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
				backend->waiting_pair = pair;
				netbe_rx_disable(backend->be);
				goto done;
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
			if (netbe_rx_discard(backend->be) <= 0)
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
		rlen = netbe_recv(backend->be, riov, nsend);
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
	goto done;
malformed:
	WPRINTF(("vtnet: malformed receive descriptor"));
	valid = false;
done:
	if (locked != NULL)
		pthread_mutex_unlock(locked);
	pci_vtnet_rx_complete(sc, touched);
#ifdef BHYVE_SNAPSHOT
	if (sc->rx_held && backend->waiting_pair < 0)
		sc->rx_held = false;
#endif
	if (sc->adaptive_batch)
		vtnet_batch_finish(&backend->rx_batch, batch, limit, sc->batch_size);
	return (valid);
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
	struct vtnet_backend *backend = param;
	struct pci_vtnet_softc *sc = backend->sc;
	uint64_t generation;
	bool failed;

	pthread_rwlock_rdlock(&sc->rx_lock);
	generation = sc->generation;
	/* Ignore a stale event after a reset or a ring going to sleep. */
	failed = sc->rx_started && backend->waiting_pair < 0 &&
	    !pci_vtnet_rx(backend);
	pthread_rwlock_unlock(&sc->rx_lock);
	if (!failed)
		return;

	pthread_rwlock_wrlock(&sc->rx_lock);
	if (generation == sc->generation && !sc->rx_failed) {
		sc->rx_failed = true;
		pci_vtnet_disable_rx(sc);
	}
	pthread_rwlock_unlock(&sc->rx_lock);
	pci_vtnet_queue_fault(sc, generation);
}

static void pci_vtnet_ping_ctlq(void *, struct vqueue_info *);

/* Called on RX kick. */
static void
pci_vtnet_ping_rxq(void *vsc, struct vqueue_info *vq)
{
	struct pci_vtnet_softc *sc = vsc;
	bool failed = false;

	/* A driver negotiating CTRL_VQ without multiqueue uses queue 2. */
	if (vq->vq_num == 2 && sc->max_pairs > 1 &&
	    (sc->vsc_features & VTNET_MULTIQUEUE) == 0) {
		pci_vtnet_ping_ctlq(vsc, vq);
		return;
	}
	pthread_rwlock_wrlock(&sc->rx_lock);
	if (sc->features_negotiated && !sc->rx_failed &&
	    vq->vq_num / 2 < sc->active_pairs) {
		vq_kick_disable(vq);
		sc->rx_started = true;
		for (unsigned int i = 0; i < sc->nbackends; i++) {
			struct vtnet_backend *backend = &sc->backends[i];

			if (backend->waiting_pair >= 0 &&
			    backend->waiting_pair != vq->vq_num / 2)
				continue;
			netbe_rx_enable(backend->be);
			/* A buffered TAP frame may not signal the fd again. */
			if (backend->waiting_pair >= 0 && !pci_vtnet_rx(backend)) {
				sc->rx_failed = failed = true;
				pci_vtnet_disable_rx(sc);
				break;
			}
		}
	}
	pthread_rwlock_unlock(&sc->rx_lock);
	if (failed)
		vi_needs_reset(&sc->vsc_vs);
}

/* TX virtqueue processing, called by the TX thread. */
static bool
pci_vtnet_proctx(struct vtnet_pair *pair, struct vtnet_backend *backend,
    struct vqueue_info *vq)
{
	struct pci_vtnet_softc *sc = pair->sc;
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
	if (sc->active_pairs > 1 && sc->rss.entries == 0)
		vtnet_learn_flow(sc, pair->index, iov, n);
	if (backend == NULL || backend->vhdrlen == 0)
		siov = iov_trim_hdr(iov, &n, sc->vhdrlen);
	if (siov != NULL && backend != NULL)
		(void)netbe_send_deferred(backend->be, siov, n);

	/* TX chains contain no device-writable buffers. */
	vq_relchain(vq, req.idx, 0);
	return (true);
}

/* Called on TX kick. The worker owns the queue indexes. */
static void
pci_vtnet_ping_txq(void *vsc, struct vqueue_info *vq)
{
	struct pci_vtnet_softc *sc = vsc;
	struct vtnet_pair *pair = &sc->pairs[vq->vq_num / 2];

	pthread_mutex_lock(&pair->tx_mtx);
	if (sc->features_negotiated && pair->index < sc->active_tx &&
	    !pair->tx_failed) {
		pair->tx_started = true;
		pthread_cond_signal(&pair->tx_cond);
	}
	pthread_mutex_unlock(&pair->tx_mtx);
}

static void *
pci_vtnet_tx_thread(void *param)
{
	struct vtnet_pair *pair = param;
	struct pci_vtnet_softc *sc = pair->sc;
	struct vqueue_info *vq = &sc->vsc_queues[2 * pair->index + 1];
	struct vtnet_backend *backend = sc->nbackends != 0 ?
	    &sc->backends[pair->index % sc->nbackends] : NULL;
	uint64_t generation;
	unsigned int batch, limit;
	bool failed;

	pthread_mutex_lock(&pair->tx_mtx);
	for (;;) {
		while (!pair->stop && (sc->resetting || !pair->tx_started ||
		    pair->tx_failed || pair->index >= sc->active_tx ||
		    !vq_has_descs(vq))) {
			if (!sc->resetting && pair->tx_started && !pair->tx_failed &&
			    pair->index < sc->active_tx &&
			    vq_ring_ready(vq)) {
				vq_kick_enable(vq);
				if (vq_has_descs(vq))
					break;
			}
			pthread_cond_wait(&pair->tx_cond, &pair->tx_mtx);
		}
		if (pair->stop)
			break;
		vq_kick_disable(vq);
		pair->tx_in_progress = true;
		generation = sc->generation;
		pthread_mutex_unlock(&pair->tx_mtx);

		/* A single TAP/slirp descriptor can serve several guest queues.
		 * Preserve its batch semantics. Separate netmap rings need no
		 * shared TX lock with another queue pair. */
		if (backend != NULL)
			pthread_mutex_lock(&backend->tx_mtx);
		failed = false;
		limit = vtnet_batch_start(sc, &pair->tx_batch);
		for (batch = 0; batch < limit && vq_has_descs(vq); batch++) {
			if (!pci_vtnet_proctx(pair, backend, vq)) {
				failed = true;
				break;
			}
		}
		/* Publish any deferred packets before sleeping or reporting a fault. */
		if (backend != NULL && netbe_tx_flush(backend->be) < 0)
			failed = true;
		if (backend != NULL)
			pthread_mutex_unlock(&backend->tx_mtx);
		vq_endchains(vq, !failed && !vq_has_descs(vq));
		if (sc->adaptive_batch)
			vtnet_batch_finish(&pair->tx_batch, batch, limit, sc->batch_size);

		pthread_mutex_lock(&pair->tx_mtx);
		pair->tx_in_progress = false;
		if (failed)
			pair->tx_failed = true;
		pthread_cond_broadcast(&pair->tx_cond);
		if (failed) {
			pthread_mutex_unlock(&pair->tx_mtx);
			pci_vtnet_queue_fault(sc, generation);
			pthread_mutex_lock(&pair->tx_mtx);
		}
	}
	pthread_mutex_unlock(&pair->tx_mtx);
	return (NULL);
}

static bool
vtnet_rss_valid(const struct vtnet_rss *rss, unsigned int nrx)
{
	if (rss->entries > VTNET_RSS_TABLE_SIZE || !powerof2(rss->entries) ||
	    (rss->types & ~VTNET_RSS_TYPES) != 0 || rss->fallback >= nrx)
		return (false);
	for (unsigned int i = 0; i < rss->entries; i++)
		if (rss->table[i] >= nrx)
			return (false);
	return (true);
}

static bool
pci_vtnet_set_pairs(struct pci_vtnet_softc *sc, unsigned int nrx,
    unsigned int ntx, const struct vtnet_rss *rss)
{
	bool failed, valid = true;

	if (nrx == 0 || nrx > sc->max_pairs || ntx == 0 || ntx > sc->max_pairs)
		return (false);
	pci_vtnet_quiesce(sc);
	for (unsigned int i = 0; i < nrx; i++)
		if (!vq_ring_ready(&sc->vsc_queues[2 * i]))
			valid = false;
	for (unsigned int i = 0; i < ntx; i++)
		if (!vq_ring_ready(&sc->vsc_queues[2 * i + 1]))
			valid = false;
	if (valid) {
		sc->active_pairs = nrx;
		sc->active_tx = ntx;
		sc->rss = *rss;
		pci_vtnet_clear_flows(sc);
		for (unsigned int i = ntx; i < sc->max_pairs; i++)
			sc->pairs[i].tx_started = false;
		for (unsigned int i = 0; i < sc->nbackends; i++) {
			struct vtnet_backend *backend = &sc->backends[i];
			bool waiting = backend->waiting_pair >= 0;

			backend->waiting_pair = -1;
			if (!sc->rx_started || sc->rx_failed)
				continue;
			netbe_rx_enable(backend->be);
			if (waiting && !pci_vtnet_rx(backend)) {
				sc->rx_failed = true;
				pci_vtnet_disable_rx(sc);
				valid = false;
				break;
			}
		}
	}
	failed = sc->rx_failed;
	pci_vtnet_unquiesce(sc);
	if (failed)
		vi_needs_reset(&sc->vsc_vs);
	return (valid);
}

/* Decode the complete control message before modifying live queue state. */
static bool
pci_vtnet_mq_command(struct pci_vtnet_softc *sc, const uint8_t *cmd, size_t len)
{
	struct vtnet_rss rss = {0};
	unsigned int nrx, ntx, keylen;
	size_t trailer;

	if (len < 4 || cmd[0] != VTNET_CTRL_MQ)
		return (false);
	if (cmd[1] == VTNET_CTRL_VQ_PAIRS_SET && len == 4 &&
	    (sc->vsc_features & VIRTIO_NET_F_MQ) != 0) {
		nrx = le16dec(cmd + 2);
		return (pci_vtnet_set_pairs(sc, nrx, nrx, &rss));
	}
	if (cmd[1] != VTNET_CTRL_RSS_CONFIG || len < 15 ||
	    (sc->vsc_features & VIRTIO_NET_F_RSS) == 0)
		return (false);

	rss.types = le32dec(cmd + 2);
	rss.entries = le16dec(cmd + 6) + 1;
	rss.fallback = le16dec(cmd + 8);
	trailer = 10 + rss.entries * 2;
	if (rss.entries == 0 || rss.entries > VTNET_RSS_TABLE_SIZE ||
	    trailer + 3 > len)
		return (false);
	ntx = le16dec(cmd + trailer);
	keylen = cmd[trailer + 2];
	/* Linux also sends the final alignment byte of its 16-bit struct. */
	if (keylen > sizeof(rss.key) || (len != trailer + 3 + keylen &&
	    len != roundup2(trailer + 3 + keylen, 2)))
		return (false);
	memcpy(rss.key, cmd + trailer + 3, keylen);
	nrx = rss.fallback + 1;
	for (unsigned int i = 0; i < rss.entries; i++) {
		rss.table[i] = le16dec(cmd + 10 + 2 * i);
		nrx = MAX(nrx, (unsigned int)rss.table[i] + 1);
	}
	if (!vtnet_rss_valid(&rss, sc->max_pairs))
		return (false);
	return (pci_vtnet_set_pairs(sc, nrx, ntx, &rss));
}

static void
pci_vtnet_ping_ctlq(void *vsc, struct vqueue_info *vq)
{
	struct pci_vtnet_softc *sc = vsc;
	struct iovec iov[VTNET_MAXSEGS];
	struct vi_req req;
	uint8_t command[14 + 2 * VTNET_RSS_TABLE_SIZE + VTNET_RSS_KEY_SIZE];
	uint8_t ack;
	size_t copied, count;
	int n;

	if ((sc->vsc_features & VIRTIO_NET_F_CTRL_VQ) == 0 ||
	    ((sc->vsc_features & VTNET_MULTIQUEUE) == 0 && vq->vq_num != 2))
		return;
	for (;;) {
		vq_kick_disable(vq);
		if (!vq_has_descs(vq)) {
			vq_kick_enable(vq);
			if (!vq_has_descs(vq))
				break;
			continue;
		}
		n = vq_getchain(vq, iov, nitems(iov), &req);
		if (n <= 0 || n > (int)nitems(iov) || req.writable == 0 ||
		    count_iov(iov + req.readable, req.writable) < 1) {
			vi_needs_reset(&sc->vsc_vs);
			break;
		}
		ack = VTNET_CTRL_ERR;
		if (count_iov(iov, req.readable) <= sizeof(command)) {
			copied = 0;
			for (int i = 0; i < req.readable; i++) {
				count = iov[i].iov_len;
				memcpy(command + copied, iov[i].iov_base, count);
				copied += count;
			}
			if (pci_vtnet_mq_command(sc, command, copied))
				ack = VTNET_CTRL_OK;
		}
		buf_to_iov(&ack, sizeof(ack), iov + req.readable, req.writable);
		vq_relchain(vq, req.idx, sizeof(ack));
	}
	vq_endchains(vq, !vq_has_descs(vq));
}

static int
pci_vtnet_init(struct pci_devinst *pi, nvlist_t *nvl)
{
	struct pci_vtnet_softc *sc;
	const char *value, *errstr;
	char tname[MAXCOMLEN + 1];
	unsigned long mtu = ETHERMTU;
	unsigned int pairs_initialized = 0, threads = 0, backend_count;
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
	sc->adaptive_batch = get_config_bool_node_default(nvl, "adaptive_batch",
	    false);
	value = get_config_value_node(nvl, "batch_size");
	if (value != NULL) {
		sc->batch_size = strtonum(value, 1, VTNET_BATCH_MAX, &errstr);
		if (errstr != NULL) {
			EPRINTLN("virtio-net: invalid batch size: %s", value);
			err = EINVAL;
			goto fail;
		}
	}
	sc->max_pairs = sc->active_pairs = sc->active_tx = 1;
	value = get_config_value_node(nvl, "queues");
	if (value != NULL) {
		sc->max_pairs = strtonum(value, 1, VTNET_MAX_PAIRS, &errstr);
		if (errstr != NULL || (sc->max_pairs > 1 && !modern)) {
			EPRINTLN("virtio-net: queues must be 1..%d, with modern=true for multiqueue",
			    VTNET_MAX_PAIRS);
			err = EINVAL;
			goto fail;
		}
	}
	sc->vsc_consts.vc_nvq = sc->max_pairs * 2;
	for (unsigned int i = 0; i < sc->max_pairs; i++) {
		sc->vsc_queues[2 * i].vq_qsize = VTNET_RINGSZ;
		sc->vsc_queues[2 * i].vq_notify = pci_vtnet_ping_rxq;
		sc->vsc_queues[2 * i + 1].vq_qsize = VTNET_RINGSZ;
		sc->vsc_queues[2 * i + 1].vq_notify = pci_vtnet_ping_txq;
	}
	if (sc->max_pairs > 1) {
		unsigned int ctlq = sc->vsc_consts.vc_nvq++;

		sc->vsc_queues[ctlq].vq_qsize = 64;
		sc->vsc_queues[ctlq].vq_notify = pci_vtnet_ping_ctlq;
		sc->vsc_consts.vc_hv_caps |= VTNET_MULTIQUEUE | VIRTIO_NET_F_CTRL_VQ;
		sc->vsc_consts.vc_cfgsize = sizeof(sc->vsc_config);
		sc->vsc_config.rss_max_key_size = VTNET_RSS_KEY_SIZE;
		sc->vsc_config.rss_max_indirection_table_length =
		    htole16(VTNET_RSS_TABLE_SIZE);
		sc->vsc_config.supported_hash_types = htole32(VTNET_RSS_TYPES);
	}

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
	err = pthread_rwlock_init(&sc->rx_lock, NULL);
	if (err != 0)
		goto fail_device_mutex;
	for (unsigned int i = 0; i < sc->max_pairs; i++) {
		struct vtnet_pair *pair = &sc->pairs[i];

		pair->sc = sc;
		pair->index = i;
		err = pthread_mutex_init(&pair->tx_mtx, NULL);
		if (err != 0)
			goto fail_pairs;
		err = pthread_cond_init(&pair->tx_cond, NULL);
		if (err != 0) {
			pthread_mutex_destroy(&pair->tx_mtx);
			goto fail_pairs;
		}
		err = pthread_mutex_init(&pair->rx_mtx, NULL);
		if (err != 0) {
			pthread_cond_destroy(&pair->tx_cond);
			pthread_mutex_destroy(&pair->tx_mtx);
			goto fail_pairs;
		}
		pairs_initialized++;
	}
	pci_vtnet_clear_flows(sc);

	/* An interface with no backend represents a disconnected link. */
	if (get_config_value_node(nvl, "backend") != NULL) {
		backend_count = netbe_multiqueue(nvl) ? sc->max_pairs : 1;
		for (unsigned int i = 0; i < backend_count; i++) {
			struct vtnet_backend *backend = &sc->backends[i];

			backend->sc = sc;
			backend->waiting_pair = -1;
			err = pthread_mutex_init(&backend->tx_mtx, NULL);
			if (err != 0)
				goto fail_backends;
			err = netbe_init_queue(&backend->be, nvl,
			    pci_vtnet_rx_callback, backend, i, backend_count);
			if (err != 0) {
				pthread_mutex_destroy(&backend->tx_mtx);
				goto fail_backends;
			}
			sc->nbackends++;
			if (i == 0)
				sc->backend_caps = netbe_get_cap(backend->be);
			else
				sc->backend_caps &= netbe_get_cap(backend->be);
			backend->vhdrlen = netbe_get_vnet_hdr_len(backend->be);
		}
		sc->vsc_config.status = 1;
	}
	sc->vsc_consts.vc_hv_caps |= VIRTIO_NET_F_MRG_RXBUF | sc->backend_caps;
	sc->vsc_config.max_virtqueue_pairs = htole16(sc->max_pairs);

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

	for (unsigned int i = 0; i < sc->max_pairs; i++) {
		struct vtnet_pair *pair = &sc->pairs[i];

		err = pthread_create(&pair->tx_tid, NULL, pci_vtnet_tx_thread, pair);
		if (err != 0)
			goto fail_linked;
		threads++;
		snprintf(tname, sizeof(tname), "vtnet-%d:%d-%u tx", pi->pi_slot,
		    pi->pi_func, i);
		pthread_set_name_np(pair->tx_tid, tname);
	}
	return (0);

fail_linked:
	for (unsigned int i = 0; i < threads; i++) {
		struct vtnet_pair *pair = &sc->pairs[i];

		pthread_mutex_lock(&pair->tx_mtx);
		pair->stop = true;
		pthread_cond_signal(&pair->tx_cond);
		pthread_mutex_unlock(&pair->tx_mtx);
		pthread_join(pair->tx_tid, NULL);
	}
	pthread_mutex_destroy(&sc->vsc_vs.vs_isr_mtx);
	pi->pi_arg = NULL;
fail_backends:
	for (unsigned int i = sc->nbackends; i > 0; i--) {
		netbe_cleanup(sc->backends[i - 1].be);
		pthread_mutex_destroy(&sc->backends[i - 1].tx_mtx);
	}
fail_pairs:
	for (unsigned int i = 0; i < pairs_initialized; i++) {
		pthread_mutex_destroy(&sc->pairs[i].rx_mtx);
		pthread_cond_destroy(&sc->pairs[i].tx_cond);
		pthread_mutex_destroy(&sc->pairs[i].tx_mtx);
	}
	pthread_rwlock_destroy(&sc->rx_lock);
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

/* All queue locks must be held and TX must be idle. */
static int
pci_vtnet_apply_features(struct pci_vtnet_softc *sc,
    uint64_t negotiated_features)
{
	uint64_t offloads;
	int error = 0;

	if ((negotiated_features & VTNET_MULTIQUEUE) != 0 &&
	    (negotiated_features & VIRTIO_NET_F_CTRL_VQ) == 0)
		error = EINVAL;
	sc->rx_merge = (negotiated_features & VIRTIO_NET_F_MRG_RXBUF) != 0;
	if (sc->rx_merge || (negotiated_features & VIRTIO_F_VERSION_1) != 0)
		sc->vhdrlen = VNET_HDR_LEN;
	else
		sc->vhdrlen = VNET_HDR_LEN - sizeof(uint16_t);

	offloads = negotiated_features & sc->backend_caps;
	for (unsigned int i = 0; i < sc->nbackends && error == 0; i++) {
		struct vtnet_backend *backend = &sc->backends[i];
		size_t header = offloads != 0 ? sc->vhdrlen : 0;

		if (offloads != 0 || backend->vhdrlen != 0)
			error = netbe_set_cap(backend->be, offloads, header);
		backend->vhdrlen = netbe_get_vnet_hdr_len(backend->be);
		if (backend->vhdrlen != header)
			error = EIO;
	}
	sc->vsc_features = negotiated_features;
	sc->features_negotiated = error == 0;
	if (error != 0) {
		for (unsigned int i = 0; i < sc->max_pairs; i++)
			sc->pairs[i].tx_started = false;
		pci_vtnet_disable_rx(sc);
	}
	return (error);
}

static void
pci_vtnet_neg_features(void *vsc, uint64_t negotiated_features)
{
	struct pci_vtnet_softc *sc = vsc;
	int error;

	pci_vtnet_quiesce(sc);
	error = pci_vtnet_apply_features(sc, negotiated_features);
	pci_vtnet_unquiesce(sc);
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
	pci_vtnet_quiesce(sc);
}

static void
pci_vtnet_announce(struct pci_vtnet_softc *sc)
{
	struct {
		struct ether_header eth;
		struct ether_arp arp;
		uint8_t pad[ETHERMIN - sizeof(struct ether_arp)];
	} frame;
	struct virtio_net_rxhdr hdr;
	struct vtnet_backend *backend;
	struct iovec iov[2];
	const uint8_t *mac;
	ssize_t sent;

	/*
	 * A quiet guest may be waiting for a unicast packet that the switch
	 * still forwards to its old port. Advertise the restored MAC
	 * via broadcast RARP without assuming a guest IP address. All TX
	 * queues are still quiesced and only one backend needs to send.
	 */
	mac = sc->vsc_config.mac;
	if (sc->nbackends == 0 ||
	    ETHER_IS_MULTICAST(mac) || ETHER_IS_ZERO(mac))
		return;
	backend = &sc->backends[0];
	memset(&frame, 0, sizeof(frame));
	memset(frame.eth.ether_dhost, 0xff, ETHER_ADDR_LEN);
	memcpy(frame.eth.ether_shost, mac, ETHER_ADDR_LEN);
	frame.eth.ether_type = htons(ETHERTYPE_REVARP);
	frame.arp.arp_hrd = htons(ARPHRD_ETHER);
	frame.arp.arp_pro = htons(ETHERTYPE_IP);
	frame.arp.arp_hln = ETHER_ADDR_LEN;
	frame.arp.arp_pln = sizeof(struct in_addr);
	frame.arp.arp_op = htons(ARPOP_REVREQUEST);
	memcpy(frame.arp.arp_sha, mac, ETHER_ADDR_LEN);
	memcpy(frame.arp.arp_tha, mac, ETHER_ADDR_LEN);

	memset(&hdr, 0, sizeof(hdr));
	iov[0] = (struct iovec){ &hdr, backend->vhdrlen };
	iov[1] = (struct iovec){ &frame, sizeof(frame) };
	if (backend->vhdrlen == 0)
		sent = netbe_send(backend->be, &iov[1], 1);
	else
		sent = netbe_send(backend->be, iov, 2);
	if (sent != (ssize_t)(sizeof(frame) + backend->vhdrlen))
		WPRINTF(("vtnet: could not announce restored MAC address"));
}

size_t
pci_vtnet_saved_mac_offset(const struct pci_devinst *pi)
{
	const struct pci_vtnet_softc *sc;

	if (pi->pi_d->pe_init != pci_vtnet_init)
		return (0);
	sc = pi->pi_arg;
	return (sc->saved_mac_offset);
}

/*
 * Adamantium live migration, directed by Shaun Ollivierre (Akita Labs Inc.).
 * After the receiver claims the guest, let its open TAP queue incoming
 * retries during RAM restore. Never use the hint as the address to send.
 * Only the configured local address may be announced, and it must match
 * the saved device. The normal resume announcement remains in place.
 */
void
pci_vtnet_early_announce(struct pci_devinst *pi, const uint8_t *data, size_t len)
{
	struct pci_vtnet_softc *sc;

	if (pi->pi_d->pe_init != pci_vtnet_init || len < ETHER_ADDR_LEN)
		return;
	sc = pi->pi_arg;
	if (sc->nbackends == 0 || !netbe_is_tap(sc->backends[0].be) ||
	    sc->backends[0].vhdrlen != 0 ||
	    memcmp(sc->vsc_config.mac, data, ETHER_ADDR_LEN) != 0)
		return;
	pci_vtnet_announce(sc);
}

/*
 * Adamantium migration work led by Shaun Ollivierre, Akita Labs Inc.
 * While the final RAM scan runs, a request and the preceding ACK may
 * reach the old TAP. Carry a small FIFO with the NIC to avoid waiting
 * for a transport timeout. Only a delta suspend can append these records.
 * Keep the bound independent of traffic volume and the guest ring size.
 */
#define	VTNET_RX_V1	0x31585254U	/* TRX1 */

int
pci_vtnet_save_rx(struct vm_snapshot_meta *meta)
{
	struct pci_devinst *pi = meta->dev_data;
	struct pci_vtnet_softc *sc = pi->pi_arg;
	uint32_t header[2];
	void *frame;
	size_t len;
	unsigned int i;
	int error;

	if (sc->nbackends != 1 || sc->backends[0].vhdrlen != 0 ||
	    !sc->rx_started || sc->rx_failed ||
	    ETHER_IS_MULTICAST(sc->vsc_config.mac) ||
	    ETHER_IS_ZERO(sc->vsc_config.mac))
		return (0);
	for (i = 0; i < NETBE_TAP_FRAMES; i++) {
		len = netbe_tap_hold(sc->backends[0].be, i, &frame);
		if (len == 0)
			break;
		sc->rx_held = true;
		if (len < ETHER_HDR_LEN ||
		    memcmp(frame, sc->vsc_config.mac, ETHER_ADDR_LEN) != 0)
			break;
		header[0] = VTNET_RX_V1;
		header[1] = len;
		error = vm_snapshot_buf(header, sizeof(header), meta);
		if (error == 0)
			error = vm_snapshot_buf(frame, len, meta);
		if (error != 0)
			return (error);
	}
	FPRINTLN(stderr, "vtnet: saved pending TAP frames=%u", i);
	return (0);
}

static int
pci_vtnet_restore_rx(struct pci_vtnet_softc *sc, struct vm_snapshot_meta *meta,
    const uint8_t *mac)
{
	uint32_t header[2];
	unsigned int i;
	int error;

	if (!get_config_bool_default("migration.preserve_rx", false) ||
	    sc->nbackends != 1 || sc->backends[0].vhdrlen != 0 ||
	    !sc->rx_started || !vi_driver_ready(&sc->vsc_vs))
		return (ENOTSUP);
	if (ETHER_IS_MULTICAST(mac) || ETHER_IS_ZERO(mac) ||
	    memcmp(mac, sc->vsc_config.mac, ETHER_ADDR_LEN) != 0)
		return (EINVAL);
	/* Restore failure exits before the device or any vCPU can run. */
	for (i = 0; meta->buffer.buf_rem != 0; i++) {
		if (i >= NETBE_TAP_FRAMES ||
		    vm_snapshot_buf(header, sizeof(header), meta) != 0 ||
		    header[0] != VTNET_RX_V1 || header[1] < ETHER_HDR_LEN ||
		    header[1] > meta->buffer.buf_rem ||
		    memcmp(mac, meta->buffer.buf, ETHER_ADDR_LEN) != 0)
			return (EINVAL);
		error = netbe_tap_stage(sc->backends[0].be, i,
		    meta->buffer.buf, header[1]);
		if (error != 0)
			return (error);
		meta->buffer.buf += header[1];
		meta->buffer.buf_rem -= header[1];
	}
	sc->rx_held = true;
	FPRINTLN(stderr, "vtnet: staged pending TAP frames=%u", i);
	return (0);
}

static void
pci_vtnet_resume(void *vsc)
{
	struct pci_vtnet_softc *sc = vsc;

	DPRINTF(("vtnet: device resume requested !\n"));

	if (sc->announce_on_resume) {
		sc->announce_on_resume = false;
		if (vi_driver_ready(&sc->vsc_vs))
			pci_vtnet_announce(sc);
	}
	/* A userspace bounce buffer cannot make the TAP fd readable. */
	if (sc->rx_held) {
		if (!pci_vtnet_rx(&sc->backends[0])) {
			sc->rx_failed = true;
			pci_vtnet_disable_rx(sc);
			vi_needs_reset(&sc->vsc_vs);
		}
	}
	pci_vtnet_unquiesce(sc);
	pthread_mutex_unlock(&sc->vsc_mtx);
}

static int
pci_vtnet_snapshot(void *vsc, struct vm_snapshot_meta *meta)
{
	int ret;
	struct pci_vtnet_softc *sc = vsc;
	size_t be_vhdrlen;
	uint8_t mac[ETHER_ADDR_LEN];

	DPRINTF(("vtnet: device snapshot requested !\n"));

	/*
	 * Queues and consts should have been saved by the more generic
	 * vi_pci_snapshot function. We need to save only our features and
	 * config.
	 */

	SNAPSHOT_VAR_OR_LEAVE(sc->vsc_features, meta, ret, done);
	SNAPSHOT_VAR_OR_LEAVE(sc->features_negotiated, meta, ret, done);

	/* Index the actual MAC in this record, including variable-sized rings. */
	if (meta->op == VM_SNAPSHOT_SAVE) {
		sc->saved_mac_offset = 0;
		if (sc->features_negotiated && vi_driver_ready(&sc->vsc_vs) &&
		    sc->nbackends != 0 && netbe_is_tap(sc->backends[0].be))
			sc->saved_mac_offset = vm_get_snapshot_size(meta) +
			    offsetof(struct virtio_net_config, mac);
	}
	memcpy(mac, sc->vsc_config.mac, sizeof(mac));
	SNAPSHOT_BUF_OR_LEAVE(&sc->vsc_config, sc->vsc_consts.vc_cfgsize,
	    meta, ret, done);
	SNAPSHOT_VAR_OR_LEAVE(sc->rx_merge, meta, ret, done);

	SNAPSHOT_VAR_OR_LEAVE(sc->vhdrlen, meta, ret, done);
	/* The restored backend may require a different header length. */
	be_vhdrlen = sc->nbackends != 0 ? sc->backends[0].vhdrlen : 0;
	SNAPSHOT_VAR_OR_LEAVE(be_vhdrlen, meta, ret, done);
	/* Keep the original snapshot layout for configurations with one pair. */
	if (sc->max_pairs > 1) {
		SNAPSHOT_VAR_OR_LEAVE(sc->active_pairs, meta, ret, done);
		SNAPSHOT_VAR_OR_LEAVE(sc->active_tx, meta, ret, done);
		SNAPSHOT_VAR_OR_LEAVE(sc->rss, meta, ret, done);
	}

	if (meta->op == VM_SNAPSHOT_RESTORE && sc->features_negotiated) {
		if (sc->active_pairs == 0 || sc->active_pairs > sc->max_pairs ||
		    sc->active_tx == 0 || sc->active_tx > sc->max_pairs ||
		    (sc->rss.entries != 0 &&
		    ((sc->vsc_features & VIRTIO_NET_F_RSS) == 0 ||
		    !vtnet_rss_valid(&sc->rss, sc->active_pairs))) ||
		    (sc->rss.entries == 0 && (sc->active_tx != sc->active_pairs ||
		    (sc->active_pairs > 1 && (sc->vsc_features & VIRTIO_NET_F_MQ) == 0)))) {
			ret = EINVAL;
			goto done;
		}
		ret = pci_vtnet_apply_features(sc, sc->vsc_features);
		if (ret != 0)
			goto done;
		pci_vtnet_clear_flows(sc);
		sc->rx_started = false;
		for (unsigned int i = 0; i < sc->active_tx; i++)
			sc->pairs[i].tx_started =
			    vq_ring_ready(&sc->vsc_queues[2 * i + 1]);
		for (unsigned int i = 0; i < sc->active_pairs; i++) {
			if (vq_ring_ready(&sc->vsc_queues[2 * i]))
				sc->rx_started = true;
		}
		if (sc->rx_started)
			for (unsigned int i = 0; i < sc->nbackends; i++)
				netbe_rx_enable(sc->backends[i].be);
		sc->announce_on_resume = true;
	}
	if (meta->op == VM_SNAPSHOT_RESTORE && meta->buffer.buf_rem != 0)
		ret = pci_vtnet_restore_rx(sc, meta, mac);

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
