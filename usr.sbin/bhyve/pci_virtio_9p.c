/*-
 * Copyright (c) 2015 iXsystems Inc.
 * Copyright (c) 2017-2018 Jakub Klama <jceel@FreeBSD.org>
 * All rights reserved.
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

/*
 * VirtIO filesystem passthrough using 9p protocol.
 */

#include <sys/param.h>
#include <sys/linker_set.h>
#include <sys/uio.h>
#include <sys/capsicum.h>

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <assert.h>
#include <pthread.h>
#include <pthread_np.h>

#include <lib9p.h>
#include <backend/fs.h>

#include "bhyverun.h"
#include "config.h"
#include "debug.h"
#include "pci_emul.h"
#include "virtio.h"

#define	VT9P_MAX_IOV	128
#define VT9P_RINGSZ	256
#define	VT9P_MAXTAGSZ	256
#define	VT9P_CONFIGSPACESZ	(VT9P_MAXTAGSZ + sizeof(uint16_t))

static int pci_vt9p_debug;
#define DPRINTF(params) if (pci_vt9p_debug) printf params
#define WPRINTF(params) printf params

/*
 * Per-device softc
 */
struct pci_vt9p_softc {
	struct virtio_softc      vsc_vs;
	struct vqueue_info       vsc_vq;
	pthread_mutex_t          vsc_mtx;
	uint64_t                 vsc_cfg;
	uint64_t                 vsc_features;
	char *                   vsc_rootpath;
	struct pci_vt9p_config * vsc_config;
	struct l9p_backend *     vsc_fs_backend;
	struct l9p_server *      vsc_server;
	struct l9p_connection *  vsc_conn;
	bool                     vsc_broken;
};

struct pci_vt9p_request {
	struct pci_vt9p_softc *	vsr_sc;
	size_t			vsr_niov;
	size_t			vsr_respidx;
	size_t			vsr_iolen;
	uint16_t		vsr_idx;
	struct iovec		vsr_iov[];
};

struct pci_vt9p_config {
	uint16_t tag_len;
	char tag[0];
} __attribute__((packed));

static int pci_vt9p_get_buffer(struct l9p_request *, struct iovec *, size_t *,
    void *);
static int pci_vt9p_send(struct l9p_request *, const struct iovec *,
    const size_t, const size_t, void *);
static void pci_vt9p_drop(struct l9p_request *, const struct iovec *, size_t,
    void *);
static void pci_vt9p_reset(void *);
static void pci_vt9p_notify(void *, struct vqueue_info *);
static int pci_vt9p_cfgread(void *, int, int, uint32_t *);
static void pci_vt9p_neg_features(void *, uint64_t);

static struct virtio_consts vt9p_vi_consts = {
	.vc_name =	"vt9p",
	.vc_nvq =	1,
	.vc_cfgsize =	VT9P_CONFIGSPACESZ,
	.vc_reset =	pci_vt9p_reset,
	.vc_qnotify =	pci_vt9p_notify,
	.vc_cfgread =	pci_vt9p_cfgread,
	.vc_apply_features = pci_vt9p_neg_features,
	.vc_hv_caps =	(1 << 0),
};

static int
pci_vt9p_conn_init(struct pci_vt9p_softc *sc)
{
	int error;

	error = l9p_connection_init(sc->vsc_server, &sc->vsc_conn);
	if (error != 0) {
		sc->vsc_conn = NULL;
		return (-1);
	}
	sc->vsc_conn->lc_msize = L9P_MAX_IOV * PAGE_SIZE;
	sc->vsc_conn->lc_lt.lt_get_response_buffer = pci_vt9p_get_buffer;
	sc->vsc_conn->lc_lt.lt_send_response = pci_vt9p_send;
	sc->vsc_conn->lc_lt.lt_drop_response = pci_vt9p_drop;
	return (0);
}

