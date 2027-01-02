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

/*
 * This file implements multiple network backends (tap, netmap, ...),
 * to be used by network frontends such as virtio-net and e1000.
 * The API to access the backend (e.g. send/receive packets, negotiate
 * features) is exported by net_backends.h.
 */

#include <sys/param.h>
#ifndef WITHOUT_CAPSICUM
#include <sys/capsicum.h>
#endif
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/uio.h>

#include <net/if.h>
#include <net/if_tap.h>

#include <assert.h>
#ifndef WITHOUT_CAPSICUM
#include <capsicum_helpers.h>
#endif
#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <pthread_np.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <sysexits.h>
#include <unistd.h>

#include "config.h"
#include "debug.h"
#include "iov.h"
#include "mevent.h"
#include "net_backends.h"
#include "net_backends_priv.h"
#include "pci_emul.h"

#define	NET_BE_SIZE(be)		(sizeof(*be) + (be)->priv_size)

void
tap_cleanup(struct net_backend *be)
{
	struct tap_priv *priv = NET_BE_PRIV(be);

	if (priv->mevp) {
		mevent_delete(priv->mevp);
	}
	if (be->fd != -1) {
		close(be->fd);
		be->fd = -1;
	}
}

static int
tap_init(struct net_backend *be, const char *devname,
    nvlist_t *nvl, net_be_rxeof_t cb, void *param)
{
	struct tap_priv *priv = NET_BE_PRIV(be);
	char tbuf[80];
	int opt = 1, up = IFF_UP, pending;

#ifndef WITHOUT_CAPSICUM
	cap_rights_t rights;
	cap_ioctl_t cmds[] = { FIONREAD, TAPGFRAMEPREFIX };
	size_t ncmds;
#endif

	if (cb == NULL) {
		EPRINTLN("TAP backend requires non-NULL callback");
		return (-1);
	}

	strcpy(tbuf, "/dev/");
	strlcat(tbuf, devname, sizeof(tbuf));

	be->fd = open(tbuf, O_RDWR);
	if (be->fd == -1) {
		EPRINTLN("open of tap device %s failed", tbuf);
		goto error;
	}

	/*
	 * Set non-blocking and register for read
	 * notifications with the event loop
	 */
	if (ioctl(be->fd, FIONBIO, &opt) < 0) {
		EPRINTLN("tap device O_NONBLOCK failed");
		goto error;
	}

	if (strncmp("ngd", be->prefix, 3) &&
	    ioctl(be->fd, VMIO_SIOCSIFFLAGS, up)) {
		EPRINTLN("tap device link up failed");
		goto error;
	}

	/*
	 * tap(4) reports the size of the next queued frame with FIONREAD.
	 * This permits readv directly into guest buffers when requested.
	 */
	if (get_config_bool_node_default(nvl, "rx_direct", false) &&
	    strcmp(be->prefix, "ngd") != 0) {
		if (ioctl(be->fd, FIONREAD, &pending) == 0)
			priv->direct_rx = true;
		else
			warn("tap direct receive unavailable, using bounce buffer");
	}
#ifndef WITHOUT_CAPSICUM
	cap_rights_init(&rights, CAP_EVENT, CAP_READ, CAP_WRITE);
	ncmds = priv->direct_rx ? nitems(cmds) : 0;
#ifdef BHYVE_SNAPSHOT
	/* Buffered RX needs only the length of the next pending packet. */
	if (!priv->direct_rx && netbe_is_tap(be) &&
	    get_config_bool_default("migration.preserve_rx", false))
		ncmds = 1;
#endif
	if (ncmds != 0)
		cap_rights_set(&rights, CAP_IOCTL);
	if (caph_rights_limit(be->fd, &rights) == -1)
		errx(EX_OSERR, "Unable to apply rights for sandbox");
	if (ncmds != 0 && caph_ioctls_limit(be->fd, cmds, ncmds) == -1)
		errx(EX_OSERR, "Unable to limit tap receive ioctls");
#endif

	priv->peek_prefix = priv->direct_rx;
	memset(priv->bbuf, 0, sizeof(priv->bbuf));
	priv->bbuflen = 0;

	priv->mevp = mevent_add_disabled(be->fd, EVF_READ, cb, param);
	if (priv->mevp == NULL) {
		EPRINTLN("Could not register event");
		goto error;
	}

	return (0);

error:
	tap_cleanup(be);
	return (-1);
}

