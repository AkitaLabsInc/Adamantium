/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/param.h>
#include <sys/endian.h>
#include <sys/sysctl.h>
#include <sys/time.h>
#include <sys/uio.h>

#include <dev/virtio/virtio_ids.h>
#include <dev/virtio/pci/virtio_pci_modern_var.h>
#include <dev/vmm/vmm_dev.h>

#include <err.h>
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sysexits.h>
#include <time.h>
#include <unistd.h>
#include <vmmapi.h>

#include "bhyverun.h"
#include "config.h"
#include "config_schema.h"
#include "pci_emul.h"
#include "pci_virtio_balloon.h"
#include "virtio.h"

#define BALLOON_PAGESHIFT	12
#define BALLOON_PAGESIZE		(1U << BALLOON_PAGESHIFT)
#define BALLOON_F_MUST_TELL_HOST	(1ULL << 0)
#define BALLOON_F_STATS_VQ	(1ULL << 1)
#define BALLOON_F_DEFLATE_ON_OOM	(1ULL << 2)
#define BALLOON_F_PAGE_POISON	(1ULL << 4)
#define BALLOON_F_REPORTING	(1ULL << 5)
#define BALLOON_INFLATE		0
#define BALLOON_DEFLATE		1
#define BALLOON_STATS		2
/* Linux PCI places enabled optional queues consecutively. */
#define BALLOON_REPORT_WITH_STATS	3
#define BALLOON_REPORT_SPEC	4
#define BALLOON_STAT_SIZE	10	/* packed le16 tag + le64 value */
#define BALLOON_MAX_STATS	128
#define BALLOON_QUEUES		5
#define BALLOON_RING		128
#define BALLOON_MAX_PFNS	1024
#define BALLOON_MAX_REPORT	(256ULL * 1024 * 1024)

static const struct config_option balloon_config_options[] = {
	{ "balloon_size", CONFIG_OPTION_STRING },
	{ "page_reporting", CONFIG_OPTION_BOOL },
};
static const struct config_option_set balloon_config_option_set = {
	.prefix = "pci.B.S.F.",
	.options = balloon_config_options,
	.count = nitems(balloon_config_options),
};
CONFIG_OPTION_SET(balloon_config_option_set);

struct balloon_config {
	uint32_t num_pages;
	uint32_t actual;
	uint32_t free_page_hint_cmd_id;
	uint32_t poison_val;
};

struct pci_balloon_softc {
	struct virtio_softc vs;
	struct vqueue_info queues[BALLOON_QUEUES];
	pthread_mutex_t mtx;
	pthread_cond_t cv;
	struct balloon_config config;
	uint32_t target;
	unsigned int pending;
	uint16_t stats_idx;
	bool stats_held;
};

static uint32_t balloon_target;
static bool balloon_reporting;
static bool balloon_stats;