static void
pci_vt9p_reset(void *vsc)
{
	struct pci_vt9p_softc *sc;

	sc = vsc;

	DPRINTF(("vt9p: device reset requested !\n"));

	/*
	 * Drain the lib9p thread pool before resetting the virtqueue.  The
	 * transport callbacks take vsc_mtx, so drop it while waiting for
	 * outstanding requests to complete.
	 */
	pthread_mutex_unlock(&sc->vsc_mtx);
	if (sc->vsc_conn != NULL) {
		l9p_connection_close(sc->vsc_conn);
		l9p_connection_free(sc->vsc_conn);
		sc->vsc_conn = NULL;
	}
	pthread_mutex_lock(&sc->vsc_mtx);

	vi_reset_dev(&sc->vsc_vs);

	if (sc->vsc_server != NULL && pci_vt9p_conn_init(sc) == 0) {
		sc->vsc_broken = false;
	} else {
		sc->vsc_broken = true;
		EPRINTLN("vt9p: failed to reinitialize connection after reset");
	}
}

static void
pci_vt9p_neg_features(void *vsc, uint64_t negotiated_features)
{
	struct pci_vt9p_softc *sc = vsc;

	sc->vsc_features = negotiated_features;
}

static int
pci_vt9p_cfgread(void *vsc, int offset, int size, uint32_t *retval)
{
	struct pci_vt9p_softc *sc = vsc;

	*retval = 0;
	if (offset < 0 || size <= 0 || size > (int)sizeof(*retval) ||
	    (size_t)offset > VT9P_CONFIGSPACESZ ||
	    (size_t)size > VT9P_CONFIGSPACESZ - (size_t)offset)
		return (1);
	memcpy(retval, (uint8_t *)sc->vsc_config + offset, size);
	return (0);
}

static int
pci_vt9p_get_buffer(struct l9p_request *req, struct iovec *iov, size_t *niov,
    void *arg __unused)
{
	struct pci_vt9p_request *preq = req->lr_aux;
	size_t n;

	if (preq->vsr_respidx > preq->vsr_niov)
		return (-1);
	n = preq->vsr_niov - preq->vsr_respidx;
	if (n == 0 || n > L9P_MAX_IOV)
		return (-1);

	memcpy(iov, preq->vsr_iov + preq->vsr_respidx,
	    n * sizeof(struct iovec));
	*niov = n;
	return (0);
}

static void
pci_vt9p_done(struct pci_vt9p_request *preq, uint32_t iolen)
{
	struct pci_vt9p_softc *sc = preq->vsr_sc;
	bool locked;

	/*
	 * l9p_connection_recv() can drop a request synchronously while the
	 * caller already holds vsc_mtx.
	 */
	locked = pthread_mutex_isowned_np(&sc->vsc_mtx);
	if (!locked)
		pthread_mutex_lock(&sc->vsc_mtx);
	vq_relchain(&sc->vsc_vq, preq->vsr_idx, iolen);
	vq_endchains(&sc->vsc_vq, 1);
	if (!locked)
		pthread_mutex_unlock(&sc->vsc_mtx);
	free(preq);
}

static int
pci_vt9p_send(struct l9p_request *req, const struct iovec *iov __unused,
    const size_t niov __unused, const size_t iolen, void *arg __unused)
{
	struct pci_vt9p_request *preq = req->lr_aux;

	pci_vt9p_done(preq, (uint32_t)iolen);
	return (0);
}

static void
pci_vt9p_drop(struct l9p_request *req, const struct iovec *iov __unused,
    size_t niov __unused, void *arg __unused)
{
	struct pci_vt9p_request *preq = req->lr_aux;

	pci_vt9p_done(preq, 0);
}

static void
pci_vt9p_notify(void *vsc, struct vqueue_info *vq)
{
	struct iovec iov[VT9P_MAX_IOV];
	struct pci_vt9p_softc *sc;
	struct pci_vt9p_request *preq;
	struct vi_req req;
	int n;

	sc = vsc;

	if (sc->vsc_broken || sc->vsc_conn == NULL) {
		vi_needs_reset(&sc->vsc_vs);
		return;
	}

	while (vq_has_descs(vq)) {
		n = vq_getchain(vq, iov, VT9P_MAX_IOV, &req);
		if (n == 0)
			break;
		if (n < 0 || n > VT9P_MAX_IOV ||
		    req.readable < 1 || req.writable < 1 ||
		    req.readable > n || req.writable > n ||
		    (unsigned int)req.readable + (unsigned int)req.writable !=
		    (unsigned int)n) {
			vi_needs_reset(&sc->vsc_vs);
			return;
		}
		preq = calloc(1, sizeof(*preq) +
		    (size_t)n * sizeof(struct iovec));
		if (preq == NULL) {
			vi_needs_reset(&sc->vsc_vs);
			return;
		}
		preq->vsr_sc = sc;
		preq->vsr_idx = req.idx;
		preq->vsr_niov = n;
		preq->vsr_respidx = req.readable;
		memcpy(preq->vsr_iov, iov, n * sizeof(struct iovec));

		for (int i = 0; i < n; i++) {
			DPRINTF(("vt9p: vt9p_notify(): desc%d base=%p, "
			    "len=%zu\r\n", i, iov[i].iov_base,
			    iov[i].iov_len));
		}

		l9p_connection_recv(sc->vsc_conn, preq->vsr_iov,
		    preq->vsr_respidx, preq);
	}
}

