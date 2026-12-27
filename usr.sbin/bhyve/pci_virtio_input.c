/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2021 Beckhoff Automation GmbH & Co. KG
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
 * virtio input device emulation.
 */

#include <sys/param.h>
#include <sys/endian.h>
#ifndef WITHOUT_CAPSICUM
#include <sys/capsicum.h>

#include <capsicum_helpers.h>
#endif
#include <sys/ioctl.h>
#include <sys/linker_set.h>
#include <sys/uio.h>

#include <dev/evdev/input.h>

#include <assert.h>
#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sysexits.h>
#include <unistd.h>

#include "bhyverun.h"
#include "config.h"
#include "debug.h"
#include "mevent.h"
#include "pci_emul.h"
#include "virtio.h"

#define VTINPUT_RINGSZ 64

/*
 * Queue definitions.
 */
#define VTINPUT_EVENTQ 0
#define VTINPUT_STATUSQ 1

#define VTINPUT_MAXQ 2

static int pci_vtinput_debug;
#define DPRINTF(params)        \
	if (pci_vtinput_debug) \
	PRINTLN params
#define WPRINTF(params) PRINTLN params

enum vtinput_config_select {
	VTINPUT_CFG_UNSET = 0x00,
	VTINPUT_CFG_ID_NAME = 0x01,
	VTINPUT_CFG_ID_SERIAL = 0x02,
	VTINPUT_CFG_ID_DEVIDS = 0x03,
	VTINPUT_CFG_PROP_BITS = 0x10,
	VTINPUT_CFG_EV_BITS = 0x11,
	VTINPUT_CFG_ABS_INFO = 0x12
};

struct vtinput_absinfo {
	uint32_t min;
	uint32_t max;
	uint32_t fuzz;
	uint32_t flat;
	uint32_t res;
} __packed;

struct vtinput_devids {
	uint16_t bustype;
	uint16_t vendor;
	uint16_t product;
	uint16_t version;
} __packed;

struct vtinput_config {
	uint8_t select;
	uint8_t subsel;
	uint8_t size;
	uint8_t reserved[5];
	union {
		char string[128];
		uint8_t bitmap[128];
		struct vtinput_absinfo abs;
		struct vtinput_devids ids;
	} u;
} __packed;

struct vtinput_event {
	uint16_t type;
	uint16_t code;
	uint32_t value;
} __packed;

struct vtinput_event_elem {
	struct vtinput_event event;
	struct iovec iov;
	uint16_t idx;
};

struct vtinput_eventqueue {
	struct vtinput_event_elem events[VTINPUT_RINGSZ];
	unsigned int count;
	bool complete;
	bool dropping;
};

/*
 * Per-device softc
 */
struct pci_vtinput_softc {
	struct virtio_softc vsc_vs;
	struct vqueue_info vsc_queues[VTINPUT_MAXQ];
	pthread_mutex_t vsc_mtx;
	const char *vsc_evdev;
	int vsc_fd;
	struct vtinput_config vsc_config;
	int vsc_config_valid;
	struct mevent *vsc_evp;
	struct vtinput_eventqueue vsc_eventqueue;
	struct input_event vsc_input[VTINPUT_RINGSZ];
	size_t vsc_input_count;
	size_t vsc_input_pos;
	bool vsc_disconnected;
};

static void pci_vtinput_reset(void *);
static int pci_vtinput_cfgread(void *, int, int, uint32_t *);
static int pci_vtinput_cfgwrite(void *, int, int, uint32_t);
static bool vtinput_process_events(struct pci_vtinput_softc *);

static struct virtio_consts vtinput_vi_consts = {
	.vc_name =	"vtinput",
	.vc_nvq =	VTINPUT_MAXQ,
	.vc_cfgsize =	sizeof(struct vtinput_config),
	.vc_reset =	pci_vtinput_reset,
	.vc_cfgread =	pci_vtinput_cfgread,
	.vc_cfgwrite =	pci_vtinput_cfgwrite,
	.vc_hv_caps =	VIRTIO_F_VERSION_1,
};

static bool
vtinput_syn_report(const struct input_event *event)
{

	return (event->type == EV_SYN && event->code == SYN_REPORT);
}

static void
vtinput_discard_events(struct pci_vtinput_softc *sc)
{
	struct vtinput_eventqueue *queue = &sc->vsc_eventqueue;

	/* If the read ended mid-report, discard through its terminating SYN. */
	if (sc->vsc_input_count != 0)
		queue->dropping = !vtinput_syn_report(
		    &sc->vsc_input[sc->vsc_input_count - 1]);
	else if (queue->count != 0)
		queue->dropping = !queue->complete;
	queue->count = 0;
	queue->complete = false;
	sc->vsc_input_count = 0;
	sc->vsc_input_pos = 0;
}