/*
 * Called to send a buffer chain out to the tap device
 */
ssize_t
tap_send(struct net_backend *be, const struct iovec *iov, int iovcnt)
{
	return (writev(be->fd, iov, iovcnt));
}

ssize_t
tap_peek_recvlen(struct net_backend *be)
{
	struct tap_priv *priv = NET_BE_PRIV(be);
	ssize_t ret;
	int pending;

	if (priv->bbuflen > 0)
		return (priv->bbuflen);

	if (priv->direct_rx) {
		if (ioctl(be->fd, FIONREAD, &pending) == 0)
			return (pending);
		if (errno == EINTR)
			return (0);
		priv->direct_rx = false;
		warn("tap direct receive failed, using bounce buffer");
	}

	/*
	 * Read the next packet (if any) into the bounce buffer, so
	 * that we get to know its length and we can return that
	 * to the caller.
	 */
	ret = read(be->fd, priv->bbuf, sizeof(priv->bbuf));
	if (ret < 0 && errno == EWOULDBLOCK) {
		return (0);
	}

	if (ret > 0)
		priv->bbuflen = ret;

	return (ret);
}

ssize_t
tap_peek_prefix(struct net_backend *be, void *buf, size_t len)
{
	struct tap_priv *priv = NET_BE_PRIV(be);
	struct tap_frame_prefix prefix;
	ssize_t n;

	/* Keep the payload queued for readv directly into guest buffers. */
	if (priv->bbuflen == 0 && priv->direct_rx && priv->peek_prefix) {
		if (ioctl(be->fd, TAPGFRAMEPREFIX, &prefix) == 0) {
			len = MIN(len, MIN(prefix.length, sizeof(prefix.data)));
			memcpy(buf, prefix.data, len);
			return (len);
		}
		if (errno != EINTR)
			priv->peek_prefix = false;
	}
	/* Older TAP drivers need a buffered frame for flow classification. */
	if (priv->bbuflen == 0) {
		n = read(be->fd, priv->bbuf, sizeof(priv->bbuf));
		if (n <= 0)
			return (n < 0 && errno == EWOULDBLOCK ? 0 : n);
		priv->bbuflen = n;
	}
	len = MIN(len, (size_t)priv->bbuflen);
	memcpy(buf, priv->bbuf, len);
	return (len);
}

ssize_t
tap_recv(struct net_backend *be, const struct iovec *iov, int iovcnt)
{
	struct tap_priv *priv = NET_BE_PRIV(be);
	ssize_t ret;

	if (priv->bbuflen > 0) {
		/*
		 * A packet is available in the bounce buffer, so
		 * we read it from there.
		 */
		ret = buf_to_iov(priv->bbuf, priv->bbuflen,
		    iov, iovcnt);

#ifdef BHYVE_SNAPSHOT
		if (priv->ntail != 0) {
			size_t left = 0;
			for (unsigned int i = 0; i < priv->ntail; i++)
				left += priv->tail_len[i];
			memmove(priv->bbuf, priv->bbuf + priv->bbuflen, left);
			priv->bbuflen = priv->tail_len[0];
			priv->ntail--;
			memmove(priv->tail_len, priv->tail_len + 1,
			    priv->ntail * sizeof(priv->tail_len[0]));
		} else
#endif
			priv->bbuflen = 0;

		return (ret);
	}

	ret = readv(be->fd, iov, iovcnt);
	if (ret < 0 && errno == EWOULDBLOCK) {
		return (0);
	}

	return (ret);
}

void
tap_recv_enable(struct net_backend *be)
{
	struct tap_priv *priv = NET_BE_PRIV(be);

	mevent_enable(priv->mevp);
}

