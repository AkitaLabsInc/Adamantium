/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/param.h>
#include <sys/endian.h>
#include <sys/uio.h>

#include <dev/virtio/pci/virtio_pci_modern_var.h>

#include <pthread.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "bhyverun.h"
#include "debug.h"
#include "pci_emul.h"
#include "virtio.h"

/* Offsets of the VirtIO capabilities within the configuration BAR. */
#define	VI_MODERN_COMMON	0x00
#define	VI_MODERN_ISR		0x40
#define	VI_MODERN_NOTIFY	0x44
#define	VI_MODERN_DEVICE	0x100

static int
vi_add_modern_cap(struct virtio_softc *vs, uint8_t type, uint32_t offset,
    uint32_t length)
{
	struct virtio_pci_notify_cap notify = { 0 };
	struct virtio_pci_cap *cap = &notify.cap;

	cap->cap_vndr = PCIY_VENDOR;
	cap->cap_len = type == VIRTIO_PCI_CAP_NOTIFY_CFG ? sizeof(notify) :
	    sizeof(*cap);
	cap->cfg_type = type;
	cap->bar = vs->vs_modern_bar;
	cap->offset = htole32(offset);
	cap->length = htole32(length);
	/* A single notification address accepts the queue index as its value. */
	return (pci_emul_add_capability(vs->vs_pi, (u_char *)&notify,
	    cap->cap_len));
}

int
vi_set_modern_bar(struct virtio_softc *vs, int barnum)
{
	struct virtio_pci_cfg_cap cfg = { 0 };
	struct virtio_consts *vc = vs->vs_vc;
	int error, i;

	vs->vs_modern_bar = barnum;
	for (i = 0; i < vc->vc_nvq; i++)
		vs->vs_queues[i].vq_maxsize = vs->vs_queues[i].vq_qsize;
	VS_LOCK(vs);
	vi_reset_dev(vs);
	VS_UNLOCK(vs);

	pci_emul_alloc_bar(vs->vs_pi, barnum, PCIBAR_MEM32,
	    VI_MODERN_DEVICE + vc->vc_cfgsize);
	if (vi_add_modern_cap(vs, VIRTIO_PCI_CAP_COMMON_CFG, VI_MODERN_COMMON,
	    sizeof(struct virtio_pci_common_cfg)) != 0 ||
	    vi_add_modern_cap(vs, VIRTIO_PCI_CAP_ISR_CFG, VI_MODERN_ISR, 1) != 0 ||
	    vi_add_modern_cap(vs, VIRTIO_PCI_CAP_NOTIFY_CFG, VI_MODERN_NOTIFY,
	    2) != 0 ||
	    (vc->vc_cfgsize != 0 && vi_add_modern_cap(vs,
	    VIRTIO_PCI_CAP_DEVICE_CFG, VI_MODERN_DEVICE, vc->vc_cfgsize) != 0))
		return (-1);

	cfg.cap.cap_vndr = PCIY_VENDOR;
	cfg.cap.cap_len = sizeof(cfg);
	cfg.cap.cfg_type = VIRTIO_PCI_CAP_PCI_CFG;
	error = pci_emul_add_capability(vs->vs_pi, (u_char *)&cfg, sizeof(cfg));
	if (error == 0)
		vs->vs_pci_cfg_capoff = vs->vs_pi->pi_prevcap;
	return (error);
}

/* The caller holds the virtio device lock. */
void
vi_needs_reset(struct virtio_softc *vs)
{
	bool ready;

	if ((vs->vs_status & VIRTIO_CONFIG_S_NEEDS_RESET) != 0)
		return;
	ready = vi_driver_ready(vs);
	vs->vs_status |= VIRTIO_CONFIG_S_NEEDS_RESET;
	if (ready)
		vi_interrupt(vs, VIRTIO_PCI_ISR_CONFIG, vs->vs_msix_cfg_idx);
}

