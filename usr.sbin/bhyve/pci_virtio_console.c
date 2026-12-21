/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2016 iXsystems Inc.
 * All rights reserved.
 *
 * This software was developed by Jakub Klama <jceel@FreeBSD.org>
 * under sponsorship from iXsystems Inc.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions
 * are met:
 * 1. Redistributions of source code must retain the above copyright
 *    notice, this list of conditions and the following disclaimer
 *    in this position and unchanged.
 * 2. Redistributions in binary form must reproduce the above copyright
 *    notice, this list of conditions and the following disclaimer in the
 *    documentation and/or other materials provided with the distribution.
 *
 * THIS SOFTWARE IS PROVIDED BY THE AUTHOR AND CONTRIBUTORS ``AS IS'' AND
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
#include <sys/linker_set.h>
#include <sys/uio.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>

#ifndef WITHOUT_CAPSICUM
#include <capsicum_helpers.h>
#endif
#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdbool.h>
#include <string.h>
#include <unistd.h>
#include <assert.h>
#include <pthread.h>
#include <libgen.h>
#include <sysexits.h>

#include "bhyverun.h"
#include "config.h"
#include "debug.h"
#include "pci_emul.h"
#include "pci_virtio_console.h"
#include "virtio.h"
#include "mevent.h"
#include "iov.h"

#define	VTCON_RINGSZ	64
#define	VTCON_MAXPORTS	16
#define	VTCON_MAXQ	(VTCON_MAXPORTS * 2 + 2)
#define	VTCON_MAXSEGS	64
#define	VTCON_MAXNAME	255
#define	VTCON_CTRL_QUEUE	128
#define	VTCON_MAX_PENDING	(1024 * 1024)

#define	VTCON_DEVICE_READY	0
#define	VTCON_DEVICE_ADD	1
#define	VTCON_DEVICE_REMOVE	2
#define	VTCON_PORT_READY	3
#define	VTCON_CONSOLE_PORT	4
#define	VTCON_CONSOLE_RESIZE	5
#define	VTCON_PORT_OPEN		6
#define	VTCON_PORT_NAME		7

#define	VTCON_F_SIZE		(1 << 0)
#define	VTCON_F_MULTIPORT	(1 << 1)
#define	VTCON_F_EMERG_WRITE	(1 << 2)
#define	VTCON_S_HOSTCAPS	\
    (VTCON_F_SIZE | VTCON_F_MULTIPORT)

struct pci_vtcon_cleanup {
	struct pci_vtcon_cleanup *next;
	char *path;
	int dirfd;
	int pathfd;
};

static int pci_vtcon_cleanup_fd = -1;
static struct pci_vtcon_cleanup *pci_vtcon_cleanup_paths;

void
pci_vtcon_set_cleanup_fd(int fd)
{
	if (pci_vtcon_cleanup_fd != -1)
		close(pci_vtcon_cleanup_fd);
	pci_vtcon_cleanup_fd = fd;
}

int
pci_vtcon_monitor_collect(int fd)
{
	struct pci_vtcon_cleanup *entry;
	nvlist_t *nvl;
	int error;

	error = 0;
	while ((nvl = nvlist_recv(fd, 0)) != NULL) {
		if (!nvlist_exists_string(nvl, "path") ||
		    !nvlist_exists_descriptor(nvl, "dirfd") ||
		    !nvlist_exists_descriptor(nvl, "pathfd")) {
			nvlist_destroy(nvl);
			error = EINVAL;
			break;
		}
		entry = calloc(1, sizeof(*entry));
		if (entry == NULL) {
			nvlist_destroy(nvl);
			error = ENOMEM;
			break;
		}
		entry->path = nvlist_take_string(nvl, "path");
		entry->dirfd = nvlist_take_descriptor(nvl, "dirfd");
		entry->pathfd = nvlist_take_descriptor(nvl, "pathfd");
		entry->next = pci_vtcon_cleanup_paths;
		pci_vtcon_cleanup_paths = entry;
		nvlist_destroy(nvl);
	}
	if (error == 0 && errno != ENOTCONN)
		error = errno;
	close(fd);
	return (error);
}

void
pci_vtcon_monitor_cleanup(void)
{
	struct pci_vtcon_cleanup *entry;

	while ((entry = pci_vtcon_cleanup_paths) != NULL) {
		pci_vtcon_cleanup_paths = entry->next;
		if (funlinkat(entry->dirfd, entry->path, entry->pathfd, 0) == -1 &&
		    errno != ENOENT && errno != EDEADLK)
			warn("bhyve: unlink %s", entry->path);
		close(entry->pathfd);
		close(entry->dirfd);
		free(entry->path);
		free(entry);
	}
}