void
tap_recv_disable(struct net_backend *be)
{
	struct tap_priv *priv = NET_BE_PRIV(be);

	mevent_disable(priv->mevp);
}

uint64_t
tap_get_cap(struct net_backend *be __unused)
{

	return (0); /* no capabilities for now */
}

int
tap_set_cap(struct net_backend *be __unused, uint64_t features,
    unsigned vnet_hdr_len)
{

	return ((features || vnet_hdr_len) ? -1 : 0);
}

static struct net_backend tap_backend = {
	.prefix = "tap",
	.priv_size = sizeof(struct tap_priv),
	.init = tap_init,
	.cleanup = tap_cleanup,
	.send = tap_send,
	.peek_recvlen = tap_peek_recvlen,
	.peek_prefix = tap_peek_prefix,
	.recv = tap_recv,
	.recv_enable = tap_recv_enable,
	.recv_disable = tap_recv_disable,
	.get_cap = tap_get_cap,
	.set_cap = tap_set_cap,
};

/* A clone of the tap backend, with a different prefix. */
static struct net_backend vmnet_backend = {
	.prefix = "vmnet",
	.priv_size = sizeof(struct tap_priv),
	.init = tap_init,
	.cleanup = tap_cleanup,
	.send = tap_send,
	.peek_recvlen = tap_peek_recvlen,
	.peek_prefix = tap_peek_prefix,
	.recv = tap_recv,
	.recv_enable = tap_recv_enable,
	.recv_disable = tap_recv_disable,
	.get_cap = tap_get_cap,
	.set_cap = tap_set_cap,
};

/* A clone of the tap backend, with a different prefix. */
static struct net_backend ngd_backend = {
	.prefix = "ngd",
	.priv_size = sizeof(struct tap_priv),
	.init = tap_init,
	.cleanup = tap_cleanup,
	.send = tap_send,
	.peek_recvlen = tap_peek_recvlen,
	.peek_prefix = tap_peek_prefix,
	.recv = tap_recv,
	.recv_enable = tap_recv_enable,
	.recv_disable = tap_recv_disable,
	.get_cap = tap_get_cap,
	.set_cap = tap_set_cap,
};

DATA_SET(net_backend_set, tap_backend);
DATA_SET(net_backend_set, vmnet_backend);
DATA_SET(net_backend_set, ngd_backend);

int
netbe_legacy_config(nvlist_t *nvl, const char *opts)
{
	char *backend, *cp;

	if (opts == NULL)
		return (0);

	cp = strchr(opts, ',');
	if (cp == NULL) {
		set_config_value_node(nvl, "backend", opts);
		return (0);
	}
	backend = strndup(opts, cp - opts);
	set_config_value_node(nvl, "backend", backend);
	free(backend);
	return (pci_parse_legacy_config(nvl, cp + 1));
}

/*
 * Initialize a backend and attach to the frontend.
 * This is called during frontend initialization.
 *  @ret is a pointer to the backend to be initialized
 *  @devname is the backend-name as supplied on the command line,
 * 	e.g. -s 2:0,frontend-name,backend-name[,other-args]
 *  @cb is the receive callback supplied by the frontend,
 *	and it is invoked in the event loop when a receive
 *	event is generated in the hypervisor,
 *  @param is a pointer to the frontend, and normally used as
 *	the argument for the callback.
 */
static struct net_backend *
netbe_find(nvlist_t *nvl)
{
	struct net_backend **pbe;
	const char *value, *type;

	value = get_config_value_node(nvl, "backend");
	if (value == NULL)
		return (NULL);

	/*
	 * Use the type given by configuration if exists; otherwise
	 * use the prefix of the backend as the type.
	 */
	type = get_config_value_node(nvl, "type");
	if (type == NULL)
		type = value;

	/*
	 * Find the network backend that matches the user-provided
	 * device name. net_backend_set is built using a linker set.
	 */
	SET_FOREACH(pbe, net_backend_set) {
		if (strncmp(type, (*pbe)->prefix,
		    strlen((*pbe)->prefix)) == 0) {
			return (*pbe);
		}
	}
	return (NULL);
}