static void
pci_vtinput_reset(void *vsc)
{
	struct pci_vtinput_softc *sc = vsc;

	DPRINTF(("%s: device reset requested", __func__));
	vtinput_discard_events(sc);
	memset(&sc->vsc_config, 0, sizeof(sc->vsc_config));
	sc->vsc_config_valid = 0;
	vi_reset_dev(&sc->vsc_vs);
	if (sc->vsc_evp != NULL && !sc->vsc_disconnected)
		mevent_enable(sc->vsc_evp);
}

static void
pci_vtinput_notify_eventq(void *vsc, struct vqueue_info *vq)
{
	struct pci_vtinput_softc *sc = vsc;

	/* Resume a report waiting for the guest to supply receive buffers. */
	if (vtinput_process_events(sc)) {
		vq_kick_disable(vq);
		if (!sc->vsc_disconnected)
			mevent_enable(sc->vsc_evp);
	}
}

static void
pci_vtinput_notify_statusq(void *vsc, struct vqueue_info *vq)
{
	struct pci_vtinput_softc *sc = vsc;

	while (vq_has_descs(vq)) {
		/* get descriptor chain */
		struct iovec iov;
		struct vi_req req;
		const int n = vq_getchain(vq, &iov, 1, &req);
		if (n != 1 || req.readable != 1 ||
		    iov.iov_len < sizeof(struct vtinput_event)) {
			WPRINTF(("%s: invalid status descriptor", __func__));
			vi_needs_reset(&sc->vsc_vs);
			return;
		}

		/* get event */
		struct vtinput_event event;
		memcpy(&event, iov.iov_base, sizeof(event));

		/* Only forward output events, such as keyboard LED changes. */
		struct input_event host_event = {
			.type = le16toh(event.type),
			.code = le16toh(event.code),
			.value = le32toh(event.value),
		};
		if (!sc->vsc_disconnected && (host_event.type == EV_LED ||
		    host_event.type == EV_SND || host_event.type == EV_REP ||
		    vtinput_syn_report(&host_event))) {
			gettimeofday(&host_event.time, NULL);
			if (write(sc->vsc_fd, &host_event, sizeof(host_event)) == -1)
				DPRINTF(("%s: failed to write host_event", __func__));
		}

		vq_relchain(vq, req.idx, 0);
	}
	vq_endchains(vq, 1);
}

static int
pci_vtinput_get_bitmap(struct pci_vtinput_softc *sc, unsigned long cmd,
    int count)
{
	if (count <= 0 || count > (int)sizeof(sc->vsc_config.u.bitmap)) {
		return (-1);
	}

	/* query bitmap */
	memset(sc->vsc_config.u.bitmap, 0, sizeof(sc->vsc_config.u.bitmap));
	if (ioctl(sc->vsc_fd, cmd, sc->vsc_config.u.bitmap) < 0) {
		return (-1);
	}

	/* get number of set bytes in bitmap */
	for (int i = count - 1; i >= 0; i--) {
		if (sc->vsc_config.u.bitmap[i]) {
			return i + 1;
		}
	}

	return (-1);
}

static int
pci_vtinput_read_config_id_name(struct pci_vtinput_softc *sc)
{
	char *name = sc->vsc_config.u.string;
	size_t len = sizeof(sc->vsc_config.u.string);

	if (ioctl(sc->vsc_fd, EVIOCGNAME(len), name) < 0)
		return (1);
	sc->vsc_config.size = strnlen(name, len);

	return (0);
}

static int
pci_vtinput_read_config_id_serial(struct pci_vtinput_softc *sc)
{
	char *serial = sc->vsc_config.u.string;
	size_t len = sizeof(sc->vsc_config.u.string);

	if (ioctl(sc->vsc_fd, EVIOCGUNIQ(len), serial) < 0)
		return (1);
	sc->vsc_config.size = strnlen(serial, len);
	return (0);
}

static int
pci_vtinput_read_config_id_devids(struct pci_vtinput_softc *sc)
{
	struct input_id devids;
	if (ioctl(sc->vsc_fd, EVIOCGID, &devids)) {
		return (1);
	}

	sc->vsc_config.u.ids.bustype = htole16(devids.bustype);
	sc->vsc_config.u.ids.vendor = htole16(devids.vendor);
	sc->vsc_config.u.ids.product = htole16(devids.product);
	sc->vsc_config.u.ids.version = htole16(devids.version);
	sc->vsc_config.size = sizeof(struct vtinput_devids);

	return (0);
}