int
pci_vtcon_register_cleanup(int dirfd, const char *path)
{
	nvlist_t *nvl;
	int error, pathfd;

	if (pci_vtcon_cleanup_fd == -1)
		return (0);

	pathfd = openat(dirfd, path, O_PATH | O_NOFOLLOW | O_CLOEXEC);
	if (pathfd == -1)
		return (-1);
	nvl = nvlist_create(0);
	if (nvl == NULL) {
		error = errno;
		goto out;
	}
	nvlist_add_string(nvl, "path", path);
	nvlist_add_descriptor(nvl, "dirfd", dirfd);
	nvlist_add_descriptor(nvl, "pathfd", pathfd);
	error = nvlist_send(pci_vtcon_cleanup_fd, nvl) == -1 ? errno : 0;
out:
	if (error != 0)
		(void)funlinkat(dirfd, path, pathfd, 0);
	nvlist_destroy(nvl);
	close(pathfd);
	errno = error;
	return (error == 0 ? 0 : -1);
}

static int pci_vtcon_debug;
#define DPRINTF(params) if (pci_vtcon_debug) PRINTLN params
#define WPRINTF(params) PRINTLN params

struct pci_vtcon_softc;
struct pci_vtcon_port;
struct pci_vtcon_config;
typedef void (pci_vtcon_cb_t)(struct pci_vtcon_port *, void *, struct iovec *,
    int);

struct pci_vtcon_port {
	struct pci_vtcon_softc * vsp_sc;
	int                      vsp_id;
	const char *             vsp_name;
	bool                     vsp_enabled;
	bool                     vsp_console;
	bool                     vsp_guest_ready;
	bool                     vsp_guest_open;
	bool                     vsp_open;
	int                      vsp_rxq;
	int                      vsp_txq;
	void *                   vsp_arg;
	pci_vtcon_cb_t *         vsp_cb;
};

struct pci_vtcon_sock {
	struct pci_vtcon_port *  vss_port;
	struct mevent *          vss_server_evp;
	struct mevent *          vss_conn_evp;
	struct mevent *          vss_write_evp;
	uint8_t *                vss_txbuf;
	size_t                   vss_txlen;
	size_t                   vss_txoffset;
	int                      vss_server_fd;
	int                      vss_conn_fd;
	int                      vss_write_fd;
};

struct pci_vtcon_control {
	uint32_t id;
	uint16_t event;
	uint16_t value;
} __attribute__((packed));

struct pci_vtcon_message {
	size_t length;
	uint8_t data[sizeof(struct pci_vtcon_control) + VTCON_MAXNAME];
};

struct pci_vtcon_softc {
	struct virtio_softc      vsc_vs;
	struct virtio_consts     vsc_consts;
	struct vqueue_info       vsc_queues[VTCON_MAXQ];
	pthread_mutex_t          vsc_mtx;
	uint64_t                 vsc_features;
	bool                     vsc_ready;
	struct pci_vtcon_message vsc_messages[VTCON_CTRL_QUEUE];
	unsigned int             vsc_msghead, vsc_msgcount;
	struct pci_vtcon_port    vsc_control_port;
	struct pci_vtcon_port    vsc_ports[VTCON_MAXPORTS];
	struct pci_vtcon_config *vsc_config;
};

struct pci_vtcon_config {
	uint16_t cols;
	uint16_t rows;
	uint32_t max_nr_ports;
	uint32_t emerg_wr;
} __attribute__((packed));

struct pci_vtcon_console_resize {
	uint16_t cols;
	uint16_t rows;
} __attribute__((packed));

static void pci_vtcon_reset(void *);
static void pci_vtcon_notify_rx(void *, struct vqueue_info *);
static void pci_vtcon_notify_tx(void *, struct vqueue_info *);
static int pci_vtcon_cfgread(void *, int, int, uint32_t *);
static int pci_vtcon_cfgwrite(void *, int, int, uint32_t);
static void pci_vtcon_neg_features(void *, uint64_t);
static void pci_vtcon_sock_accept(int, enum ev_type,  void *);
static void pci_vtcon_sock_rx(int, enum ev_type, void *);
static void pci_vtcon_sock_write(int, enum ev_type, void *);
static void pci_vtcon_sock_close(struct pci_vtcon_sock *);
static void pci_vtcon_control_flush(struct pci_vtcon_softc *);
static void pci_vtcon_sock_tx(struct pci_vtcon_port *, void *, struct iovec *,
    int);
static void pci_vtcon_control_send(struct pci_vtcon_softc *,
    struct pci_vtcon_control *, const void *, size_t);
static void pci_vtcon_announce_port(struct pci_vtcon_port *);
static void pci_vtcon_open_port(struct pci_vtcon_port *, bool);

static const struct virtio_consts vtcon_vi_consts = {
	.vc_name =	"vtcon",
	.vc_nvq =	VTCON_MAXQ,
	.vc_cfgsize =	sizeof(struct pci_vtcon_config),
	.vc_reset =	pci_vtcon_reset,
	.vc_cfgread =	pci_vtcon_cfgread,
	.vc_cfgwrite =	pci_vtcon_cfgwrite,
	.vc_apply_features = pci_vtcon_neg_features,
	.vc_hv_caps =	VTCON_S_HOSTCAPS,
};