bool
pci_virtio_balloon_configure(size_t memsize)
{
	char path[sizeof("pci.XXX.XX.X")];
	nvlist_t *nvl;
	const char *device, *value;
	size_t bytes, len;
	unsigned int count = 0, supported;
	bool passthru = false;
	int bus, slot, func;

	balloon_target = 0;
	balloon_reporting = false;
	balloon_stats = false;
	for (bus = 0; bus <= PCI_BUSMAX; bus++) {
		snprintf(path, sizeof(path), "pci.%d", bus);
		if (find_config_node(path) == NULL)
			continue;
		for (slot = 0; slot <= PCI_SLOTMAX; slot++) {
			for (func = 0; func <= PCI_FUNCMAX; func++) {
				snprintf(path, sizeof(path), "pci.%d.%d.%d", bus, slot, func);
				nvl = find_config_node(path);
				if (nvl == NULL)
					continue;
				device = get_config_value_node(nvl, "device");
				if (device == NULL)
					continue;
				if (strcmp(device, "passthru") == 0)
					passthru = true;
				if (strcmp(device, "virtio-balloon") != 0)
					continue;
				if (++count != 1)
					errx(EX_USAGE, "Only one virtio-balloon device is supported");
				value = get_config_value_node(nvl, "balloon_size");
				bytes = 0;
				if (value != NULL && vm_parse_memsize(value, &bytes) != 0)
					errx(EX_USAGE, "Invalid virtio-balloon size '%s'", value);
				if (bytes >= memsize || (bytes & (BALLOON_PAGESIZE - 1)) != 0 ||
				    (bytes >> BALLOON_PAGESHIFT) > UINT32_MAX)
					errx(EX_USAGE, "VirtIO balloon size must be page-aligned and smaller than guest RAM");
				balloon_target = bytes >> BALLOON_PAGESHIFT;
				balloon_reporting = get_config_bool_node_default(nvl, "page_reporting", true);
			}
		}
	}
	if (count == 0)
		return (false);
	if (passthru || get_config_bool_default("memory.wired", false))
		errx(EX_USAGE, "VirtIO balloon requires unwired guest RAM and no PCI passthrough devices");
	len = sizeof(supported);
	if (getpagesize() != BALLOON_PAGESIZE ||
	    sysctlbyname("hw.vmm.mem_reclaim", &supported, &len, NULL, 0) != 0 ||
	    len != sizeof(supported) || supported == 0)
		errx(EX_UNAVAILABLE, "VirtIO balloon requires VMM guest memory reclamation and 4 KiB host pages");
	len = sizeof(supported);
	if (sysctlbyname("hw.vmm.balloon_ctl", &supported, &len, NULL, 0) != 0 ||
	    len != sizeof(supported) || supported == 0)
		errx(EX_UNAVAILABLE, "VirtIO balloon requires the VMM balloon control ABI");
	len = sizeof(supported);
	balloon_stats = sysctlbyname("hw.vmm.balloon_stats", &supported, &len,
	    NULL, 0) == 0 && len == sizeof(supported) && supported != 0;
	return (true);
}

static void
balloon_discard(struct pci_balloon_softc *sc, vm_paddr_t gpa, size_t len)
{
	size_t batch;

	/* The kernel rechecks mapping identity, wirings and DMA for each batch. */
	while (len != 0) {
		batch = MIN(len, VM_MEM_RECLAIM_MAX);
		(void)vm_reclaim_memory(sc->vs.vs_pi->pi_vmctx, gpa, batch, NULL, NULL);
		gpa += batch;
		len -= batch;
	}
}

static bool
balloon_pfns(struct pci_balloon_softc *sc, const struct iovec *iov,
    const struct vi_req *req, bool inflate)
{
	uint32_t pfns[BALLOON_MAX_PFNS];
	uint64_t gpa, next;
	size_t bytes = 0, i, last, count;

	if (req->readable == 0 || req->writable != 0)
		return (false);
	/* Copy the complete PFN list before discarding any guest backing. */
	for (i = 0; i < (size_t)req->readable; i++) {
		if (iov[i].iov_len > sizeof(pfns) - bytes)
			return (false);
		memcpy((uint8_t *)pfns + bytes, iov[i].iov_base, iov[i].iov_len);
		bytes += iov[i].iov_len;
	}
	if (bytes == 0 || bytes % sizeof(pfns[0]) != 0)
		return (false);
	if (!inflate)
		return (true);
	count = bytes / sizeof(pfns[0]);
	for (i = 0; i < count; i = last) {
		gpa = (uint64_t)le32toh(pfns[i]) << BALLOON_PAGESHIFT;
		next = gpa + BALLOON_PAGESIZE;
		for (last = i + 1; last < count; last++) {
			if (((uint64_t)le32toh(pfns[last]) << BALLOON_PAGESHIFT) != next)
				break;
			next += BALLOON_PAGESIZE;
		}
		balloon_discard(sc, gpa, next - gpa);
	}
	return (true);
}