static int
pci_vtinput_read_config_prop_bits(struct pci_vtinput_softc *sc)
{
	/*
	 * Evdev bitmap countains 1 bit per count. Additionally evdev bitmaps
	 * are arrays of longs instead of chars. Calculate how many longs are
	 * required for evdev bitmap. Multiply that with sizeof(long) to get the
	 * number of elements.
	 */
	const int count = howmany(INPUT_PROP_CNT, sizeof(long) * 8) *
	    sizeof(long);
	const unsigned int cmd = EVIOCGPROP(count);
	const int size = pci_vtinput_get_bitmap(sc, cmd, count);
	if (size <= 0) {
		return (1);
	}

	sc->vsc_config.size = size;

	return (0);
}

static int
pci_vtinput_read_config_ev_bits(struct pci_vtinput_softc *sc, uint8_t type)
{
	int count;

	switch (type) {
	case EV_KEY:
		count = KEY_CNT;
		break;
	case EV_REL:
		count = REL_CNT;
		break;
	case EV_ABS:
		count = ABS_CNT;
		break;
	case EV_MSC:
		count = MSC_CNT;
		break;
	case EV_SW:
		count = SW_CNT;
		break;
	case EV_LED:
		count = LED_CNT;
		break;
	case EV_SND:
		count = SND_CNT;
		break;
	default:
		return (1);
	}

	/*
	 * Evdev bitmap countains 1 bit per count. Additionally evdev bitmaps
	 * are arrays of longs instead of chars. Calculate how many longs are
	 * required for evdev bitmap. Multiply that with sizeof(long) to get the
	 * number of elements.
	 */
	count = howmany(count, sizeof(long) * 8) * sizeof(long);
	const unsigned long cmd = EVIOCGBIT(type, count);
	const int size = pci_vtinput_get_bitmap(sc, cmd, count);
	if (size <= 0) {
		return (1);
	}

	sc->vsc_config.size = size;

	return (0);
}

static int
pci_vtinput_read_config_abs_info(struct pci_vtinput_softc *sc)
{
	uint8_t axis = sc->vsc_config.subsel;

	/* Only advertise limits for absolute axes present on the host. */
	if (axis >= ABS_CNT || pci_vtinput_read_config_ev_bits(sc, EV_ABS) != 0 ||
	    (sc->vsc_config.u.bitmap[axis / 8] & (1U << (axis % 8))) == 0) {
		return (1);
	}

	/* get abs information */
	struct input_absinfo abs;
	if (ioctl(sc->vsc_fd, EVIOCGABS(axis), &abs) < 0) {
		return (1);
	}

	/* save abs information */
	memset(&sc->vsc_config.u, 0, sizeof(sc->vsc_config.u));
	sc->vsc_config.u.abs.min = htole32(abs.minimum);
	sc->vsc_config.u.abs.max = htole32(abs.maximum);
	sc->vsc_config.u.abs.fuzz = htole32(abs.fuzz);
	sc->vsc_config.u.abs.flat = htole32(abs.flat);
	sc->vsc_config.u.abs.res = htole32(abs.resolution);
	sc->vsc_config.size = sizeof(struct vtinput_absinfo);

	return (0);
}

static int
pci_vtinput_read_config(struct pci_vtinput_softc *sc)
{
	switch (sc->vsc_config.select) {
	case VTINPUT_CFG_UNSET:
		return (0);
	case VTINPUT_CFG_ID_NAME:
		return pci_vtinput_read_config_id_name(sc);
	case VTINPUT_CFG_ID_SERIAL:
		return pci_vtinput_read_config_id_serial(sc);
	case VTINPUT_CFG_ID_DEVIDS:
		return pci_vtinput_read_config_id_devids(sc);
	case VTINPUT_CFG_PROP_BITS:
		return pci_vtinput_read_config_prop_bits(sc);
	case VTINPUT_CFG_EV_BITS:
		return pci_vtinput_read_config_ev_bits(
		    sc, sc->vsc_config.subsel);
	case VTINPUT_CFG_ABS_INFO:
		return pci_vtinput_read_config_abs_info(sc);
	default:
		return (1);
	}
}