static void
pci_vtcon_reset(void *vsc)
{
	struct pci_vtcon_softc *sc;

	sc = vsc;

	DPRINTF(("vtcon: device reset requested!"));
	sc->vsc_ready = false;
	sc->vsc_features = 0;
	sc->vsc_msghead = sc->vsc_msgcount = 0;
	for (int i = 0; i < VTCON_MAXPORTS; i++) {
		struct pci_vtcon_port *port = &sc->vsc_ports[i];

		if (port->vsp_enabled) {
			port->vsp_guest_ready = false;
			port->vsp_guest_open = false;
			pci_vtcon_sock_close(port->vsp_arg);
		}
	}
	vi_reset_dev(&sc->vsc_vs);
}

static void
pci_vtcon_neg_features(void *vsc, uint64_t negotiated_features)
{
	struct pci_vtcon_softc *sc = vsc;

	sc->vsc_features = negotiated_features;
}

static int
pci_vtcon_cfgread(void *vsc, int offset, int size, uint32_t *retval)
{
	struct pci_vtcon_softc *sc = vsc;
	void *ptr;

	ptr = (uint8_t *)sc->vsc_config + offset;
	memcpy(retval, ptr, size);
	return (0);
}

static int
pci_vtcon_cfgwrite(void *vsc __unused, int offset __unused, int size __unused,
    uint32_t val __unused)
{
	return (0);
}

static inline struct pci_vtcon_port *
pci_vtcon_vq_to_port(struct pci_vtcon_softc *sc, struct vqueue_info *vq)
{
	uint16_t num = vq->vq_num;

	if (num == 0 || num == 1)
		return (&sc->vsc_ports[0]);

	if (num == 2 || num == 3)
		return (&sc->vsc_control_port);

	return (&sc->vsc_ports[(num / 2) - 1]);
}

static inline struct vqueue_info *
pci_vtcon_port_to_vq(struct pci_vtcon_port *port, bool tx_queue)
{
	int qnum;

	qnum = tx_queue ? port->vsp_txq : port->vsp_rxq;
	return (&port->vsp_sc->vsc_queues[qnum]);
}

static struct pci_vtcon_port *
pci_vtcon_port_add(struct pci_vtcon_softc *sc, int port_id, const char *name,
    pci_vtcon_cb_t *cb, void *arg)
{
	struct pci_vtcon_port *port;

	port = &sc->vsc_ports[port_id];
	if (port->vsp_enabled) {
		errno = EBUSY;
		return (NULL);
	}
	port->vsp_id = port_id;
	port->vsp_sc = sc;
	port->vsp_name = name;
	port->vsp_cb = cb;
	port->vsp_arg = arg;

	if (port->vsp_id == 0) {
		/* port0 */
		port->vsp_txq = 0;
		port->vsp_rxq = 1;
	} else {
		port->vsp_txq = (port_id + 1) * 2;
		port->vsp_rxq = port->vsp_txq + 1;
	}

	port->vsp_enabled = true;
	return (port);
}