bool
vi_modern_vq_map(struct virtio_softc *vs, struct vqueue_info *vq)
{
	struct vmctx *ctx = vs->vs_pi->pi_vmctx;
	struct vring_avail *avail;
	struct vring_desc *desc;
	struct vring_used *used;
	size_t avail_size, desc_size, used_size;

	if (vq->vq_qsize == 0 ||
	    !powerof2(vq->vq_qsize) || vq->vq_qsize > vq->vq_maxsize ||
	    vq->vq_desc_gpa % VRING_DESC_ALIGN_SIZE != 0 ||
	    vq->vq_avail_gpa % VRING_AVAIL_ALIGN_SIZE != 0 ||
	    vq->vq_used_gpa % VRING_USED_ALIGN_SIZE != 0)
		return (false);

	desc_size = (size_t)vq->vq_qsize * sizeof(struct vring_desc);
	avail_size = sizeof(struct vring_avail) +
	    (size_t)vq->vq_qsize * sizeof(uint16_t);
	used_size = sizeof(struct vring_used) +
	    (size_t)vq->vq_qsize * sizeof(struct vring_used_elem);
	if ((vs->vs_negotiated_caps & VIRTIO_RING_F_EVENT_IDX) != 0) {
		avail_size += sizeof(uint16_t);
		used_size += sizeof(uint16_t);
	}

	desc = paddr_guest2host(ctx, vq->vq_desc_gpa, desc_size);
	avail = paddr_guest2host(ctx, vq->vq_avail_gpa, avail_size);
	used = paddr_guest2host(ctx, vq->vq_used_gpa, used_size);
	if (desc == NULL || avail == NULL || used == NULL)
		return (false);
	vq->vq_desc = desc;
	vq->vq_avail = avail;
	vq->vq_used = used;
	return (true);
}

static void
vi_modern_vq_enable(struct virtio_softc *vs, struct vqueue_info *vq)
{
	if (vq_ring_ready(vq))
		return;
	if ((vs->vs_status & VIRTIO_CONFIG_S_FEATURES_OK) == 0 ||
	    !vi_modern_vq_map(vs, vq))
		goto invalid;

	vq->vq_last_avail = 0;
	vq->vq_next_used = 0;
	vq->vq_save_used = 0;
	vq->vq_flags = VQ_ALLOC;
	return;

invalid:
	EPRINTLN("%s: invalid configuration for queue %u", vs->vs_vc->vc_name,
	    vq->vq_num);
	vi_needs_reset(vs);
}

static uint32_t
vi_modern_common_read(struct virtio_softc *vs, uint64_t offset, int size)
{
	struct virtio_pci_common_cfg cfg = { 0 };
	struct vqueue_info *vq;
	uint32_t value = 0;

	cfg.device_feature_select = vs->vs_device_feature_select;
	if (vs->vs_device_feature_select < 2)
		cfg.device_feature = vs->vs_vc->vc_hv_caps >>
		    (32 * vs->vs_device_feature_select);
	cfg.guest_feature_select = vs->vs_driver_feature_select;
	if (vs->vs_driver_feature_select < 2)
		cfg.guest_feature = vs->vs_negotiated_caps >>
		    (32 * vs->vs_driver_feature_select);
	cfg.msix_config = vs->vs_msix_cfg_idx;
	cfg.num_queues = vs->vs_vc->vc_nvq;
	cfg.device_status = vs->vs_status;
	cfg.config_generation = vs->vs_config_generation;
	cfg.queue_select = vs->vs_curq;
	cfg.queue_msix_vector = VIRTIO_MSI_NO_VECTOR;
	if (vs->vs_curq < vs->vs_vc->vc_nvq) {
		vq = &vs->vs_queues[vs->vs_curq];
		cfg.queue_size = vq->vq_qsize;
		cfg.queue_msix_vector = vq->vq_msix_idx;
		cfg.queue_enable = vq_ring_ready(vq) != 0;
		cfg.queue_desc_lo = vq->vq_desc_gpa;
		cfg.queue_desc_hi = vq->vq_desc_gpa >> 32;
		cfg.queue_avail_lo = vq->vq_avail_gpa;
		cfg.queue_avail_hi = vq->vq_avail_gpa >> 32;
		cfg.queue_used_lo = vq->vq_used_gpa;
		cfg.queue_used_hi = vq->vq_used_gpa >> 32;
	}
	/* All bhyve architectures and modern VirtIO registers are little-endian. */
	memcpy(&value, (const char *)&cfg + offset, size);
	return (value);
}