static int
pci_vtinput_cfgread(void *vsc, int offset, int size, uint32_t *retval)
{
	struct pci_vtinput_softc *sc = vsc;

	/* check for valid offset and size */
	if (offset + size > (int)sizeof(struct vtinput_config)) {
		WPRINTF(("%s: read to invalid offset/size %d/%d", __func__,
		    offset, size));
		memset(retval, 0, size);
		return (0);
	}

	/* read new config values, if select and subsel changed. */
	if (!sc->vsc_config_valid) {
		sc->vsc_config.size = 0;
		memset(&sc->vsc_config.u, 0, sizeof(sc->vsc_config.u));
		if (pci_vtinput_read_config(sc) != 0) {
			DPRINTF(("%s: could not read config %d/%d", __func__,
			    sc->vsc_config.select, sc->vsc_config.subsel));
			sc->vsc_config.size = 0;
			memset(&sc->vsc_config.u, 0, sizeof(sc->vsc_config.u));
		}
		sc->vsc_config_valid = 1;
	}

	uint8_t *ptr = (uint8_t *)&sc->vsc_config;
	memcpy(retval, ptr + offset, size);

	return (0);
}

static int
pci_vtinput_cfgwrite(void *vsc, int offset, int size, uint32_t value)
{
	struct pci_vtinput_softc *sc = vsc;

	/* guest can only write to select and subsel fields */
	if (offset + size > 2) {
		WPRINTF(("%s: write to readonly reg %d", __func__, offset));
		return (1);
	}

	/* copy value into config */
	uint8_t *ptr = (uint8_t *)&sc->vsc_config;
	memcpy(ptr + offset, &value, size);

	/* select/subsel changed, query new config on next cfgread */
	sc->vsc_config_valid = 0;

	return (0);
}

static uint16_t
vtinput_avail_count(struct vqueue_info *vq)
{

	return (atomic_load_acq_16(&vq->vq_avail->idx) - vq->vq_last_avail);
}

/* Publish a complete input report, or retain it until the guest kicks us. */
static bool
vtinput_eventqueue_send_events(struct pci_vtinput_softc *sc)
{
	struct vtinput_eventqueue *queue = &sc->vsc_eventqueue;
	struct vqueue_info *vq = &sc->vsc_queues[VTINPUT_EVENTQ];
	struct vtinput_event_elem *event;
	struct vi_req req;
	unsigned int i;
	int n;

	if (vtinput_avail_count(vq) < queue->count) {
		/* Recheck after enabling kicks to avoid a lost wakeup. */
		vq_kick_enable(vq);
		if (vtinput_avail_count(vq) < queue->count)
			return (false);
	}
	vq_kick_disable(vq);

	/* Validate the whole report before writing any guest buffers. */
	for (i = 0; i < queue->count; i++) {
		event = &queue->events[i];
		n = vq_getchain(vq, &event->iov, 1, &req);
		if (n != 1 || req.writable != 1 ||
		    event->iov.iov_len < sizeof(event->event)) {
			WPRINTF(("%s: invalid event descriptor", __func__));
			vi_needs_reset(&sc->vsc_vs);
			vtinput_discard_events(sc);
			return (true);
		}
		event->idx = req.idx;
	}

	for (i = 0; i < queue->count; i++) {
		event = &queue->events[i];
		memcpy(event->iov.iov_base, &event->event, sizeof(event->event));
		vq_relchain_prepare(vq, event->idx, sizeof(event->event));
	}
	/* Make all events visible together, including the final SYN_REPORT. */
	vq_relchain_publish(vq);
	vq_endchains(vq, !vq_has_descs(vq));
	queue->count = 0;
	queue->complete = false;
	return (true);
}

/* Called with vsc_mtx held, both from the host event and guest notify paths. */
static bool
vtinput_process_events(struct pci_vtinput_softc *sc)
{
	struct vtinput_eventqueue *queue = &sc->vsc_eventqueue;
	struct vqueue_info *vq = &sc->vsc_queues[VTINPUT_EVENTQ];
	const struct input_event *host_event;
	struct vtinput_event *event;
	bool syn;

	/* Drain host input during guest boot/reset instead of spinning on it. */
	if (!vi_driver_ready(&sc->vsc_vs) || !vq_ring_ready(vq)) {
		vtinput_discard_events(sc);
		return (true);
	}
	if (queue->complete && !vtinput_eventqueue_send_events(sc))
		return (false);

	while (sc->vsc_input_pos < sc->vsc_input_count) {
		host_event = &sc->vsc_input[sc->vsc_input_pos++];
		syn = vtinput_syn_report(host_event);
		if (host_event->type == EV_SYN && host_event->code == SYN_DROPPED) {
			/* Any unfinished report preceding the overrun is invalid. */
			queue->count = 0;
			queue->dropping = false;
		}
		if (queue->count == vq->vq_qsize)
			queue->dropping = true;
		if (!queue->dropping) {
			event = &queue->events[queue->count++].event;
			event->type = htole16(host_event->type);
			event->code = htole16(host_event->code);
			event->value = htole32(host_event->value);
		}
		if (!syn)
			continue;
		if (queue->dropping) {
			queue->count = 0;
			queue->dropping = false;
			continue;
		}
		queue->complete = true;
		if (!vtinput_eventqueue_send_events(sc))
			return (false);
	}
	sc->vsc_input_count = 0;
	sc->vsc_input_pos = 0;
	return (true);
}