static int
pci_vtcon_sock_add(struct pci_vtcon_softc *sc, const char *port_name,
    const nvlist_t *nvl)
{
	struct pci_vtcon_sock *sock = NULL;
	struct sockaddr_un sun = {0};
	const char *name, *path, *mode;
	char *cp, *pathcopy;
	long port;
	int s = -1, fd = -1, pathfd = -1, error = 0;
#ifndef WITHOUT_CAPSICUM
	cap_rights_t rights;
#endif

	port = strtol(port_name, &cp, 0);
	if (*port_name == '\0' || *cp != '\0' || port < 0 ||
	    port >= VTCON_MAXPORTS) {
		EPRINTLN("vtcon: Invalid port %s", port_name);
		error = -1;
		goto out;
	}

	path = get_config_value_node(nvl, "path");
	if (path == NULL) {
		EPRINTLN("vtcon: required path missing for port %ld", port);
		error = -1;
		goto out;
	}
	name = get_config_value_node(nvl, "name");
	if (name == NULL || *name == '\0' || strlen(name) > VTCON_MAXNAME) {
		EPRINTLN("vtcon: invalid name for port %ld", port);
		return (-1);
	}
	mode = get_config_value_node(nvl, "mode");
	if (mode != NULL && strcmp(mode, "0600") != 0 && strcmp(mode, "0660") != 0) {
		EPRINTLN("vtcon: mode for port %ld must be 0600 or 0660", port);
		return (-1);
	}

	sock = calloc(1, sizeof(struct pci_vtcon_sock));
	if (sock == NULL) {
		error = -1;
		goto out;
	}

	s = socket(AF_UNIX, SOCK_STREAM, 0);
	if (s < 0) {
		error = -1;
		goto out;
	}

	if (setsockopt(s, SOL_SOCKET, SO_NOSIGPIPE, &(int){1},
	    sizeof(int)) != 0) {
		error = -1;
		goto out;
	}

	pathcopy = strdup(path);
	if (pathcopy == NULL) {
		error = -1;
		goto out;
	}

	fd = open(dirname(pathcopy), O_RDONLY | O_DIRECTORY);
	if (fd < 0) {
		free(pathcopy);
		error = -1;
		goto out;
	}

	sun.sun_family = AF_UNIX;
	sun.sun_len = sizeof(struct sockaddr_un);
	strcpy(pathcopy, path);
	if (strlcpy(sun.sun_path, basename(pathcopy), sizeof(sun.sun_path)) >=
	    sizeof(sun.sun_path)) {
		free(pathcopy);
		EPRINTLN("vtcon: socket path too long");
		error = -1;
		goto out;
	}
	free(pathcopy);

	if (bindat(fd, s, (struct sockaddr *)&sun, sun.sun_len) < 0) {
		error = -1;
		goto out;
	}
	if (mode != NULL) {
		pathfd = openat(fd, sun.sun_path, O_PATH | O_NOFOLLOW | O_CLOEXEC);
		if (pathfd < 0 || fchmodat(pathfd, "", strtol(mode, NULL, 8), AT_EMPTY_PATH) < 0) {
			if (pathfd >= 0)
				(void)funlinkat(fd, sun.sun_path, pathfd, 0);
			error = -1;
			goto out;
		}
	}

	if (pci_vtcon_register_cleanup(fd, sun.sun_path) < 0) {
		error = -1;
		goto out;
	}

	if (fcntl(s, F_SETFL, O_NONBLOCK) < 0) {
		error = -1;
		goto out;
	}

	if (listen(s, 1) < 0) {
		error = -1;
		goto out;
	}

#ifndef WITHOUT_CAPSICUM
	cap_rights_init(&rights, CAP_ACCEPT, CAP_EVENT, CAP_READ, CAP_WRITE);
	if (caph_rights_limit(s, &rights) == -1)
		errx(EX_OSERR, "Unable to apply rights for sandbox");
#endif

	sock->vss_port = pci_vtcon_port_add(sc, port, name, pci_vtcon_sock_tx, sock);
	if (sock->vss_port == NULL) {
		error = -1;
		goto out;
	}

	sock->vss_conn_fd = -1;
	sock->vss_server_fd = s;
	sock->vss_server_evp = mevent_add(s, EVF_READ, pci_vtcon_sock_accept,
	    sock);

	if (sock->vss_server_evp == NULL) {
		error = -1;
		goto out;
	}

out:
	if (pathfd != -1)
		close(pathfd);
	if (fd != -1)
		close(fd);

	if (error != 0) {
		if (s != -1)
			close(s);
		free(sock);
	}

	return (error);
}

/* All connection and queue state is serialized by the virtio lock. */
static void
pci_vtcon_sock_close(struct pci_vtcon_sock *sock)
{
	if (sock->vss_conn_fd < 0)
		return;
	mevent_delete_close(sock->vss_write_evp);
	mevent_delete_close(sock->vss_conn_evp);
	sock->vss_conn_fd = sock->vss_write_fd = -1;
	sock->vss_conn_evp = sock->vss_write_evp = NULL;
	free(sock->vss_txbuf);
	sock->vss_txbuf = NULL;
	sock->vss_txoffset = sock->vss_txlen = 0;
	pci_vtcon_open_port(sock->vss_port, false);
}

/*
 * A timed-out client can close while the data queue is starved and its read
 * event is disabled. Retire that connection before accepting a new peer.
 */
static bool
pci_vtcon_peer_gone(int fd)
{
	struct pollfd pfd = { .fd = fd, .events = POLLIN };
	char byte;
	ssize_t len;

	if (poll(&pfd, 1, 0) > 0 &&
	    (pfd.revents & (POLLHUP | POLLERR | POLLNVAL)) != 0)
		return (true);
	len = recv(fd, &byte, sizeof(byte), MSG_PEEK | MSG_DONTWAIT);
	return (len == 0 || (len < 0 && errno != EAGAIN && errno != EINTR));
}