static void
vi_modern_set_status(struct virtio_softc *vs, uint8_t status)
{
	struct virtio_consts *vc = vs->vs_vc;

	if (status == 0) {
		vi_request_reset(vs);
		return;
	}
	/* The driver only adds status bits until it resets the device. */
	status |= vs->vs_status;
	if ((status & VIRTIO_CONFIG_S_FEATURES_OK) != 0 &&
	    (vs->vs_status & VIRTIO_CONFIG_S_FEATURES_OK) == 0) {
		if ((vs->vs_negotiated_caps & VIRTIO_F_VERSION_1) == 0 ||
		    (vs->vs_negotiated_caps & ~vc->vc_hv_caps) != 0)
			status &= ~VIRTIO_CONFIG_S_FEATURES_OK;
		else if (vc->vc_apply_features != NULL) {
			vc->vc_apply_features(vs, vs->vs_negotiated_caps);
			if ((vs->vs_status & VIRTIO_CONFIG_S_NEEDS_RESET) != 0) {
				status |= VIRTIO_CONFIG_S_NEEDS_RESET;
				status &= ~VIRTIO_CONFIG_S_FEATURES_OK;
			}
		}
	}
	if ((status & VIRTIO_CONFIG_S_FEATURES_OK) == 0)
		status &= ~VIRTIO_CONFIG_STATUS_DRIVER_OK;
	vs->vs_status = status;
}

static uint16_t
vi_modern_msix_vector(struct virtio_softc *vs, uint16_t vector)
{

	if (vector >= vs->vs_pi->pi_msix.table_count)
		return (VIRTIO_MSI_NO_VECTOR);
	return (vector);
}

static void
vi_modern_write_gpa(uint64_t *gpa, uint32_t value, bool high)
{
	unsigned int shift = high ? 32 : 0;

	*gpa = (*gpa & ~((uint64_t)UINT32_MAX << shift)) |
	    ((uint64_t)value << shift);
}

static void
vi_modern_common_write(struct virtio_softc *vs, uint64_t offset, int size,
    uint32_t value)
{
	struct vqueue_info *vq;
	unsigned int shift;

	switch (offset) {
	case VIRTIO_PCI_COMMON_DFSELECT:
		if (size == 4)
			vs->vs_device_feature_select = value;
		return;
	case VIRTIO_PCI_COMMON_GFSELECT:
		if (size == 4)
			vs->vs_driver_feature_select = value;
		return;
	case VIRTIO_PCI_COMMON_GF:
		if (size == 4 && vs->vs_driver_feature_select < 2 &&
		    (vs->vs_status & VIRTIO_CONFIG_S_FEATURES_OK) == 0) {
			shift = 32 * vs->vs_driver_feature_select;
			vs->vs_negotiated_caps &= ~((uint64_t)UINT32_MAX << shift);
			vs->vs_negotiated_caps |= (uint64_t)value << shift;
		}
		return;
	case VIRTIO_PCI_COMMON_MSIX:
		if (size == 2)
			vs->vs_msix_cfg_idx = vi_modern_msix_vector(vs, value);
		return;
	case VIRTIO_PCI_COMMON_STATUS:
		if (size == 1)
			vi_modern_set_status(vs, value);
		return;
	case VIRTIO_PCI_COMMON_Q_SELECT:
		if (size == 2)
			vs->vs_curq = value;
		return;
	default:
		break;
	}

	if (vs->vs_curq >= vs->vs_vc->vc_nvq)
		return;
	vq = &vs->vs_queues[vs->vs_curq];
	if (offset == VIRTIO_PCI_COMMON_Q_MSIX && size == 2) {
		vq->vq_msix_idx = vi_modern_msix_vector(vs, value);
		return;
	}
	if (vq_ring_ready(vq))
		return;
	if (offset == VIRTIO_PCI_COMMON_Q_SIZE && size == 2) {
		if (value != 0 && powerof2(value) && value <= vq->vq_maxsize)
			vq->vq_qsize = value;
		return;
	}
	if (offset == VIRTIO_PCI_COMMON_Q_ENABLE && size == 2) {
		if (value == 1)
			vi_modern_vq_enable(vs, vq);
		return;
	}
	if (size != 4)
		return;
	switch (offset) {
	case VIRTIO_PCI_COMMON_Q_DESCLO:
	case VIRTIO_PCI_COMMON_Q_DESCHI:
		vi_modern_write_gpa(&vq->vq_desc_gpa, value,
		    offset == VIRTIO_PCI_COMMON_Q_DESCHI);
		break;
	case VIRTIO_PCI_COMMON_Q_AVAILLO:
	case VIRTIO_PCI_COMMON_Q_AVAILHI:
		vi_modern_write_gpa(&vq->vq_avail_gpa, value,
		    offset == VIRTIO_PCI_COMMON_Q_AVAILHI);
		break;
	case VIRTIO_PCI_COMMON_Q_USEDLO:
	case VIRTIO_PCI_COMMON_Q_USEDHI:
		vi_modern_write_gpa(&vq->vq_used_gpa, value,
		    offset == VIRTIO_PCI_COMMON_Q_USEDHI);
		break;
	default:
		break;
	}
}