static bool
balloon_report(struct pci_balloon_softc *sc, const struct iovec *iov,
    const struct vi_req *req)
{
	struct vmctx *ctx = sc->vs.vs_pi->pi_vmctx;
	vm_paddr_t gpa;
	size_t bytes = 0, len;
	int i;

	if (req->readable != 0 || req->writable == 0 ||
	    (sc->vs.vs_negotiated_caps & BALLOON_F_REPORTING) == 0)
		return (false);
	/* Validate the complete report before changing any of its pages. */
	for (i = 0; i < req->writable; i++) {
		gpa = vm_rev_map_gpa(ctx, iov[i].iov_base);
		len = iov[i].iov_len;
		if (gpa == (vm_paddr_t)-1 || len == 0 ||
		    ((gpa | len) & (BALLOON_PAGESIZE - 1)) != 0 ||
		    vm_map_gpa(ctx, gpa, len) != iov[i].iov_base)
			return (false);
	}
	/* Preserve a nonzero poison pattern. Zero poisoning is compatible with
	 * the kernel's zero-filled refaults. Reporting is advisory. */
	if ((sc->vs.vs_negotiated_caps & BALLOON_F_PAGE_POISON) != 0 &&
	    sc->config.poison_val != 0)
		return (true);
	for (i = 0; i < req->writable && bytes < BALLOON_MAX_REPORT; i++) {
		gpa = vm_rev_map_gpa(ctx, iov[i].iov_base);
		len = MIN(iov[i].iov_len, BALLOON_MAX_REPORT - bytes);
		balloon_discard(sc, gpa, len);
		bytes += len;
	}
	return (true);
}

/* Capture the entire packed statistics chain before decoding split fields. */
static bool
balloon_parse_stats(const struct iovec *iov, const struct vi_req *req,
    struct vm_balloon_stats *stats)
{
	uint8_t data[BALLOON_STAT_SIZE * BALLOON_MAX_STATS];
	size_t bytes = 0;
	uint32_t seen = 0;

	if (req->readable == 0 || req->writable != 0)
		return (false);
	for (int i = 0; i < req->readable; i++) {
		if (iov[i].iov_len > sizeof(data) - bytes)
			return (false);
		memcpy(data + bytes, iov[i].iov_base, iov[i].iov_len);
		bytes += iov[i].iov_len;
	}
	if (bytes == 0 || bytes % BALLOON_STAT_SIZE != 0)
		return (false);
	*stats = (struct vm_balloon_stats){
	    .operation = VM_BALLOON_STATS_REPORT, .free_bytes = UINT64_MAX,
	    .available = UINT64_MAX, .total = UINT64_MAX, .swap_out = UINT64_MAX,
	    .oom_kills = UINT64_MAX, .alloc_stalls = UINT64_MAX };
	for (size_t i = 0; i < bytes; i += BALLOON_STAT_SIZE) {
		uint16_t tag = le16dec(data + i);
		uint64_t value = le64dec(data + i + 2);

		switch (tag) {
		case 1:  stats->swap_out = value; break;
		case 4:  stats->free_bytes = value; break;
		case 5:  stats->total = value; break;
		case 6:  stats->available = value; break;
		case 10: stats->oom_kills = value; break;
		case 11: stats->alloc_stalls = value; break;
		default: continue;	/* Ignore optional and future tags. */
		}
		if ((seen & (1U << tag)) != 0)
			return (false);
		seen |= 1U << tag;
	}
	return (true);
}

static bool
balloon_stats_enabled(struct pci_balloon_softc *sc)
{
	return ((sc->vs.vs_negotiated_caps & BALLOON_F_STATS_VQ) != 0);
}

/*
 * Return the held buffer only when asking the driver for a new sample.
 * Immediately returning every descriptor would create a polling loop.
 */
