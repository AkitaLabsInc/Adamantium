/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2019 Vincenzo Maffione <vmaffione@FreeBSD.org>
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
 * THIS SOFTWARE IS PROVIDED BY THE AUTHOR AND CONTRIBUTORS``AS IS'' AND
 * ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR
 * PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE AUTHOR OR CONTRIBUTORS
 * BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY,
 * OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT
 * OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR
 * BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY,
 * WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE
 * OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE,
 * EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */

#include <sys/param.h>
#include <sys/event.h>
#include <net/if.h>
#include <net/netmap.h>
#include <net/netmap_virt.h>
#define NETMAP_WITH_LIBS
#include <net/netmap_user.h>

#include <assert.h>
#include <err.h>
#include <errno.h>
#include <pthread.h>
#include <pthread_np.h>

#include "debug.h"
#include "iov.h"
#include "mevent.h"
#include "net_backends.h"
#include "net_backends_priv.h"

/* The virtio-net features supported by netmap. */
#define NETMAP_FEATURES (VIRTIO_NET_F_CSUM | VIRTIO_NET_F_HOST_TSO4 | \
		VIRTIO_NET_F_HOST_TSO6 | VIRTIO_NET_F_HOST_UFO | \
		VIRTIO_NET_F_GUEST_CSUM | VIRTIO_NET_F_GUEST_TSO4 | \
		VIRTIO_NET_F_GUEST_TSO6 | VIRTIO_NET_F_GUEST_UFO)

struct netmap_priv {
	char ifname[IFNAMSIZ];
	struct nm_desc *nmd;
	uint16_t memid;
	struct netmap_ring *rx;
	struct netmap_ring *tx;
	unsigned int rx_next;
	bool tx_pending;
	struct mevent *mevp;
	int rx_kq;
	pthread_t rx_tid;
	bool rx_enabled;
	net_be_rxeof_t cb;
	void *cb_param;
};

static void
nmreq_init(struct nmreq *req, char *ifname)
{

	memset(req, 0, sizeof(*req));
	strlcpy(req->nr_name, ifname, sizeof(req->nr_name));
	req->nr_version = NETMAP_API;
}

static int
netmap_set_vnet_hdr_len(struct net_backend *be, int vnet_hdr_len)
{
	int err;
	struct nmreq req;
	struct netmap_priv *priv = NET_BE_PRIV(be);

	nmreq_init(&req, priv->ifname);
	req.nr_cmd = NETMAP_BDG_VNET_HDR;
	req.nr_arg1 = vnet_hdr_len;
	err = ioctl(be->fd, NIOCREGIF, &req);
	if (err) {
		EPRINTLN("Unable to set vnet header length %d", vnet_hdr_len);
		return (err);
	}

	be->be_vnet_hdr_len = vnet_hdr_len;

	return (0);
}

static int
netmap_has_vnet_hdr_len(struct net_backend *be, unsigned vnet_hdr_len)
{
	unsigned prev_hdr_len = be->be_vnet_hdr_len;
	int ret;

	if (vnet_hdr_len == prev_hdr_len) {
		return (1);
	}

	ret = netmap_set_vnet_hdr_len(be, vnet_hdr_len);
	if (ret) {
		return (0);
	}

	netmap_set_vnet_hdr_len(be, prev_hdr_len);

	return (1);
}

static uint64_t
netmap_get_cap(struct net_backend *be)
{

	return (netmap_has_vnet_hdr_len(be, VNET_HDR_LEN) ?
	    NETMAP_FEATURES : 0);
}

static int
netmap_set_cap(struct net_backend *be, uint64_t features __unused,
    unsigned vnet_hdr_len)
{

	return (netmap_set_vnet_hdr_len(be, vnet_hdr_len));
}

/*
 * A multiqueue registration has a separate fd and RX ring for each
 * backend. Wait directly on that fd so a busy ring cannot occupy the
 * main event thread, or delay another ring's receive callback.
 */
static int
netmap_rx_change(int kq, struct kevent *events, int count)
{
	int ret;

	do {
		ret = kevent(kq, events, count, NULL, 0, NULL);
	} while (ret == -1 && errno == EINTR);
	return (ret);
}

static void *
netmap_rx_worker(void *arg)
{
	struct net_backend *be = arg;
	struct netmap_priv *priv = NET_BE_PRIV(be);
	struct kevent ev[2];
	int n;

	for (;;) {
		n = kevent(priv->rx_kq, NULL, 0, ev, nitems(ev), NULL);
		if (n == -1) {
			if (errno == EINTR)
				continue;
			EPRINTLN("netmap: receive wait failed: %s", strerror(errno));
			return (NULL);
		}
		for (int i = 0; i < n; i++)
			if (ev[i].filter == EVFILT_USER)
				return (NULL);
		if (n != 0)
			priv->cb(be->fd, EVF_READ, priv->cb_param);
	}
}