uint64_t
vi_pci_modern_read(struct pci_devinst *pi, int baridx, uint64_t offset,
    int size)
{
	struct virtio_softc *vs = pi->pi_arg;
	struct virtio_consts *vc = vs->vs_vc;
	uint32_t value = UINT32_MAX;

	if ((vs->vs_flags & VIRTIO_USE_MSIX) != 0 &&
	    (baridx == pci_msix_table_bar(pi) || baridx == pci_msix_pba_bar(pi)))
		return (pci_emul_msix_tread(pi, offset, size));
	if (baridx != vs->vs_modern_bar ||
	    (size != 1 && size != 2 && size != 4))
		return (value);

	VS_LOCK(vs);
	if (offset < sizeof(struct virtio_pci_common_cfg) &&
	    (uint64_t)size <= sizeof(struct virtio_pci_common_cfg) - offset) {
		value = vi_modern_common_read(vs, offset, size);
	} else if (offset == VI_MODERN_ISR && size == 1) {
		value = vi_read_isr(vs);
	} else if (offset >= VI_MODERN_DEVICE && vc->vc_cfgread != NULL &&
	    offset - VI_MODERN_DEVICE < vc->vc_cfgsize &&
	    (uint64_t)size <= vc->vc_cfgsize - (offset - VI_MODERN_DEVICE)) {
		value = 0;
		if (vc->vc_cfgread(vs, offset - VI_MODERN_DEVICE, size, &value) != 0)
			value = UINT32_MAX;
	}
	VS_UNLOCK(vs);
	return (value);
}