static void
pci_vtcon_sock_accept(int fd __unused, enum ev_type t __unused, void *arg)
{
	struct pci_vtcon_sock *sock = arg;
	struct pci_vtcon_softc *sc = sock->vss_port->vsp_sc;
	int s, writefd;

	pthread_mutex_lock(&sc->vsc_mtx);
	s = accept4(sock->vss_server_fd, NULL, NULL,
	    SOCK_NONBLOCK | SOCK_CLOEXEC);
	if (s < 0)
		goto done;
	if (sock->vss_conn_fd >= 0) {
		if (!pci_vtcon_peer_gone(sock->vss_conn_fd)) {
			close(s);
			goto done;
		}
		pci_vtcon_sock_close(sock);
	}

	/* Separate descriptors let the event loop retire both filters safely. */
	writefd = dup(s);
	if (writefd < 0) {
		close(s);
		goto done;
	}
	(void)fcntl(writefd, F_SETFD, FD_CLOEXEC);
	sock->vss_conn_evp = mevent_add(s, EVF_READ, pci_vtcon_sock_rx, sock);
	if (sock->vss_conn_evp == NULL) {
		close(writefd);
		close(s);
		goto done;
	}
	sock->vss_write_evp = mevent_add_disabled(writefd, EVF_WRITE,
	    pci_vtcon_sock_write, sock);
	if (sock->vss_write_evp == NULL) {
		close(writefd);
		mevent_delete_close(sock->vss_conn_evp);
		sock->vss_conn_evp = NULL;
		goto done;
	}
	sock->vss_conn_fd = s;
	sock->vss_write_fd = writefd;
	pci_vtcon_open_port(sock->vss_port, true);
done:
	pthread_mutex_unlock(&sc->vsc_mtx);
}

static bool
pci_vtcon_rx_ready(struct pci_vtcon_port *port)
{
	struct pci_vtcon_softc *sc = port->vsp_sc;

	return (vi_driver_ready(&sc->vsc_vs) &&
	    ((sc->vsc_features & VTCON_F_MULTIPORT) == 0 ||
	    port->vsp_guest_open));
}

static void
pci_vtcon_sock_rx(int fd, enum ev_type t __unused, void *arg)
{
	struct pci_vtcon_sock *sock = arg;
	struct pci_vtcon_port *port = sock->vss_port;
	struct pci_vtcon_softc *sc = port->vsp_sc;
	struct vqueue_info *vq = pci_vtcon_port_to_vq(port, true);
	struct vi_req req;
	struct iovec iov[VTCON_MAXSEGS];
	char byte;
	ssize_t len;
	int n, error;
	unsigned int batch;

	pthread_mutex_lock(&sc->vsc_mtx);
	if (fd != sock->vss_conn_fd)
		goto done;
	for (batch = 0; batch < VTCON_RINGSZ && pci_vtcon_rx_ready(port) &&
	    vq_has_descs(vq); batch++) {
		n = vq_getchain(vq, iov, nitems(iov), &req);
		if (n <= 0 || n > VTCON_MAXSEGS || req.writable != n ||
		    req.readable != 0 || count_iov(iov, n) == 0) {
			vi_needs_reset(&sc->vsc_vs);
			goto disconnect;
		}
		do {
			len = readv(fd, iov, n);
		} while (len < 0 && errno == EINTR);
		if (len <= 0) {
			error = errno;
			vq_retchains(vq, 1);
			vq_endchains(vq, 0);
			if (len < 0 && error == EAGAIN)
				goto done;
			goto disconnect;
		}
		vq_relchain(vq, req.idx, len);
	}
	if (vq_ring_ready(vq))
		vq_endchains(vq, 1);

	/* Retain bytes in the socket until the driver supplies buffers.
	 * Still detect an idle peer closing before the guest is ready. */
	do {
		len = recv(fd, &byte, sizeof(byte), MSG_PEEK);
	} while (len < 0 && errno == EINTR);
	if (len == 0 || (len < 0 && errno != EAGAIN))
		goto disconnect;
	if (len > 0)
		mevent_disable(sock->vss_conn_evp);
	if (pci_vtcon_rx_ready(port) && vq_ring_ready(vq)) {
		vq_kick_enable(vq);
		if (vq_has_descs(vq))
			mevent_enable(sock->vss_conn_evp);
	}
	goto done;

disconnect:
	pci_vtcon_sock_close(sock);
done:
	pthread_mutex_unlock(&sc->vsc_mtx);
}

/* Drain a bounded host-side queue without blocking a vCPU on socket I/O. */
static void
pci_vtcon_sock_flush(struct pci_vtcon_sock *sock)
{
	ssize_t len;

	while (sock->vss_txoffset < sock->vss_txlen) {
		do {
			len = send(sock->vss_conn_fd,
			    sock->vss_txbuf + sock->vss_txoffset,
			    sock->vss_txlen - sock->vss_txoffset, MSG_NOSIGNAL);
		} while (len < 0 && errno == EINTR);
		if (len < 0 && errno == EAGAIN) {
			mevent_enable(sock->vss_write_evp);
			return;
		}
		if (len <= 0) {
			pci_vtcon_sock_close(sock);
			return;
		}
		sock->vss_txoffset += len;
	}
	sock->vss_txoffset = sock->vss_txlen = 0;
	mevent_disable(sock->vss_write_evp);
}

static void
pci_vtcon_sock_write(int fd, enum ev_type t __unused, void *arg)
{
	struct pci_vtcon_sock *sock = arg;
	struct pci_vtcon_softc *sc = sock->vss_port->vsp_sc;

	pthread_mutex_lock(&sc->vsc_mtx);
	if (fd == sock->vss_write_fd)
		pci_vtcon_sock_flush(sock);
	pthread_mutex_unlock(&sc->vsc_mtx);
}