static void
balloon_poll_stats(struct pci_balloon_softc *sc)
{
	struct vqueue_info *vq = &sc->queues[BALLOON_STATS];

	if (!vi_driver_ready(&sc->vs) || !balloon_stats_enabled(sc) ||
	    !vq_ring_ready(vq))
		return;
	if (sc->stats_held) {
		sc->stats_held = false;
		vq_relchain(vq, sc->stats_idx, 0);
		vq_endchains(vq, !vq_has_descs(vq));
	}
	/* The initial buffer may have been posted before DRIVER_OK. */
	vq_kick_enable(vq);
	if (vq_has_descs(vq)) {
		vq_kick_disable(vq);
		sc->pending |= 1U << BALLOON_STATS;
	}
}

static bool
balloon_drain(struct pci_balloon_softc *sc, unsigned int queue)
{
	struct vqueue_info *vq = &sc->queues[queue];
	struct iovec iov[BALLOON_RING];
	struct vi_req req;
	struct vm_balloon_stats stats;
	bool valid;
	int n;

	if (!vq_ring_ready(vq))
		return (false);
	if (queue == BALLOON_STATS && sc->stats_held)
		return (false);
	/* Bound work per scheduling turn and let other vCPUs access config. */
	if (vq_has_descs(vq)) {
		n = vq_getchain(vq, iov, nitems(iov), &req);
		if (n <= 0 || n > (int)nitems(iov)) {
			if (n != 0)
				vi_needs_reset(&sc->vs);
			return (false);
		}
		switch (queue) {
		case BALLOON_INFLATE:
		case BALLOON_DEFLATE:
			valid = balloon_pfns(sc, iov, &req, queue == BALLOON_INFLATE);
			break;
		case BALLOON_STATS:
			if (balloon_stats_enabled(sc)) {
				if (!balloon_parse_stats(iov, &req, &stats)) {
					vi_needs_reset(&sc->vs);
					return (false);
				}
				(void)vm_balloon_stats(sc->vs.vs_pi->pi_vmctx, &stats);
				sc->stats_idx = req.idx;
				sc->stats_held = true;
				return (false);
			}
			/* Linux without the optional stats queue uses index 2. */
			valid = balloon_report(sc, iov, &req);
			break;
		case BALLOON_REPORT_WITH_STATS:
			valid = balloon_stats_enabled(sc) &&
			    balloon_report(sc, iov, &req);
			break;
		case BALLOON_REPORT_SPEC:
			valid = balloon_report(sc, iov, &req);
			break;
		default:
			valid = false;
			break;
		}
		if (!valid) {
			vi_needs_reset(&sc->vs);
			return (false);
		}
		vq_relchain(vq, req.idx, 0);
		vq_endchains(vq, !vq_has_descs(vq));
	}
	if (vq_has_descs(vq))
		return (true);
	vq_kick_enable(vq);
	if (!vq_has_descs(vq))
		return (false);
	vq_kick_disable(vq);
	return (true);
}

static void *
balloon_worker(void *arg)
{
	struct pci_balloon_softc *sc = arg;
	struct vm_balloon_state state;
	struct timespec now, next;
	uint32_t target;
	unsigned int q;

	pthread_mutex_lock(&sc->mtx);
	clock_gettime(CLOCK_MONOTONIC, &next);
	for (;;) {
		clock_gettime(CLOCK_MONOTONIC, &now);
		if (timespeccmp(&now, &next, >=)) {
			balloon_poll_stats(sc);
			state = (struct vm_balloon_state){ .operation = VM_BALLOON_GET };
			if (vm_balloon_ctl(sc->vs.vs_pi->pi_vmctx, &state) == 0 && state.enabled) {
				target = state.target >> BALLOON_PAGESHIFT;
				if (target != sc->target) {
					sc->target = target;
					sc->config.num_pages = htole32(target);
					sc->vs.vs_config_generation++;
					if (vi_driver_ready(&sc->vs))
						vi_interrupt(&sc->vs, VIRTIO_PCI_ISR_CONFIG,
						    sc->vs.vs_msix_cfg_idx);
				}
			}
			next = now;
			next.tv_sec++;
		}
		if (!vi_driver_ready(&sc->vs))
			sc->pending = 0;
		for (q = 0; q < BALLOON_QUEUES && vi_driver_ready(&sc->vs); q++) {
			if ((sc->pending & (1U << q)) != 0 && !balloon_drain(sc, q))
				sc->pending &= ~(1U << q);
		}
		if (!vi_driver_ready(&sc->vs))
			sc->pending = 0;
		if (sc->pending == 0)
			pthread_cond_timedwait(&sc->cv, &sc->mtx, &next);
		else {
			pthread_mutex_unlock(&sc->mtx);
			pthread_mutex_lock(&sc->mtx);
		}
	}
}