static void
vtinput_read_event(int fd, enum ev_type t __unused, void *arg)
{
	struct pci_vtinput_softc *sc = arg;
	ssize_t len;

	VS_LOCK(&sc->vsc_vs);
	if (sc->vsc_disconnected)
		goto out;
	if (!vtinput_process_events(sc))
		goto pause;

	/*
	 * Evdev makes complete reports readable.  Read a batch in a single
	 * system call, but publish each report immediately.  Bounding the batch
	 * also allows other devices and vCPUs to make progress under heavy input.
	 */
	len = read(fd, sc->vsc_input, sizeof(sc->vsc_input));
	if (len < 0 && (errno == EAGAIN || errno == EINTR))
		goto out;
	if (len <= 0 || len % sizeof(struct input_event) != 0) {
		WPRINTF(("%s: evdev unavailable: %s", __func__, sc->vsc_evdev));
		sc->vsc_disconnected = true;
		vtinput_discard_events(sc);
		goto pause;
	}
	sc->vsc_input_count = len / sizeof(struct input_event);
	if (vtinput_process_events(sc))
		goto out;

pause:
	/* Leave later input in the host queue while a report awaits buffers. */
	mevent_disable(sc->vsc_evp);
out:
	VS_UNLOCK(&sc->vsc_vs);
}

static int
pci_vtinput_legacy_config(nvlist_t *nvl, const char *opts)
{
	if (opts == NULL)
		return (-1);

	/*
	 * parse opts:
	 *   virtio-input,/dev/input/eventX
	 */
	const char *cp = strchr(opts, ',');
	if (cp == NULL) {
		set_config_value_node(nvl, "path", opts);
		return (0);
	}
	char *path = strndup(opts, cp - opts);
	set_config_value_node(nvl, "path", path);
	free(path);

	return (pci_parse_legacy_config(nvl, cp + 1));
}