static int
netmap_rx_start(struct net_backend *be)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);
	char name[MAXCOMLEN + 1];
	struct kevent ev[2];
	int error;

	priv->rx_kq = kqueue();
	if (priv->rx_kq == -1)
		return (errno);
	EV_SET(&ev[0], be->fd, EVFILT_READ, EV_ADD | EV_DISABLE, 0, 0, NULL);
	EV_SET(&ev[1], 0, EVFILT_USER, EV_ADD | EV_CLEAR, 0, 0, NULL);
	if (netmap_rx_change(priv->rx_kq, ev, nitems(ev)) < 0)
		error = errno;
	else
		error = pthread_create(&priv->rx_tid, NULL, netmap_rx_worker, be);
	if (error != 0) {
		close(priv->rx_kq);
		priv->rx_kq = -1;
		return (error);
	}
	snprintf(name, sizeof(name), "netmap-%u rx", be->queue_index);
	pthread_set_name_np(priv->rx_tid, name);
	return (0);
}

static void
netmap_rx_set(struct net_backend *be, bool enable)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);
	struct kevent ev;

	if (enable == priv->rx_enabled)
		return;
	EV_SET(&ev, be->fd, EVFILT_READ, enable ? EV_ENABLE : EV_DISABLE,
	    0, 0, NULL);
	if (netmap_rx_change(priv->rx_kq, &ev, 1) == 0)
		priv->rx_enabled = enable;
	else
		EPRINTLN("netmap: receive event update failed: %s", strerror(errno));
}

static int
netmap_init(struct net_backend *be, const char *devname,
    nvlist_t *nvl __unused, net_be_rxeof_t cb, void *param)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);
	struct nmreq req = {0};
	char port[IFNAMSIZ + 32];
	int error;

	if (be->queue_count > 1) {
		/* Register only this pair of NIC/VALE rings on its own fd.
		 * For a new VALE port, request the full ring configuration. */
		if (snprintf(port, sizeof(port), "%s-%u", devname,
		    be->queue_index) >= (int)sizeof(port))
			return (EINVAL);
		if (strncmp(devname, "vale", 4) == 0)
			req.nr_rx_rings = req.nr_tx_rings = be->queue_count;
		devname = port;
	}

	priv->nmd = nm_open(devname, &req, NETMAP_NO_TX_POLL, NULL);
	if (priv->nmd == NULL) {
		EPRINTLN("Unable to nm_open(): interface '%s', errno (%s)",
		    devname, strerror(errno));
		return (-1);
	}

	if (be->queue_count > 1 &&
	    ((priv->nmd->req.nr_flags & NR_REG_MASK) != NR_REG_ONE_NIC ||
	    priv->nmd->first_rx_ring != be->queue_index ||
	    priv->nmd->first_tx_ring != be->queue_index ||
	    priv->nmd->req.nr_rx_rings != be->queue_count ||
	    priv->nmd->req.nr_tx_rings != be->queue_count)) {
		EPRINTLN("netmap: requested queue count must match port TX and RX rings");
		nm_close(priv->nmd);
		priv->nmd = NULL;
		return (EINVAL);
	}
	strlcpy(priv->ifname, priv->nmd->req.nr_name, sizeof(priv->ifname));
	priv->memid = priv->nmd->req.nr_arg2;
	priv->rx_next = priv->nmd->first_rx_ring;
	priv->tx = NETMAP_TXRING(priv->nmd->nifp, priv->nmd->first_tx_ring);
	priv->rx = NETMAP_RXRING(priv->nmd->nifp, priv->rx_next);
	priv->cb = cb;
	priv->cb_param = param;
	be->fd = priv->nmd->fd;

	priv->rx_kq = -1;
	if (be->queue_count > 1)
		error = netmap_rx_start(be);
	else {
		priv->mevp = mevent_add_disabled(be->fd, EVF_READ, cb, param);
		error = priv->mevp == NULL ? EIO : 0;
	}
	if (error != 0) {
		EPRINTLN("netmap: cannot register RX event: %s", strerror(error));
		nm_close(priv->nmd);
		priv->nmd = NULL;
		be->fd = -1;
		return (error);
	}

	return (0);
}