static void
pci_vtcon_sock_tx(struct pci_vtcon_port *port __unused, void *arg,
    struct iovec *iov, int niov)
{
	struct pci_vtcon_sock *sock = arg;
	size_t len, pending;

	if (sock->vss_conn_fd < 0)
		return;

	len = count_iov(iov, niov);
	if (len == 0)
		return;
	pending = sock->vss_txlen - sock->vss_txoffset;
	if (len > VTCON_MAX_PENDING - pending) {
		/* Fail the connection explicitly if the peer cannot keep up. */
		pci_vtcon_sock_close(sock);
		return;
	}
	if (sock->vss_txbuf == NULL) {
		sock->vss_txbuf = malloc(VTCON_MAX_PENDING);
		if (sock->vss_txbuf == NULL) {
			pci_vtcon_sock_close(sock);
			return;
		}
	}
	if (pending != 0 && sock->vss_txoffset != 0)
		memmove(sock->vss_txbuf, sock->vss_txbuf + sock->vss_txoffset,
		    pending);
	sock->vss_txoffset = 0;
	sock->vss_txlen = pending;
	for (int i = 0; i < niov; i++) {
		memcpy(sock->vss_txbuf + sock->vss_txlen, iov[i].iov_base,
		    iov[i].iov_len);
		sock->vss_txlen += iov[i].iov_len;
	}
	pci_vtcon_sock_flush(sock);
}

static void
pci_vtcon_control_tx(struct pci_vtcon_port *port, void *arg __unused,
    struct iovec *iov, int niov)
{
	struct pci_vtcon_softc *sc;
	struct pci_vtcon_port *tmp;
	struct pci_vtcon_control resp, event, *ctrl = &event;
	struct pci_vtcon_sock *sock;
	size_t copied, len;
	int i;

	sc = port->vsp_sc;
	if (count_iov(iov, niov) < sizeof(event)) {
		vi_needs_reset(&sc->vsc_vs);
		return;
	}
	copied = 0;
	for (i = 0; i < niov && copied < sizeof(event); i++) {
		len = MIN(iov[i].iov_len, sizeof(event) - copied);
		memcpy((uint8_t *)&event + copied, iov[i].iov_base, len);
		copied += len;
	}

	switch (ctrl->event) {
	case VTCON_DEVICE_READY:
		if (ctrl->value != 1)
			break;
		sc->vsc_ready = true;
		/* set port ready events for registered ports */
		for (i = 0; i < VTCON_MAXPORTS; i++) {
			tmp = &sc->vsc_ports[i];
			if (tmp->vsp_enabled)
				pci_vtcon_announce_port(tmp);
		}
		break;

	case VTCON_PORT_READY:
		if (ctrl->id >= VTCON_MAXPORTS) {
			WPRINTF(("VTCON_PORT_READY event for unknown port %d",
			    ctrl->id));
			return;
		}
		tmp = &sc->vsc_ports[ctrl->id];
		if (!tmp->vsp_enabled) {
			WPRINTF(("VTCON_PORT_READY event for unknown port %d",
			    ctrl->id));
			return;
		}

		tmp->vsp_guest_ready = ctrl->value == 1;
		if (!tmp->vsp_guest_ready) {
			tmp->vsp_guest_open = false;
			pci_vtcon_sock_close(tmp->vsp_arg);
			break;
		}
		resp.id = ctrl->id;
		resp.event = VTCON_PORT_NAME;
		resp.value = 1;
		pci_vtcon_control_send(sc, &resp, tmp->vsp_name,
		    strlen(tmp->vsp_name));
		pci_vtcon_open_port(tmp, tmp->vsp_open);

		if (tmp->vsp_console) {
			resp.event = VTCON_CONSOLE_PORT;
			resp.id = ctrl->id;
			resp.value = 1;
			pci_vtcon_control_send(sc, &resp, NULL, 0);
		}
		break;

	case VTCON_PORT_OPEN:
		if (ctrl->id >= VTCON_MAXPORTS)
			break;
		tmp = &sc->vsc_ports[ctrl->id];
		if (!tmp->vsp_enabled)
			break;
		tmp->vsp_guest_open = ctrl->value != 0;
		sock = tmp->vsp_arg;
		if (sock->vss_conn_fd >= 0) {
			if (tmp->vsp_guest_open)
				mevent_enable(sock->vss_conn_evp);
			else
				pci_vtcon_sock_close(sock);
		}
		break;
	}
}

static void
pci_vtcon_announce_port(struct pci_vtcon_port *port)
{
	struct pci_vtcon_control event;

	event.id = port->vsp_id;
	event.event = VTCON_DEVICE_ADD;
	event.value = 1;
	pci_vtcon_control_send(port->vsp_sc, &event, NULL, 0);
}