bool
netbe_is_tap(const struct net_backend *be)
{

	return (be != NULL && strcmp(be->prefix, "tap") == 0);
}

#ifdef BHYVE_SNAPSHOT
/*
 * Called under the frontend's exclusive RX lock. Keep the frames in
 * TAP's existing bounce buffer so an aborted suspend can deliver them.
 * No waiting or allocating based on the number of packets in flight.
 */
size_t
netbe_tap_hold(struct net_backend *be, unsigned int index, void **frame)
{
	struct tap_priv *priv;
	size_t off;
	ssize_t n;
	int pending;

	if (!netbe_is_tap(be) || index >= NETBE_TAP_FRAMES)
		return (0);
	priv = NET_BE_PRIV(be);
	off = 0;
	if (index != 0) {
		if (priv->bbuflen == 0 || index > priv->ntail + 1)
			return (0);
		off = priv->bbuflen;
		for (unsigned int i = 1; i < index; i++)
			off += priv->tail_len[i - 1];
	}
	*frame = priv->bbuf + off;
	if (priv->bbuflen != 0 && index <= priv->ntail)
		return (index == 0 ? (size_t)priv->bbuflen :
		    priv->tail_len[index - 1]);
	/* Never truncate the next datagram to fill a short tail. */
	if (off != 0 && (ioctl(be->fd, FIONREAD, &pending) != 0 ||
	    pending <= 0 || (size_t)pending > sizeof(priv->bbuf) - off))
		return (0);
	n = read(be->fd, *frame, sizeof(priv->bbuf) - off);
	if (n <= 0)
		return (0);
	if (index == 0)
		priv->bbuflen = n;
	else
		priv->tail_len[priv->ntail++] = n;
	return (n);
}

int
netbe_tap_stage(struct net_backend *be, unsigned int index, const void *frame,
    size_t len)
{
	struct tap_priv *priv;
	size_t off;

	if (!netbe_is_tap(be))
		return (ENOTSUP);
	priv = NET_BE_PRIV(be);
	if (index != (priv->bbuflen != 0 ? priv->ntail + 1 : 0))
		return (EBUSY);
	off = priv->bbuflen;
	for (unsigned int i = 0; i < priv->ntail; i++)
		off += priv->tail_len[i];
	if (len == 0 || len > sizeof(priv->bbuf) - off ||
	    priv->ntail >= NETBE_TAP_FRAMES - 1)
		return (EINVAL);
	memcpy(priv->bbuf + off, frame, len);
	if (off == 0)
		priv->bbuflen = len;
	else
		priv->tail_len[priv->ntail++] = len;
	return (0);
}
#endif

bool
netbe_multiqueue(nvlist_t *nvl)
{
	struct net_backend *be = netbe_find(nvl);

	return (be != NULL && be->multi_queue);
}

int
netbe_init_queue(struct net_backend **ret, nvlist_t *nvl, net_be_rxeof_t cb,
    void *param, unsigned int index, unsigned int count)
{
	struct net_backend *nbe, *tbe;
	char *devname;
	int err;

	*ret = NULL;
	tbe = netbe_find(nvl);
	if (tbe == NULL || count == 0 || index >= count ||
	    (count > 1 && !tbe->multi_queue))
		return (EINVAL);
	assert(tbe->init != NULL && tbe->cleanup != NULL && tbe->send != NULL &&
	    tbe->recv != NULL && tbe->get_cap != NULL && tbe->set_cap != NULL);
	devname = strdup(get_config_value_node(nvl, "backend"));
	if (devname == NULL)
		return (ENOMEM);

	nbe = calloc(1, NET_BE_SIZE(tbe));
	if (nbe == NULL) {
		free(devname);
		return (ENOMEM);
	}
	*nbe = *tbe;	/* copy the template */
	nbe->fd = -1;
	nbe->queue_index = index;
	nbe->queue_count = count;
	nbe->be_vnet_hdr_len = 0;
	nbe->fe_vnet_hdr_len = 0;

	/* Initialize the backend. */
	err = nbe->init(nbe, devname, nvl, cb, param);
	if (err) {
		free(devname);
		free(nbe);
		return (err);
	}

	*ret = nbe;
	free(devname);

	return (0);
}