static void
netmap_cleanup(struct net_backend *be)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);
	struct kevent ev;

	if (priv->rx_kq >= 0) {
		EV_SET(&ev, 0, EVFILT_USER, 0, NOTE_TRIGGER, 0, NULL);
		if (netmap_rx_change(priv->rx_kq, &ev, 1) < 0)
			err(1, "netmap: cannot stop RX worker");
		pthread_join(priv->rx_tid, NULL);
		close(priv->rx_kq);
		priv->rx_kq = -1;
	}
	if (priv->mevp) {
		mevent_delete(priv->mevp);
	}
	if (priv->nmd) {
		nm_close(priv->nmd);
	}
	be->fd = -1;
}

static int
netmap_tx_sync(struct net_backend *be)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);
	int error;

	do {
		error = ioctl(be->fd, NIOCTXSYNC, NULL);
	} while (error < 0 && errno == EINTR);
	if (error == 0)
		priv->tx_pending = false;
	return (error);
}

static int
netmap_tx_flush(struct net_backend *be)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);

	return (priv->tx_pending ? netmap_tx_sync(be) : 0);
}

static ssize_t
netmap_send_packet(struct net_backend *be, const struct iovec *iov, int iovcnt,
    bool deferred)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);
	struct netmap_ring *ring = priv->tx;
	struct netmap_slot *slot;
	const uint8_t *src;
	uint8_t *buf;
	size_t total, needed, used, len, copy;
	uint32_t head;
	int i;

	total = count_iov(iov, iovcnt);
	if (total == 0)
		return (0);
	needed = howmany(total, ring->nr_buf_size);
	/*
	 * Reclaim space before dropping a packet. Reserve every fragment
	 * before modifying any slots, so no partial packet is published.
	 */
	if (needed > nm_ring_space(ring)) {
		if (netmap_tx_sync(be) < 0)
			return (-1);
		if (needed > nm_ring_space(ring)) {
			errno = ENOBUFS;
			return (-1);
		}
	}

	head = ring->head;
	slot = &ring->slot[head];
	buf = (uint8_t *)NETMAP_BUF(ring, slot->buf_idx);
	used = 0;
	for (i = 0; i < iovcnt; i++) {
		src = iov[i].iov_base;
		len = iov[i].iov_len;
		while (len > 0) {
			if (used == ring->nr_buf_size) {
				slot->len = used;
				slot->flags = NS_MOREFRAG;
				head = nm_ring_next(ring, head);
				slot = &ring->slot[head];
				buf = (uint8_t *)NETMAP_BUF(ring, slot->buf_idx);
				used = 0;
			}
			copy = MIN(len, ring->nr_buf_size - used);
			memcpy(buf + used, src, copy);
			src += copy;
			len -= copy;
			used += copy;
		}
	}
	slot->len = used;
	slot->flags = 0;
	ring->head = ring->cur = nm_ring_next(ring, head);
	priv->tx_pending = true;
	if (!deferred && netmap_tx_sync(be) < 0)
		return (-1);
	return (total);
}

static ssize_t
netmap_send(struct net_backend *be, const struct iovec *iov, int iovcnt)
{
	return (netmap_send_packet(be, iov, iovcnt, false));
}

static ssize_t
netmap_send_deferred(struct net_backend *be, const struct iovec *iov, int iovcnt)
{
	return (netmap_send_packet(be, iov, iovcnt, true));
}

static ssize_t
netmap_ring_recvlen(struct netmap_ring *ring)
{
	uint32_t head = ring->head;
	ssize_t totlen = 0;

	while (head != ring->tail) {
		struct netmap_slot *slot = ring->slot + head;

		totlen += slot->len;
		if ((slot->flags & NS_MOREFRAG) == 0)
			return (totlen);
		head = nm_ring_next(ring, head);
	}

	return (0);
}

static ssize_t
netmap_peek_recvlen(struct net_backend *be)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);
	struct nm_desc *nmd = priv->nmd;
	unsigned int count = nmd->last_rx_ring - nmd->first_rx_ring + 1;

	/* Retain the selected ring until the frame is consumed. Scan all
	 * registered rings for a single-queue front end as well. */
	for (unsigned int i = 0; i < count; i++) {
		unsigned int index = nmd->first_rx_ring +
		    (priv->rx_next - nmd->first_rx_ring + i) % count;
		struct netmap_ring *ring = NETMAP_RXRING(nmd->nifp, index);
		ssize_t len = netmap_ring_recvlen(ring);

		if (len > 0) {
			priv->rx_next = index;
			priv->rx = ring;
			return (len);
		}
	}
	return (0);
}