static void
balloon_notify(void *arg, struct vqueue_info *vq)
{
	struct pci_balloon_softc *sc = arg;

	vq_kick_disable(vq);
	sc->pending |= 1U << vq->vq_num;
	pthread_cond_signal(&sc->cv);
}

static void
balloon_reset(void *arg)
{
	struct pci_balloon_softc *sc = arg;
	struct vm_balloon_state state = { .operation = VM_BALLOON_SET_ACTUAL };
	struct vm_balloon_stats stats = { .operation = VM_BALLOON_STATS_CLEAR };

	memset(&sc->config, 0, sizeof(sc->config));
	if (balloon_stats)
		(void)vm_balloon_stats(sc->vs.vs_pi->pi_vmctx, &stats);
	sc->stats_held = false;
	(void)vm_balloon_ctl(sc->vs.vs_pi->pi_vmctx, &state);
	sc->config.num_pages = htole32(sc->target);
	sc->pending = 0;
	vi_reset_dev(&sc->vs);
}

static int
balloon_cfgread(void *arg, int offset, int size, uint32_t *value)
{
	struct pci_balloon_softc *sc = arg;

	if (offset < 0 || size < 1 || size > 4 ||
	    (size_t)offset + size > sizeof(sc->config))
		return (1);
	*value = 0;
	memcpy(value, (uint8_t *)&sc->config + offset, size);
	return (0);
}

static int
balloon_cfgwrite(void *arg, int offset, int size, uint32_t value)
{
	struct pci_balloon_softc *sc = arg;
	struct vm_balloon_state state = { .operation = VM_BALLOON_SET_ACTUAL };
	uint32_t previous = sc->config.actual;

	if (size < 1 || size > 4 ||
	    !((offset >= 4 && offset <= 8 - size) ||
	    (offset >= 12 && offset <= 16 - size)))
		return (1);
	memcpy((uint8_t *)&sc->config + offset, &value, size);
	if (offset < 8) {
		state.actual = (uint64_t)le32toh(sc->config.actual) << BALLOON_PAGESHIFT;
		if (vm_balloon_ctl(sc->vs.vs_pi->pi_vmctx, &state) != 0) {
			sc->config.actual = previous;
			return (1);
		}
	}
	return (0);
}

static struct virtio_consts balloon_consts = {
	.vc_name = "virtio-balloon",
	.vc_nvq = BALLOON_QUEUES,
	.vc_cfgsize = sizeof(struct balloon_config),
	.vc_reset = balloon_reset,
	.vc_qnotify = balloon_notify,
	.vc_cfgread = balloon_cfgread,
	.vc_cfgwrite = balloon_cfgwrite,
	.vc_hv_caps = VIRTIO_F_VERSION_1 | VIRTIO_RING_F_INDIRECT_DESC |
	    VIRTIO_RING_F_EVENT_IDX | BALLOON_F_MUST_TELL_HOST |
	    BALLOON_F_DEFLATE_ON_OOM | BALLOON_F_PAGE_POISON,
};