int
netbe_init(struct net_backend **ret, nvlist_t *nvl, net_be_rxeof_t cb,
    void *param)
{
	return (netbe_init_queue(ret, nvl, cb, param, 0, 1));
}

void
netbe_cleanup(struct net_backend *be)
{

	if (be != NULL) {
		be->cleanup(be);
		free(be);
	}
}

uint64_t
netbe_get_cap(struct net_backend *be)
{

	assert(be != NULL);
	return (be->get_cap(be));
}

int
netbe_set_cap(struct net_backend *be, uint64_t features,
	      unsigned vnet_hdr_len)
{
	unsigned old_hdr_len;
	int ret;

	assert(be != NULL);

	/* There are only three valid lengths, i.e., 0, 10 and 12. */
	if (vnet_hdr_len && vnet_hdr_len != VNET_HDR_LEN
		&& vnet_hdr_len != (VNET_HDR_LEN - sizeof(uint16_t)))
		return (-1);

	old_hdr_len = be->fe_vnet_hdr_len;
	be->fe_vnet_hdr_len = vnet_hdr_len;

	ret = be->set_cap(be, features, vnet_hdr_len);
	if (ret != 0) {
		be->fe_vnet_hdr_len = old_hdr_len;
		return (ret);
	}
	assert(be->be_vnet_hdr_len == 0 ||
	       be->be_vnet_hdr_len == be->fe_vnet_hdr_len);

	return (ret);
}

ssize_t
netbe_send(struct net_backend *be, const struct iovec *iov, int iovcnt)
{

	return (be->send(be, iov, iovcnt));
}

/*
 * Frontends with a bounded TX batch can defer an expensive backend sync.
 * The packet contents have been consumed when this function returns.
 */
ssize_t
netbe_send_deferred(struct net_backend *be, const struct iovec *iov,
    int iovcnt)
{
	if (be->send_deferred != NULL)
		return (be->send_deferred(be, iov, iovcnt));
	return (be->send(be, iov, iovcnt));
}

int
netbe_tx_flush(struct net_backend *be)
{
	if (be != NULL && be->tx_flush != NULL)
		return (be->tx_flush(be));
	return (0);
}

ssize_t
netbe_peek_recvlen(struct net_backend *be)
{

	return (be->peek_recvlen(be));
}

ssize_t
netbe_peek_prefix(struct net_backend *be, void *buf, size_t len)
{
	if (be->peek_prefix == NULL) {
		errno = EOPNOTSUPP;
		return (-1);
	}
	return (be->peek_prefix(be, buf, len));
}

/*
 * Try to read a packet from the backend, without blocking.
 * If no packets are available, return 0. In case of success, return
 * the length of the packet just read. Return -1 in case of errors.
 */
ssize_t
netbe_recv(struct net_backend *be, const struct iovec *iov, int iovcnt)
{

	return (be->recv(be, iov, iovcnt));
}

/*
 * Read a packet from the backend and discard it.
 * Returns the size of the discarded packet or zero if no packet was available.
 * A negative error code is returned in case of read error.
 */
ssize_t
netbe_rx_discard(struct net_backend *be)
{
	/* RX may run in a device worker as well as the event loop. */
	uint8_t dummybuf[65536 + 64 + VNET_HDR_LEN];
	struct iovec iov;

	iov.iov_base = dummybuf;
	iov.iov_len = sizeof(dummybuf);

	return netbe_recv(be, &iov, 1);
}

void
netbe_rx_disable(struct net_backend *be)
{

	return be->recv_disable(be);
}

void
netbe_rx_enable(struct net_backend *be)
{

	return be->recv_enable(be);
}

size_t
netbe_get_vnet_hdr_len(struct net_backend *be)
{

	return (be->be_vnet_hdr_len);
}