static int
pci_vt9p_legacy_config(nvlist_t *nvl, const char *opts)
{
	char *sharename = NULL, *tofree, *token, *tokens, *name;

	if (opts == NULL)
		return (0);

	tokens = tofree = strdup(opts);
	if (tokens == NULL) {
		EPRINTLN("virtio-9p: cannot copy legacy configuration");
		return (-1);
	}
	while ((token = strsep(&tokens, ",")) != NULL) {
		if (strchr(token, '=') != NULL) {
			if (sharename != NULL) {
				EPRINTLN(
			    "virtio-9p: more than one share name given");
				free(tofree);
				return (-1);
			}

			name = strsep(&token, "=");
			if (name == NULL || *name == '\0' || token == NULL ||
			    *token == '\0') {
				EPRINTLN(
			    "virtio-9p: malformed share specification");
				free(tofree);
				return (-1);
			}
			sharename = name;
			set_config_value_node(nvl, "sharename", sharename);
			set_config_value_node(nvl, "path", token);
		} else
			set_config_bool_node(nvl, token, true);
	}
	free(tofree);
	return (0);
}

static void
pci_vt9p_teardown(struct pci_vt9p_softc *sc)
{
	if (sc->vsc_conn != NULL) {
		l9p_connection_close(sc->vsc_conn);
		l9p_connection_free(sc->vsc_conn);
		sc->vsc_conn = NULL;
	}
	if (sc->vsc_server != NULL) {
		l9p_server_free(sc->vsc_server);
		sc->vsc_server = NULL;
	}
	if (sc->vsc_fs_backend != NULL) {
		l9p_backend_fs_destroy(sc->vsc_fs_backend);
		sc->vsc_fs_backend = NULL;
	}
	free(sc->vsc_config);
	sc->vsc_config = NULL;
}