static int
pci_vtinput_init(struct pci_devinst *pi, nvlist_t *nvl)
{
	struct pci_vtinput_softc *sc;
	pthread_mutexattr_t mtx_attr;
	const char *expected;
	char serial[256] = { 0 };
	bool linkup = false, mutex_initialized = false;
	int error, evversion;

	sc = calloc(1, sizeof(struct pci_vtinput_softc));
	if (sc == NULL)
		return (-1);
	sc->vsc_fd = -1;

	sc->vsc_evdev = get_config_value_node(nvl, "path");
	if (sc->vsc_evdev == NULL) {
		WPRINTF(("%s: missing required path config value", __func__));
		goto failed;
	}

	/*
	 * open evdev by using non blocking I/O:
	 *   read from /dev/input/eventX would block our thread otherwise
	 */
	sc->vsc_fd = open(sc->vsc_evdev, O_RDWR | O_NONBLOCK);
	if (sc->vsc_fd < 0) {
		WPRINTF(("%s: failed to open %s", __func__, sc->vsc_evdev));
		goto failed;
	}

	/* check if evdev is really a evdev */
	error = ioctl(sc->vsc_fd, EVIOCGVERSION, &evversion);
	if (error < 0) {
		WPRINTF(("%s: %s is no evdev", __func__, sc->vsc_evdev));
		goto failed;
	}

	/*
	 * Event numbers are reusable. Check the opened descriptor, so that
	 * a device change between manager validation and open cannot grab
	 * another controller or the desktop keyboard.
	 */
	expected = get_config_value_node(nvl, "evdev_serial");
	if (expected != NULL && (expected[0] == '\0' ||
	    ioctl(sc->vsc_fd, EVIOCGUNIQ(sizeof(serial)), serial) < 0 ||
	    memchr(serial, '\0', sizeof(serial)) == NULL ||
	    strcmp(serial, expected) != 0)) {
		WPRINTF(("%s: evdev serial mismatch on %s", __func__,
		    sc->vsc_evdev));
		goto failed;
	}

	/* gain exclusive access to evdev */
	error = ioctl(sc->vsc_fd, EVIOCGRAB, 1);
	if (error < 0) {
		WPRINTF(("%s: failed to grab %s", __func__, sc->vsc_evdev));
		goto failed;
	}

	if (pthread_mutexattr_init(&mtx_attr)) {
		WPRINTF(("%s: init mutexattr failed", __func__));
		goto failed;
	}
	error = pthread_mutexattr_settype(&mtx_attr, PTHREAD_MUTEX_RECURSIVE);
	if (error == 0)
		error = pthread_mutex_init(&sc->vsc_mtx, &mtx_attr);
	pthread_mutexattr_destroy(&mtx_attr);
	if (error != 0) {
		WPRINTF(("%s: init mutex failed", __func__));
		goto failed;
	}
	mutex_initialized = true;

#ifndef WITHOUT_CAPSICUM
	cap_rights_t rights;
	cap_rights_init(&rights, CAP_EVENT, CAP_IOCTL, CAP_READ, CAP_WRITE);
	if (caph_rights_limit(sc->vsc_fd, &rights) == -1) {
		errx(EX_OSERR, "Unable to apply rights for sandbox");
	}
#endif

	/* link virtio to softc */
	vi_softc_linkup(
	    &sc->vsc_vs, &vtinput_vi_consts, sc, pi, sc->vsc_queues);
	sc->vsc_vs.vs_mtx = &sc->vsc_mtx;
	linkup = true;

	/* init virtio queues */
	sc->vsc_queues[VTINPUT_EVENTQ].vq_qsize = VTINPUT_RINGSZ;
	sc->vsc_queues[VTINPUT_EVENTQ].vq_notify = pci_vtinput_notify_eventq;
	sc->vsc_queues[VTINPUT_STATUSQ].vq_qsize = VTINPUT_RINGSZ;
	sc->vsc_queues[VTINPUT_STATUSQ].vq_notify = pci_vtinput_notify_statusq;

	/* initialize config space */
	pci_set_cfgdata16(pi, PCIR_DEVICE, VIRTIO_DEV_INPUT);
	pci_set_cfgdata16(pi, PCIR_VENDOR, VIRTIO_VENDOR);
	pci_set_cfgdata8(pi, PCIR_CLASS, PCIC_INPUTDEV);
	pci_set_cfgdata8(pi, PCIR_SUBCLASS, PCIS_INPUTDEV_OTHER);
	pci_set_cfgdata8(pi, PCIR_REVID, VIRTIO_REV_INPUT);
	pci_set_cfgdata16(pi, PCIR_SUBDEV_0, VIRTIO_SUBDEV_INPUT);
	pci_set_cfgdata16(pi, PCIR_SUBVEND_0, VIRTIO_SUBVEN_INPUT);

	/* add MSI-X table BAR */
	if (vi_intr_init(&sc->vsc_vs, 1, fbsdrun_virtio_msix()))
		goto failed;
	/* Virtio-input requires the modern PCI transport. */
	if (vi_set_modern_bar(&sc->vsc_vs, 0) != 0)
		goto failed;

	/* Register the callback only after the device and queues are ready. */
	sc->vsc_evp = mevent_add(sc->vsc_fd, EVF_READ, vtinput_read_event, sc);
	if (sc->vsc_evp == NULL) {
		WPRINTF(("%s: could not register mevent", __func__));
		goto failed;
	}

	return (0);

failed:
	if (linkup) {
		pi->pi_arg = NULL;
		pthread_mutex_destroy(&sc->vsc_vs.vs_isr_mtx);
	}
	if (mutex_initialized)
		pthread_mutex_destroy(&sc->vsc_mtx);
	if (sc->vsc_fd >= 0)
		close(sc->vsc_fd);

	free(sc);

	return (-1);
}

static const struct pci_devemu pci_de_vinput = {
	.pe_emu = "virtio-input",
	.pe_init = pci_vtinput_init,
	.pe_legacy_config = pci_vtinput_legacy_config,
	.pe_cfgwrite = vi_pci_modern_cfgwrite,
	.pe_cfgread = vi_pci_modern_cfgread,
	.pe_barwrite = vi_pci_modern_write,
	.pe_barread = vi_pci_modern_read,
};
PCI_EMUL_SET(pci_de_vinput);