static int
balloon_init(struct pci_devinst *pi, nvlist_t *nvl __unused)
{
	struct pci_balloon_softc *sc;
	struct vm_balloon_state state = { .operation = VM_BALLOON_INIT };
	pthread_condattr_t attr;
	pthread_t thread;
	int error, i;

	if ((vm_get_memflags(pi->pi_vmctx) & VM_MEM_F_WIRED) != 0)
		return (EINVAL);
	sc = calloc(1, sizeof(*sc));
	if (sc == NULL)
		return (ENOMEM);
	error = pthread_mutex_init(&sc->mtx, NULL);
	if (error != 0)
		goto free_sc;
	error = pthread_condattr_init(&attr);
	if (error != 0)
		goto free_mtx;
	error = pthread_condattr_setclock(&attr, CLOCK_MONOTONIC);
	if (error == 0)
		error = pthread_cond_init(&sc->cv, &attr);
	pthread_condattr_destroy(&attr);
	if (error != 0)
		goto free_mtx;
	if (balloon_reporting)
		balloon_consts.vc_hv_caps |= BALLOON_F_REPORTING;
	if (balloon_stats)
		balloon_consts.vc_hv_caps |= BALLOON_F_STATS_VQ;
	sc->target = balloon_target;
	sc->config.num_pages = htole32(sc->target);
	state.target = (uint64_t)sc->target << BALLOON_PAGESHIFT;
	if (vm_balloon_ctl(pi->pi_vmctx, &state) != 0) {
		error = errno;
		goto free_cond;
	}
	vi_softc_linkup(&sc->vs, &balloon_consts, sc, pi, sc->queues);
	sc->vs.vs_mtx = &sc->mtx;
	for (i = 0; i < BALLOON_STATS; i++)
		sc->queues[i].vq_qsize = BALLOON_RING;
	if (balloon_stats || balloon_reporting)
		sc->queues[BALLOON_STATS].vq_qsize = BALLOON_RING;
	if (balloon_reporting) {
		if (balloon_stats)
			sc->queues[BALLOON_REPORT_WITH_STATS].vq_qsize = BALLOON_RING;
		sc->queues[BALLOON_REPORT_SPEC].vq_qsize = BALLOON_RING;
	}
	pci_set_cfgdata16(pi, PCIR_VENDOR, VIRTIO_VENDOR);
	pci_set_cfgdata16(pi, PCIR_DEVICE, 0x1040 + VIRTIO_ID_BALLOON);
	pci_set_cfgdata8(pi, PCIR_CLASS, PCIC_MEMORY);
	pci_set_cfgdata8(pi, PCIR_REVID, 1);
	pci_set_cfgdata16(pi, PCIR_SUBVEND_0, VIRTIO_VENDOR);
	pci_set_cfgdata16(pi, PCIR_SUBDEV_0, VIRTIO_ID_BALLOON);
	if (vi_intr_init(&sc->vs, 1, fbsdrun_virtio_msix()) != 0 ||
	    vi_set_modern_bar(&sc->vs, 0) != 0) {
		error = EINVAL;
		goto free_cv;
	}
	error = pthread_create(&thread, NULL, balloon_worker, sc);
	if (error != 0)
		goto free_cv;
	pthread_set_name_np(thread, "virtio-balloon");
	pthread_detach(thread);
	return (0);

free_cv:
	pi->pi_arg = NULL;
	pthread_mutex_destroy(&sc->vs.vs_isr_mtx);
free_cond:
	pthread_cond_destroy(&sc->cv);
free_mtx:
	pthread_mutex_destroy(&sc->mtx);
free_sc:
	free(sc);
	return (error);
}

static const struct pci_devemu pci_de_balloon = {
	.pe_emu = "virtio-balloon",
	.pe_init = balloon_init,
	.pe_legacy_config = pci_parse_legacy_config,
	.pe_cfgread = vi_pci_modern_cfgread,
	.pe_cfgwrite = vi_pci_modern_cfgwrite,
	.pe_barread = vi_pci_modern_read,
	.pe_barwrite = vi_pci_modern_write,
};
PCI_EMUL_SET(pci_de_balloon);