static int
pci_vt9p_init(struct pci_devinst *pi, nvlist_t *nvl)
{
	struct pci_vt9p_softc *sc;
	const char *value;
	const char *sharename;
	int error, rootfd;
	bool linkup, mtx_inited, ro;
	cap_rights_t rootcap;

	linkup = false;
	mtx_inited = false;
	ro = get_config_bool_node_default(nvl, "ro", false);

	value = get_config_value_node(nvl, "path");
	if (value == NULL) {
		EPRINTLN("virtio-9p: path required");
		return (-1);
	}
	sharename = get_config_value_node(nvl, "sharename");
	if (sharename == NULL) {
		EPRINTLN("virtio-9p: share name required");
		return (-1);
	}
	if (strlen(sharename) > VT9P_MAXTAGSZ) {
		EPRINTLN("virtio-9p: share name too long");
		return (-1);
	}

	rootfd = open(value, O_DIRECTORY);
	if (rootfd < 0) {
		EPRINTLN("virtio-9p: failed to open '%s': %s", value,
		    strerror(errno));
		return (-1);
	}

	cap_rights_init(&rootcap,
	    CAP_LOOKUP, CAP_ACL_CHECK, CAP_ACL_DELETE, CAP_ACL_GET,
	    CAP_ACL_SET, CAP_READ, CAP_WRITE, CAP_SEEK, CAP_FSTAT,
	    CAP_CREATE, CAP_FCHMODAT, CAP_FCHOWNAT, CAP_FTRUNCATE,
	    CAP_LINKAT_SOURCE, CAP_LINKAT_TARGET, CAP_MKDIRAT, CAP_MKNODAT,
	    CAP_PREAD, CAP_PWRITE, CAP_RENAMEAT_SOURCE, CAP_RENAMEAT_TARGET,
	    CAP_SYMLINKAT, CAP_UNLINKAT, CAP_EXTATTR_DELETE,
	    CAP_EXTATTR_GET, CAP_EXTATTR_LIST, CAP_EXTATTR_SET,
	    CAP_FUTIMES, CAP_FSTATFS, CAP_FSYNC, CAP_FPATHCONF,
	    CAP_BINDAT, CAP_MKFIFOAT);

	if (cap_rights_limit(rootfd, &rootcap) != 0) {
		EPRINTLN("virtio-9p: cap_rights_limit failed: %s",
		    strerror(errno));
		close(rootfd);
		return (-1);
	}

	sc = calloc(1, sizeof(struct pci_vt9p_softc));
	if (sc == NULL) {
		EPRINTLN("virtio-9p: cannot allocate device state");
		close(rootfd);
		return (-1);
	}
	sc->vsc_config = calloc(1, sizeof(struct pci_vt9p_config) +
	    VT9P_MAXTAGSZ);
	if (sc->vsc_config == NULL) {
		EPRINTLN("virtio-9p: cannot allocate configuration");
		free(sc);
		close(rootfd);
		return (-1);
	}

	error = pthread_mutex_init(&sc->vsc_mtx, NULL);
	if (error != 0) {
		EPRINTLN("virtio-9p: cannot initialize mutex: %s",
		    strerror(error));
		free(sc->vsc_config);
		free(sc);
		close(rootfd);
		return (-1);
	}
	mtx_inited = true;
	linkup = false;

	sc->vsc_config->tag_len = (uint16_t)strlen(sharename);
	memcpy(sc->vsc_config->tag, sharename, sc->vsc_config->tag_len);

	/* l9p_backend_fs_init() consumes rootfd, closing it on failure. */
	error = l9p_backend_fs_init(&sc->vsc_fs_backend, rootfd, ro);
	rootfd = -1;
	if (error != 0) {
		EPRINTLN("virtio-9p: cannot initialize filesystem backend: %s",
		    strerror(errno));
		goto fail;
	}

	if (l9p_server_init(&sc->vsc_server, sc->vsc_fs_backend) != 0) {
		EPRINTLN("virtio-9p: cannot initialize server");
		goto fail;
	}

	if (pci_vt9p_conn_init(sc) != 0) {
		EPRINTLN("virtio-9p: cannot initialize connection");
		goto fail;
	}

	vi_softc_linkup(&sc->vsc_vs, &vt9p_vi_consts, sc, pi, &sc->vsc_vq);
	linkup = true;
	sc->vsc_vs.vs_mtx = &sc->vsc_mtx;
	sc->vsc_vq.vq_qsize = VT9P_RINGSZ;

	/* initialize config space */
	pci_set_cfgdata16(pi, PCIR_DEVICE, VIRTIO_DEV_9P);
	pci_set_cfgdata16(pi, PCIR_VENDOR, VIRTIO_VENDOR);
	pci_set_cfgdata8(pi, PCIR_CLASS, PCIC_STORAGE);
	pci_set_cfgdata16(pi, PCIR_SUBDEV_0, VIRTIO_ID_9P);
	pci_set_cfgdata16(pi, PCIR_SUBVEND_0, VIRTIO_VENDOR);

	if (vi_intr_init(&sc->vsc_vs, 1, fbsdrun_virtio_msix()) != 0) {
		EPRINTLN("virtio-9p: cannot initialize interrupts");
		goto fail;
	}
	vi_set_io_bar(&sc->vsc_vs, 0);

	return (0);

fail:
	if (linkup) {
		pi->pi_arg = NULL;
		pthread_mutex_destroy(&sc->vsc_vs.vs_isr_mtx);
	}
	pci_vt9p_teardown(sc);
	if (mtx_inited)
		pthread_mutex_destroy(&sc->vsc_mtx);
	free(sc);
	return (-1);
}

static const struct pci_devemu pci_de_v9p = {
	.pe_emu =	"virtio-9p",
	.pe_legacy_config = pci_vt9p_legacy_config,
	.pe_init =	pci_vt9p_init,
	.pe_barwrite =	vi_pci_write,
	.pe_barread =	vi_pci_read
};
PCI_EMUL_SET(pci_de_v9p);