static void
pci_vtcon_open_port(struct pci_vtcon_port *port, bool open)
{
	struct pci_vtcon_control event;

	port->vsp_open = open;
	if (!port->vsp_sc->vsc_ready || !port->vsp_guest_ready ||
	    !vi_driver_ready(&port->vsp_sc->vsc_vs))
		return;

	event.id = port->vsp_id;
	event.event = VTCON_PORT_OPEN;
	event.value = (int)open;
	pci_vtcon_control_send(port->vsp_sc, &event, NULL, 0);
}

static void
pci_vtcon_control_flush(struct pci_vtcon_softc *sc)
{
	struct vqueue_info *vq = pci_vtcon_port_to_vq(&sc->vsc_control_port,
	    true);
	struct pci_vtcon_message *msg;
	struct vi_req req;
	struct iovec iov[VTCON_MAXSEGS];
	int n;

	if (!vi_driver_ready(&sc->vsc_vs))
		return;
	while (sc->vsc_msgcount > 0 && vq_has_descs(vq)) {
		msg = &sc->vsc_messages[sc->vsc_msghead];
		n = vq_getchain(vq, iov, nitems(iov), &req);
		if (n <= 0 || n > VTCON_MAXSEGS || req.writable != n ||
		    req.readable != 0 || count_iov(iov, n) < msg->length) {
			vi_needs_reset(&sc->vsc_vs);
			return;
		}
		buf_to_iov(msg->data, msg->length, iov, n);
		vq_relchain(vq, req.idx, msg->length);
		sc->vsc_msghead = (sc->vsc_msghead + 1) % VTCON_CTRL_QUEUE;
		sc->vsc_msgcount--;
	}
	if (vq_ring_ready(vq))
		vq_endchains(vq, !vq_has_descs(vq));
}

static void
pci_vtcon_control_send(struct pci_vtcon_softc *sc,
    struct pci_vtcon_control *ctrl, const void *payload, size_t len)
{
	struct pci_vtcon_message *msg;

	if (len > VTCON_MAXNAME || sc->vsc_msgcount == VTCON_CTRL_QUEUE) {
		vi_needs_reset(&sc->vsc_vs);
		return;
	}
	msg = &sc->vsc_messages[(sc->vsc_msghead + sc->vsc_msgcount) %
	    VTCON_CTRL_QUEUE];
	memcpy(msg->data, ctrl, sizeof(*ctrl));
	if (len != 0)
		memcpy(msg->data + sizeof(*ctrl), payload, len);
	msg->length = sizeof(*ctrl) + len;
	sc->vsc_msgcount++;
	pci_vtcon_control_flush(sc);
}

static void
pci_vtcon_notify_tx(void *vsc, struct vqueue_info *vq)
{
	struct pci_vtcon_softc *sc = vsc;
	struct pci_vtcon_port *port = pci_vtcon_vq_to_port(sc, vq);
	struct iovec iov[VTCON_MAXSEGS];
	struct vi_req req;
	int n;

	while (vq_has_descs(vq)) {
		n = vq_getchain(vq, iov, nitems(iov), &req);
		if (n <= 0 || n > VTCON_MAXSEGS || req.readable != n ||
		    req.writable != 0 || !port->vsp_enabled) {
			vi_needs_reset(&sc->vsc_vs);
			return;
		}
		port->vsp_cb(port, port->vsp_arg, iov, n);
		vq_relchain(vq, req.idx, 0);
		if ((sc->vsc_vs.vs_status & VIRTIO_CONFIG_S_NEEDS_RESET) != 0)
			break;
	}
	vq_endchains(vq, 1);
}

static void
pci_vtcon_notify_rx(void *vsc, struct vqueue_info *vq)
{
	struct pci_vtcon_softc *sc = vsc;
	struct pci_vtcon_port *port = pci_vtcon_vq_to_port(sc, vq);
	struct pci_vtcon_sock *sock;

	if (!port->vsp_enabled)
		return;
	if (port == &sc->vsc_control_port) {
		pci_vtcon_control_flush(sc);
		return;
	}
	sock = port->vsp_arg;
	if (sock->vss_conn_fd >= 0)
		mevent_enable(sock->vss_conn_evp);
}

/*
 * Each console device has a "port" node which contains nodes for
 * each port.  Ports are numbered starting at 0.
 */
static int
pci_vtcon_legacy_config_port(nvlist_t *nvl, int port, char *opt)
{
	char *name, *path;
	char node_name[sizeof("XX")];
	nvlist_t *port_nvl;

	name = strsep(&opt, "=");
	path = opt;
	if (path == NULL) {
		EPRINTLN("vtcon: port %s requires a path", name);
		return (-1);
	}
	if (port >= VTCON_MAXPORTS) {
		EPRINTLN("vtcon: too many ports");
		return (-1);
	}
	snprintf(node_name, sizeof(node_name), "%d", port);
	port_nvl = create_relative_config_node(nvl, node_name);
	set_config_value_node(port_nvl, "name", name);
	set_config_value_node(port_nvl, "path", path);
	return (0);
}