static ssize_t
netmap_peek_prefix(struct net_backend *be, void *buf, size_t len)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);
	struct netmap_ring *ring = priv->rx;
	uint32_t head = ring->head;
	size_t copied = 0;

	while (copied < len && head != ring->tail) {
		struct netmap_slot *slot = &ring->slot[head];
		size_t count = MIN(len - copied, slot->len);

		memcpy((uint8_t *)buf + copied, NETMAP_BUF(ring, slot->buf_idx),
		    count);
		copied += count;
		if ((slot->flags & NS_MOREFRAG) == 0)
			break;
		head = nm_ring_next(ring, head);
	}
	return (copied);
}

static void
netmap_rx_advance(struct netmap_priv *priv)
{
	priv->rx_next = priv->rx_next == priv->nmd->last_rx_ring ?
	    priv->nmd->first_rx_ring : priv->rx_next + 1;
}

static ssize_t
netmap_recv(struct net_backend *be, const struct iovec *iov, int iovcnt)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);
	struct netmap_slot *slot = NULL;
	struct netmap_ring *ring;
	uint8_t *iov_frag_buf;
	size_t iov_frag_size;
	ssize_t totlen = 0;
	uint32_t head;

	assert(iovcnt);

	ring = priv->rx;
	head = ring->head;
	iov_frag_buf = iov->iov_base;
	iov_frag_size = iov->iov_len;

	do {
		uint8_t *nm_buf;
		size_t nm_buf_len;

		if (head == ring->tail) {
			return (0);
		}

		slot = ring->slot + head;
		nm_buf = NETMAP_BUF(ring, slot->buf_idx);
		nm_buf_len = slot->len;

		for (;;) {
			size_t copylen = nm_buf_len < iov_frag_size ?
			    nm_buf_len : iov_frag_size;

			memcpy(iov_frag_buf, nm_buf, copylen);
			nm_buf += copylen;
			nm_buf_len -= copylen;
			iov_frag_buf += copylen;
			iov_frag_size -= copylen;
			totlen += copylen;

			if (nm_buf_len == 0) {
				break;
			}

			iov++;
			iovcnt--;
			if (iovcnt == 0) {
				/* No space to receive. */
				EPRINTLN("Short iov, drop %zd bytes",
				    totlen);
				/*
				 * Consume the rest of this packet so the
				 * next read can make progress.
				 */
				while (head != ring->tail) {
					slot = &ring->slot[head];
					head = nm_ring_next(ring, head);
					if ((slot->flags & NS_MOREFRAG) == 0)
						break;
				}
				ring->head = ring->cur = head;
				netmap_rx_advance(priv);
				return (-ENOSPC);
			}
			iov_frag_buf = iov->iov_base;
			iov_frag_size = iov->iov_len;
		}

		head = nm_ring_next(ring, head);

	} while (slot->flags & NS_MOREFRAG);

	/* Release slots to netmap. */
	ring->head = ring->cur = head;
	netmap_rx_advance(priv);

	return (totlen);
}

static void
netmap_recv_enable(struct net_backend *be)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);

	if (priv->rx_kq >= 0)
		netmap_rx_set(be, true);
	else
		mevent_enable(priv->mevp);
}

static void
netmap_recv_disable(struct net_backend *be)
{
	struct netmap_priv *priv = NET_BE_PRIV(be);

	if (priv->rx_kq >= 0)
		netmap_rx_set(be, false);
	else
		mevent_disable(priv->mevp);
}

static struct net_backend netmap_backend = {
	.prefix = "netmap",
	.multi_queue = true,
	.priv_size = sizeof(struct netmap_priv),
	.init = netmap_init,
	.cleanup = netmap_cleanup,
	.send = netmap_send,
	.send_deferred = netmap_send_deferred,
	.tx_flush = netmap_tx_flush,
	.peek_recvlen = netmap_peek_recvlen,
	.peek_prefix = netmap_peek_prefix,
	.recv = netmap_recv,
	.recv_enable = netmap_recv_enable,
	.recv_disable = netmap_recv_disable,
	.get_cap = netmap_get_cap,
	.set_cap = netmap_set_cap,
};

/* A clone of the netmap backend, with a different prefix. */
static struct net_backend vale_backend = {
	.prefix = "vale",
	.multi_queue = true,
	.priv_size = sizeof(struct netmap_priv),
	.init = netmap_init,
	.cleanup = netmap_cleanup,
	.send = netmap_send,
	.send_deferred = netmap_send_deferred,
	.tx_flush = netmap_tx_flush,
	.peek_recvlen = netmap_peek_recvlen,
	.peek_prefix = netmap_peek_prefix,
	.recv = netmap_recv,
	.recv_enable = netmap_recv_enable,
	.recv_disable = netmap_recv_disable,
	.get_cap = netmap_get_cap,
	.set_cap = netmap_set_cap,
};

DATA_SET(net_backend_set, netmap_backend);
DATA_SET(net_backend_set, vale_backend);