void
vi_pci_modern_write(struct pci_devinst *pi, int baridx, uint64_t offset,
    int size, uint64_t value)
{
	struct virtio_softc *vs = pi->pi_arg;
	struct virtio_consts *vc = vs->vs_vc;
	struct vqueue_info *vq;

	if ((vs->vs_flags & VIRTIO_USE_MSIX) != 0 &&
	    (baridx == pci_msix_table_bar(pi) || baridx == pci_msix_pba_bar(pi))) {
		pci_emul_msix_twrite(pi, offset, size, value);
		return;
	}
	if (baridx != vs->vs_modern_bar ||
	    (size != 1 && size != 2 && size != 4))
		return;
	value &= (UINT64_C(1) << (8 * size)) - 1;

	VS_LOCK(vs);
	if (vs->vs_resetting) {
		VS_UNLOCK(vs);
		return;
	}
	if (offset < sizeof(struct virtio_pci_common_cfg) &&
	    (uint64_t)size <= sizeof(struct virtio_pci_common_cfg) - offset) {
		vi_modern_common_write(vs, offset, size, value);
	} else if (offset == VI_MODERN_NOTIFY && size == 2 &&
	    value < (uint64_t)vc->vc_nvq && vi_driver_ready(vs)) {
		vq = &vs->vs_queues[value];
		if (vq_ring_ready(vq)) {
			if (vq->vq_notify != NULL)
				vq->vq_notify(vs, vq);
			else if (vc->vc_qnotify != NULL)
				vc->vc_qnotify(vs, vq);
		}
	} else if (offset >= VI_MODERN_DEVICE && vc->vc_cfgwrite != NULL &&
	    offset - VI_MODERN_DEVICE < vc->vc_cfgsize &&
	    (uint64_t)size <= vc->vc_cfgsize - (offset - VI_MODERN_DEVICE)) {
		vc->vc_cfgwrite(vs, offset - VI_MODERN_DEVICE, size, value);
	}
	VS_UNLOCK(vs);
}

/*
 * The PCI configuration capability is an alternate window into the modern
 * BAR.  Other PCI configuration accesses retain the normal emulation path.
 */
static bool
vi_modern_cfg_window(struct virtio_softc *vs, int bytes, uint32_t *offset,
    uint32_t *length)
{
	struct pci_devinst *pi = vs->vs_pi;
	int capoff = vs->vs_pci_cfg_capoff;

	*offset = pci_get_cfgdata32(pi, capoff + VIRTIO_PCI_CAP_OFFSET);
	*length = pci_get_cfgdata32(pi, capoff + VIRTIO_PCI_CAP_LENGTH);
	return (pci_get_cfgdata8(pi, capoff + VIRTIO_PCI_CAP_BAR) ==
	    vs->vs_modern_bar && (*length == 1 || *length == 2 || *length == 4) &&
	    *length <= (uint32_t)bytes && *offset % *length == 0);
}

int
vi_pci_modern_cfgread(struct pci_devinst *pi, int offset, int bytes,
    uint32_t *value)
{
	struct virtio_softc *vs = pi->pi_arg;
	uint32_t baroff, length;

	if (vs->vs_pci_cfg_capoff == 0 || bytes <= 0 ||
	    (bytes != 1 && bytes != 2 && bytes != 4) ||
	    offset != vs->vs_pci_cfg_capoff +
	    offsetof(struct virtio_pci_cfg_cap, pci_cfg_data))
		return (1);
	*value = UINT32_MAX;
	if (vi_modern_cfg_window(vs, bytes, &baroff, &length))
		*value = vi_pci_modern_read(pi, vs->vs_modern_bar, baroff, length);
	return (0);
}

int
vi_pci_modern_cfgwrite(struct pci_devinst *pi, int offset, int bytes,
    uint32_t value)
{
	struct virtio_softc *vs = pi->pi_arg;
	int rel;
	uint32_t baroff, length;
	int i;

	if (vs->vs_pci_cfg_capoff == 0 || bytes <= 0 || offset < 0)
		return (1);
	rel = offset - vs->vs_pci_cfg_capoff;
	if (rel < 0)
		return (1);
	if (rel == VIRTIO_PCI_CAP_BAR) {
		if (bytes != 1)
			return (1);
		pci_set_cfgdata8(pi, offset, value);
		return (0);
	}
	if (rel >= VIRTIO_PCI_CAP_OFFSET &&
	    rel <= (int)sizeof(struct virtio_pci_cap) - bytes) {
		for (i = 0; i < bytes; i++)
			pci_set_cfgdata8(pi, offset + i, value >> (8 * i));
		return (0);
	}
	if (rel == offsetof(struct virtio_pci_cfg_cap, pci_cfg_data)) {
		if (bytes != 1 && bytes != 2 && bytes != 4)
			return (1);
		if (vi_modern_cfg_window(vs, bytes, &baroff, &length))
			vi_pci_modern_write(pi, vs->vs_modern_bar, baroff, length,
			    value);
		return (0);
	}
	return (1);
}