static int
pci_vtcon_legacy_config(nvlist_t *nvl, const char *opts)
{
	char *opt, *str, *tofree;
	nvlist_t *ports_nvl;
	int error, port;

	ports_nvl = create_relative_config_node(nvl, "port");
	tofree = str = strdup(opts);
	error = 0;
	port = 0;
	while ((opt = strsep(&str, ",")) != NULL) {
		if (strncmp(opt, "modern=", 7) == 0) {
			set_config_value_node(nvl, "modern", opt + 7);
			continue;
		}
		error = pci_vtcon_legacy_config_port(ports_nvl, port, opt);
		if (error)
			break;
		port++;
	}
	free(tofree);
	return (error);
}

static int
pci_vtcon_init(struct pci_devinst *pi, nvlist_t *nvl)
{
	struct pci_vtcon_softc *sc;
	nvlist_t *ports_nvl;
	bool modern;
	int i;

	sc = calloc(1, sizeof(struct pci_vtcon_softc));
	if (sc == NULL)
		return (1);
	sc->vsc_config = calloc(1, sizeof(struct pci_vtcon_config));
	if (sc->vsc_config == NULL) {
		free(sc);
		return (1);
	}
	modern = get_config_bool_node_default(nvl, "modern", false);
	sc->vsc_consts = vtcon_vi_consts;
	if (modern)
		sc->vsc_consts.vc_hv_caps |= VIRTIO_F_VERSION_1;
	sc->vsc_config->max_nr_ports = VTCON_MAXPORTS;
	sc->vsc_config->cols = 80;
	sc->vsc_config->rows = 25;

	pthread_mutex_init(&sc->vsc_mtx, NULL);

	vi_softc_linkup(&sc->vsc_vs, &sc->vsc_consts, sc, pi, sc->vsc_queues);
	sc->vsc_vs.vs_mtx = &sc->vsc_mtx;

	for (i = 0; i < VTCON_MAXQ; i++) {
		sc->vsc_queues[i].vq_qsize = VTCON_RINGSZ;
		sc->vsc_queues[i].vq_notify = i % 2 == 0
		    ? pci_vtcon_notify_rx
		    : pci_vtcon_notify_tx;
	}

	/* initialize config space */
	pci_set_cfgdata16(pi, PCIR_DEVICE,
	    modern ? VIRTIO_DEV_CONSOLE_MODERN : VIRTIO_DEV_CONSOLE);
	pci_set_cfgdata16(pi, PCIR_VENDOR, VIRTIO_VENDOR);
	pci_set_cfgdata8(pi, PCIR_CLASS, PCIC_SIMPLECOMM);
	pci_set_cfgdata16(pi, PCIR_SUBDEV_0,
	    modern ? VIRTIO_DEV_CONSOLE_MODERN : VIRTIO_ID_CONSOLE);
	if (modern)
		pci_set_cfgdata8(pi, PCIR_REVID, 1);
	pci_set_cfgdata16(pi, PCIR_SUBVEND_0, VIRTIO_VENDOR);

	if (vi_intr_init(&sc->vsc_vs, 1, fbsdrun_virtio_msix()))
		return (1);
	if (modern) {
		if (vi_set_modern_bar(&sc->vsc_vs, 0) != 0)
			return (1);
	} else
		vi_set_io_bar(&sc->vsc_vs, 0);

	/* create control port */
	sc->vsc_control_port.vsp_sc = sc;
	sc->vsc_control_port.vsp_txq = 2;
	sc->vsc_control_port.vsp_rxq = 3;
	sc->vsc_control_port.vsp_cb = pci_vtcon_control_tx;
	sc->vsc_control_port.vsp_enabled = true;

	ports_nvl = find_relative_config_node(nvl, "port");
	if (ports_nvl != NULL) {
		const char *name;
		void *cookie;
		int type;

		cookie = NULL;
		while ((name = nvlist_next(ports_nvl, &type, &cookie)) !=
		    NULL) {
			if (type != NV_TYPE_NVLIST)
				continue;

			if (pci_vtcon_sock_add(sc, name,
			    nvlist_get_nvlist(ports_nvl, name)) < 0) {
				EPRINTLN("cannot create port %s: %s",
				    name, strerror(errno));
				return (1);
			}
		}
	}

	return (0);
}

static const struct pci_devemu pci_de_vcon = {
	.pe_emu =	"virtio-console",
	.pe_init =	pci_vtcon_init,
	.pe_cfgread =	vi_pci_modern_cfgread,
	.pe_cfgwrite =	vi_pci_modern_cfgwrite,
	.pe_barwrite =	vi_pci_write,
	.pe_barread =	vi_pci_read,
	.pe_legacy_config = pci_vtcon_legacy_config,
};
PCI_EMUL_SET(pci_de_vcon);
