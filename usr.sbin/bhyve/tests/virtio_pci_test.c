/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/param.h>
#include <sys/endian.h>
#include <sys/ioctl.h>

#include <dev/virtio/pci/virtio_pci_modern_var.h>

#undef NDEBUG
#include <assert.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static int input_ioctl(int, unsigned long, ...);
#define ioctl input_ioctl
#include "../pci_virtio_input.c"
#undef ioctl
#undef DPRINTF
#undef WPRINTF
#include "../pci_virtio_block.c"
#undef DPRINTF
#undef WPRINTF
#include "../pci_virtio_net.c"

#undef DPRINTF
#undef WPRINTF
#include <sys/socket.h>
#include <sys/uio.h>

static ssize_t console_send(int, const void *, size_t, int);
static ssize_t console_recv(int, void *, size_t, int);
static ssize_t console_readv(int, const struct iovec *, int);
#define send console_send
#define recv console_recv
#define readv console_readv
#include "../pci_virtio_console.c"
#undef send
#undef recv
#undef readv

/* Guest RAM, PCI config space, and interrupts for the transport tests. */
static _Alignas(16) uint8_t guest_mem[0x20000];
static _Atomic unsigned int interrupts;
static unsigned int event_enables;
int raw_stdio;

void *
paddr_guest2host(struct vmctx *ctx __unused, uintptr_t gpa, size_t len)
{

	if (gpa >= sizeof(guest_mem) || len > sizeof(guest_mem) - gpa)
		return (NULL);
	return (&guest_mem[gpa]);
}

void
pci_emul_alloc_bar(struct pci_devinst *pi, int idx, enum pcibar_type type,
    uint64_t size)
{

	pi->pi_bar[idx].type = type;
	pi->pi_bar[idx].size = size;
}

int
pci_emul_add_capability(struct pci_devinst *pi, u_char *cap, int len)
{
	int offset = pi->pi_capend == 0 ? 0x40 : pi->pi_capend + 1;

	assert(offset + roundup2(len, 4) <= (int)sizeof(pi->pi_cfgdata));
	if (pi->pi_capend == 0)
		pci_set_cfgdata8(pi, PCIR_CAP_PTR, offset);
	else
		pci_set_cfgdata8(pi, pi->pi_prevcap + 1, offset);
	memcpy(pi->pi_cfgdata + offset, cap, len);
	pi->pi_prevcap = offset;
	pi->pi_capend = offset + roundup2(len, 4) - 1;
	return (0);
}

int
pci_emul_add_msicap(struct pci_devinst *pi __unused, int count __unused)
{

	return (0);
}

int
pci_emul_add_msixcap(struct pci_devinst *pi, int count, int bar)
{

	pi->pi_msix.table_count = count;
	pi->pi_msix.table_bar = bar;
	pi->pi_msix.pba_bar = bar;
	return (0);
}

int
pci_msix_enabled(struct pci_devinst *pi)
{

	return (pi->pi_msix.enabled);
}

int
pci_msix_table_bar(struct pci_devinst *pi)
{

	return (pi->pi_msix.table_bar);
}

int
pci_msix_pba_bar(struct pci_devinst *pi)
{

	return (pi->pi_msix.pba_bar);
}

uint64_t
pci_emul_msix_tread(struct pci_devinst *pi __unused, uint64_t offset __unused,
    int size __unused)
{

	return (0);
}

int
pci_emul_msix_twrite(struct pci_devinst *pi __unused, uint64_t offset __unused,
    int size __unused, uint64_t value __unused)
{

	return (0);
}

void
pci_generate_msi(struct pci_devinst *pi __unused, int msg __unused)
{
}

void
pci_generate_msix(struct pci_devinst *pi __unused, int msg __unused)
{

	interrupts++;
}

void
pci_lintr_request(struct pci_devinst *pi __unused)
{
}

void
pci_lintr_assert(struct pci_devinst *pi __unused)
{

	interrupts++;
}

void
pci_lintr_deassert(struct pci_devinst *pi __unused)
{
}

/* Stubs for host services used by the input backend. */
int
fbsdrun_virtio_msix(void)
{

	return (1);
}

const char *
get_config_value_node(const nvlist_t *nvl __unused, const char *name __unused)
{

	return (NULL);
}

bool
get_config_bool_node_default(const nvlist_t *nvl __unused,
    const char *name __unused, bool def)
{
	return (def);
}

/* The block frontend test controls completion order in both virtqueues. */
const struct config_option_set blockif_config_option_set = { 0 };
static struct blockif_req *submitted[4];
static int nsubmitted;

int
blockif_read(struct blockif_ctxt *bc __unused, struct blockif_req *req)
{
	assert(nsubmitted < (int)nitems(submitted));
	submitted[nsubmitted++] = req;
	return (0);
}

int
blockif_write(struct blockif_ctxt *bc, struct blockif_req *req)
{
	return (blockif_read(bc, req));
}

int
blockif_delete(struct blockif_ctxt *bc, struct blockif_req *req)
{
	return (blockif_read(bc, req));
}

int
blockif_flush(struct blockif_ctxt *bc, struct blockif_req *req)
{
	return (blockif_read(bc, req));
}

int
blockif_legacy_config(nvlist_t *nvl __unused, const char *opts __unused)
{
	return (0);
}

struct blockif_ctxt *
blockif_open_queues(nvlist_t *nvl __unused, const char *ident __unused,
    unsigned int queues __unused)
{
	return (NULL);
}

int
blockif_add_boot_device(struct pci_devinst *const pi __unused,
    struct blockif_ctxt *const bc __unused)
{
	return (0);
}

int
blockif_close(struct blockif_ctxt *bc __unused)
{
	return (0);
}

off_t
blockif_size(struct blockif_ctxt *bc __unused)
{
	return (0);
}

int
blockif_sectsz(struct blockif_ctxt *bc __unused)
{
	return (512);
}

void
blockif_psectsz(struct blockif_ctxt *bc __unused, int *size, int *off)
{
	*size = 512;
	*off = 0;
}

int
blockif_candelete(struct blockif_ctxt *bc __unused)
{
	return (1);
}

int
blockif_is_ro(struct blockif_ctxt *bc __unused)
{
	return (0);
}

int
blockif_register_resize_callback(struct blockif_ctxt *bc __unused,
    blockif_resize_cb *cb __unused, void *arg __unused)
{
	return (0);
}

void
set_config_value_node(nvlist_t *nvl __unused, const char *key __unused,
    const char *value __unused)
{
}

int
pci_parse_legacy_config(nvlist_t *nvl __unused, const char *opts __unused)
{

	return (0);
}

struct mevent *
mevent_add(int fd __unused, enum ev_type type __unused,
    void (*func)(int, enum ev_type, void *) __unused, void *arg __unused)
{

	return (NULL);
}

int
mevent_enable(struct mevent *evp __unused)
{

	event_enables++;
	return (0);
}

int
mevent_disable(struct mevent *evp __unused)
{

	return (0);
}

nvlist_t *
create_relative_config_node(nvlist_t *parent __unused, const char *path __unused)
{
	return (NULL);
}

nvlist_t *
find_relative_config_node(nvlist_t *parent __unused, const char *path __unused)
{
	return (NULL);
}

struct mevent *
mevent_add_disabled(int fd __unused, enum ev_type type __unused,
    void (*func)(int, enum ev_type, void *) __unused, void *arg __unused)
{
	return (NULL);
}

int
mevent_delete_close(struct mevent *evp __unused)
{
	return (0);
}

static int
input_ioctl(int fd __unused, unsigned long cmd, ...)
{
	struct input_absinfo *abs;
	va_list ap;
	void *data;

	va_start(ap, cmd);
	data = va_arg(ap, void *);
	va_end(ap);
	if (cmd == EVIOCGBIT(EV_ABS, howmany(ABS_CNT, sizeof(long) * 8) *
	    sizeof(long))) {
		((uint8_t *)data)[0] = (1 << ABS_X) | (1 << ABS_Y);
		return (0);
	}
	if (cmd == EVIOCGABS(ABS_X)) {
		abs = data;
		*abs = (struct input_absinfo){ .minimum = -32768,
		    .maximum = 32767, .fuzz = 2, .flat = 16, .resolution = 4 };
		return (0);
	}
	return (-1);
}

static struct pci_vtinput_softc sc;
static struct pci_devinst pi;
static bool input_initialized;

/* Device register offsets defined by the PCI transport capability. */
static uint32_t common, devcfg, notify;

static uint32_t
find_cap(uint8_t type)
{
	int cap;

	for (cap = pci_get_cfgdata8(&pi, PCIR_CAP_PTR); cap != 0;
	    cap = pci_get_cfgdata8(&pi, cap + 1)) {
		if (pci_get_cfgdata8(&pi, cap + VIRTIO_PCI_CAP_CFG_TYPE) == type)
			return (cap);
	}
	assert(0);
}

static void
fixture_init(void)
{
	if (input_initialized)
		pthread_mutex_destroy(&sc.vsc_vs.vs_isr_mtx);
	memset(guest_mem, 0, sizeof(guest_mem));
	memset(&pi, 0, sizeof(pi));
	memset(&sc, 0, sizeof(sc));
	interrupts = event_enables = 0;
	vi_softc_linkup(&sc.vsc_vs, &vtinput_vi_consts, &sc, &pi, sc.vsc_queues);
	input_initialized = true;
	sc.vsc_queues[VTINPUT_EVENTQ].vq_qsize = VTINPUT_RINGSZ;
	sc.vsc_queues[VTINPUT_EVENTQ].vq_notify = pci_vtinput_notify_eventq;
	sc.vsc_queues[VTINPUT_STATUSQ].vq_qsize = VTINPUT_RINGSZ;
	sc.vsc_queues[VTINPUT_STATUSQ].vq_notify = pci_vtinput_notify_statusq;
	assert(vi_intr_init(&sc.vsc_vs, 1, 1) == 0);
	assert(vi_set_modern_bar(&sc.vsc_vs, 0) == 0);
	common = pci_get_cfgdata32(&pi, find_cap(VIRTIO_PCI_CAP_COMMON_CFG) +
	    VIRTIO_PCI_CAP_OFFSET);
	devcfg = pci_get_cfgdata32(&pi, find_cap(VIRTIO_PCI_CAP_DEVICE_CFG) +
	    VIRTIO_PCI_CAP_OFFSET);
	notify = pci_get_cfgdata32(&pi, find_cap(VIRTIO_PCI_CAP_NOTIFY_CFG) +
	    VIRTIO_PCI_CAP_OFFSET);
}

static uint32_t
reg_read(int offset, int size)
{

	return (vi_pci_modern_read(&pi, 0, common + offset, size));
}

static void
reg_write(int offset, int size, uint32_t value)
{

	vi_pci_modern_write(&pi, 0, common + offset, size, value);
}

static void
negotiate(void)
{
	reg_write(VIRTIO_PCI_COMMON_GFSELECT, 4, 1);
	reg_write(VIRTIO_PCI_COMMON_GF, 4, 1);
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, VIRTIO_CONFIG_STATUS_ACK |
	    VIRTIO_CONFIG_STATUS_DRIVER | VIRTIO_CONFIG_S_FEATURES_OK);
	assert(reg_read(VIRTIO_PCI_COMMON_STATUS, 1) & VIRTIO_CONFIG_S_FEATURES_OK);
}

static void
enable_eventq(void)
{
	reg_write(VIRTIO_PCI_COMMON_Q_SELECT, 2, VTINPUT_EVENTQ);
	reg_write(VIRTIO_PCI_COMMON_Q_SIZE, 2, 8);
	reg_write(VIRTIO_PCI_COMMON_Q_DESCLO, 4, 0x1000);
	reg_write(VIRTIO_PCI_COMMON_Q_AVAILLO, 4, 0x3000);
	reg_write(VIRTIO_PCI_COMMON_Q_USEDLO, 4, 0x5000);
	reg_write(VIRTIO_PCI_COMMON_Q_ENABLE, 2, 1);
	assert(reg_read(VIRTIO_PCI_COMMON_Q_ENABLE, 2) == 1);
	assert(sc.vsc_queues[0].vq_used == (void *)&guest_mem[0x5000]);
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, VIRTIO_CONFIG_STATUS_DRIVER_OK);
}

static void
test_transport(void)
{
	int cap;
	uint32_t value;

	fixture_init();
	assert(reg_read(VIRTIO_PCI_COMMON_NUMQ, 2) == 2);
	reg_write(VIRTIO_PCI_COMMON_DFSELECT, 4, 1);
	assert(reg_read(VIRTIO_PCI_COMMON_DF, 4) == 1);
	reg_write(VIRTIO_PCI_COMMON_DFSELECT, 4, 2);
	assert(reg_read(VIRTIO_PCI_COMMON_DF, 4) == 0);
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, VIRTIO_CONFIG_S_FEATURES_OK);
	assert((reg_read(VIRTIO_PCI_COMMON_STATUS, 1) & VIRTIO_CONFIG_S_FEATURES_OK) == 0);
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, 0);
	reg_write(VIRTIO_PCI_COMMON_GFSELECT, 4, 0);
	reg_write(VIRTIO_PCI_COMMON_GF, 4, 1);
	reg_write(VIRTIO_PCI_COMMON_GFSELECT, 4, 1);
	reg_write(VIRTIO_PCI_COMMON_GF, 4, 1);
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, VIRTIO_CONFIG_S_FEATURES_OK);
	assert((reg_read(VIRTIO_PCI_COMMON_STATUS, 1) & VIRTIO_CONFIG_S_FEATURES_OK) == 0);
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, 0);
	negotiate();
	reg_write(VIRTIO_PCI_COMMON_Q_SELECT, 2, 10);
	assert(reg_read(VIRTIO_PCI_COMMON_Q_SIZE, 2) == 0);
	enable_eventq();
	reg_write(VIRTIO_PCI_COMMON_Q_SIZE, 2, 4);
	assert(reg_read(VIRTIO_PCI_COMMON_Q_SIZE, 2) == 8);
	reg_write(VIRTIO_PCI_COMMON_Q_MSIX, 2, 99);
	assert(reg_read(VIRTIO_PCI_COMMON_Q_MSIX, 2) == VIRTIO_MSI_NO_VECTOR);
	cap = find_cap(VIRTIO_PCI_CAP_PCI_CFG);
	assert(vi_pci_modern_cfgwrite(&pi, cap + VIRTIO_PCI_CAP_BAR, 1, 0) == 0);
	assert(vi_pci_modern_cfgwrite(&pi, cap + VIRTIO_PCI_CAP_OFFSET, 4,
	    common + VIRTIO_PCI_COMMON_Q_SIZE) == 0);
	assert(vi_pci_modern_cfgwrite(&pi, cap + VIRTIO_PCI_CAP_LENGTH, 4, 2) == 0);
	assert(vi_pci_modern_cfgread(&pi, cap + sizeof(struct virtio_pci_cap), 2,
	    &value) == 0 && value == 8);
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, 0);
	assert(reg_read(VIRTIO_PCI_COMMON_Q_SIZE, 2) == VTINPUT_RINGSZ);
	assert(reg_read(VIRTIO_PCI_COMMON_Q_ENABLE, 2) == 0);
	assert(reg_read(VIRTIO_PCI_COMMON_Q_DESCLO, 4) == 0);
	negotiate();
	reg_write(VIRTIO_PCI_COMMON_Q_DESCLO, 4, sizeof(guest_mem));
	reg_write(VIRTIO_PCI_COMMON_Q_ENABLE, 2, 1);
	assert(reg_read(VIRTIO_PCI_COMMON_STATUS, 1) & VIRTIO_CONFIG_S_NEEDS_RESET);
	assert(reg_read(VIRTIO_PCI_COMMON_Q_ENABLE, 2) == 0);
}

static void
test_abs_config(void)
{
	fixture_init();
	vi_pci_modern_write(&pi, 0, devcfg, 1, VTINPUT_CFG_ABS_INFO);
	vi_pci_modern_write(&pi, 0, devcfg + 1, 1, ABS_X);
	assert(vi_pci_modern_read(&pi, 0, devcfg + 2, 1) == sizeof(struct vtinput_absinfo));
	assert((int32_t)vi_pci_modern_read(&pi, 0, devcfg + 8, 4) == -32768);
	assert(vi_pci_modern_read(&pi, 0, devcfg + 12, 4) == 32767);
	vi_pci_modern_write(&pi, 0, devcfg + 1, 1, ABS_Z);
	assert(vi_pci_modern_read(&pi, 0, devcfg + 2, 1) == 0);
	assert(vi_pci_modern_read(&pi, 0, devcfg + 8, 4) == 0);
}

static void
post_buffers(struct vqueue_info *vq, int first, int count)
{
	int i;

	for (i = first; i < first + count; i++) {
		vq->vq_desc[i].addr = 0x8000 + i * sizeof(struct vtinput_event);
		vq->vq_desc[i].len = sizeof(struct vtinput_event);
		vq->vq_desc[i].flags = VRING_DESC_F_WRITE;
		vq->vq_avail->ring[i] = i;
	}
	vq->vq_avail->idx = first + count;
}

static void
test_reports(void)
{
	struct vqueue_info *vq = &sc.vsc_queues[VTINPUT_EVENTQ];
	struct vtinput_event *event;

	fixture_init();
	negotiate();
	enable_eventq();
	post_buffers(vq, 0, 2);
	sc.vsc_input[0] = (struct input_event){ .type = EV_ABS, .code = ABS_X,
	    .value = -10 };
	sc.vsc_input[1] = (struct input_event){ .type = EV_SYN, .code = SYN_MT_REPORT };
	sc.vsc_input_count = 2;
	assert(vtinput_process_events(&sc));
	assert(vq->vq_used->idx == 0);
	sc.vsc_input[0] = (struct input_event){ .type = EV_ABS, .code = ABS_Y,
	    .value = 20 };
	sc.vsc_input[1] = (struct input_event){ .type = EV_SYN, .code = SYN_REPORT };
	sc.vsc_input_count = 2;
	assert(!vtinput_process_events(&sc));
	assert(vq->vq_used->idx == 0);
	post_buffers(vq, 2, 2);
	vi_pci_modern_write(&pi, 0, notify, 2, VTINPUT_EVENTQ);
	assert(vq->vq_used->idx == 4 && interrupts == 1 && event_enables == 1);
	event = (void *)&guest_mem[0x8000];
	assert(event[0].type == htole16(EV_ABS) && event[0].value == htole32(-10));
	assert(event[1].code == htole16(SYN_MT_REPORT));
	assert(event[2].value == htole32(20));
	assert(event[3].type == htole16(EV_SYN) && event[3].code == htole16(SYN_REPORT));
	post_buffers(vq, 4, 2);
	vq->vq_desc[5].len = 1;
	sc.vsc_input[0] = (struct input_event){ .type = EV_ABS, .code = ABS_X,
	    .value = 10 };
	sc.vsc_input[1] = (struct input_event){ .type = EV_SYN, .code = SYN_REPORT };
	sc.vsc_input_count = 2;
	assert(vtinput_process_events(&sc));
	assert(vq->vq_used->idx == 4);
	assert(reg_read(VIRTIO_PCI_COMMON_STATUS, 1) & VIRTIO_CONFIG_S_NEEDS_RESET);
}

static void
test_report_reset(void)
{
	struct vqueue_info *vq = &sc.vsc_queues[VTINPUT_EVENTQ];

	fixture_init();
	negotiate();
	enable_eventq();
	sc.vsc_input[0] = (struct input_event){ .type = EV_KEY, .code = BTN_SOUTH,
	    .value = 1 };
	sc.vsc_input_count = 1;
	assert(vtinput_process_events(&sc));
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, 0);
	negotiate();
	enable_eventq();
	post_buffers(vq, 0, 2);
	/* The tail of a pre-reset report must not appear in the new queue. */
	sc.vsc_input[0] = (struct input_event){ .type = EV_SYN, .code = SYN_REPORT };
	sc.vsc_input_count = 1;
	assert(vtinput_process_events(&sc));
	assert(vq->vq_used->idx == 0);
	sc.vsc_input[0] = (struct input_event){ .type = EV_KEY, .code = BTN_SOUTH,
	    .value = 0 };
	sc.vsc_input[1] = (struct input_event){ .type = EV_SYN, .code = SYN_REPORT };
	sc.vsc_input_count = 2;
	assert(vtinput_process_events(&sc));
	assert(vq->vq_used->idx == 2);
}

static struct pci_vtblk_softc blk;
static struct vqueue_info blk_queues[2];
static struct pci_vtblk_ioreq blk_ios[2 * VTBLK_RINGSZ];

static void
block_fixture(void)
{
	unsigned int i;

	memset(&pi, 0, sizeof(pi));
	memset(&blk, 0, sizeof(blk));
	memset(blk_queues, 0, sizeof(blk_queues));
	memset(blk_ios, 0, sizeof(blk_ios));
	memset(guest_mem, 0, sizeof(guest_mem));
	nsubmitted = 0;
	blk.vbsc_vqs = blk_queues;
	blk.vbsc_ios = blk_ios;
	blk.vbsc_consts = vtblk_vi_consts;
	blk.vbsc_consts.vc_nvq = nitems(blk_queues);
	blk.vbsc_consts.vc_hv_caps |= VTBLK_F_MQ | VIRTIO_F_VERSION_1 |
	    VIRTIO_RING_F_EVENT_IDX;
	blk.vbsc_cfg.vbc_blk_size = 512;
	blk.vbsc_cfg.vbc_capacity = 16;
	assert(pthread_mutex_init(&blk.vsc_mtx, NULL) == 0);
	assert(pthread_cond_init(&blk.vbsc_idle, NULL) == 0);
	vi_softc_linkup(&blk.vbsc_vs, &blk.vbsc_consts, &blk, &pi, blk_queues);
	blk.vbsc_vs.vs_mtx = &blk.vsc_mtx;
	for (i = 0; i < nitems(blk_ios); i++) {
		blk_ios[i].io_sc = &blk;
		blk_ios[i].io_vq = &blk_queues[i / VTBLK_RINGSZ];
		blk_ios[i].io_idx = i % VTBLK_RINGSZ;
		blk_ios[i].io_req.br_param = &blk_ios[i];
		blk_ios[i].io_req.br_callback = pci_vtblk_done;
	}
	for (i = 0; i < nitems(blk_queues); i++)
		blk_queues[i].vq_qsize = VTBLK_RINGSZ;
	assert(vi_intr_init(&blk.vbsc_vs, 1, 1) == 0);
	assert(vi_set_modern_bar(&blk.vbsc_vs, 0) == 0);
	common = pci_get_cfgdata32(&pi, find_cap(VIRTIO_PCI_CAP_COMMON_CFG) +
	    VIRTIO_PCI_CAP_OFFSET);
	notify = pci_get_cfgdata32(&pi, find_cap(VIRTIO_PCI_CAP_NOTIFY_CFG) +
	    VIRTIO_PCI_CAP_OFFSET);
	reg_write(VIRTIO_PCI_COMMON_GFSELECT, 4, 0);
	reg_write(VIRTIO_PCI_COMMON_GF, 4, VTBLK_F_MQ | VIRTIO_RING_F_EVENT_IDX);
	negotiate();
	for (i = 0; i < nitems(blk_queues); i++) {
		reg_write(VIRTIO_PCI_COMMON_Q_SELECT, 2, i);
		reg_write(VIRTIO_PCI_COMMON_Q_SIZE, 2, 8);
		reg_write(VIRTIO_PCI_COMMON_Q_DESCLO, 4, 0x1000 + i * 0x3000);
		reg_write(VIRTIO_PCI_COMMON_Q_AVAILLO, 4, 0x2000 + i * 0x3000);
		reg_write(VIRTIO_PCI_COMMON_Q_USEDLO, 4, 0x3000 + i * 0x3000);
		reg_write(VIRTIO_PCI_COMMON_Q_ENABLE, 2, 1);
		assert(vq_ring_ready(&blk_queues[i]));
	}
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, VIRTIO_CONFIG_STATUS_DRIVER_OK);
}

static void
block_fixture_done(void)
{
	assert(blk.vbsc_pending == 0);
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, 0);
	pthread_cond_destroy(&blk.vbsc_idle);
	pthread_mutex_destroy(&blk.vsc_mtx);
	pthread_mutex_destroy(&blk.vbsc_vs.vs_isr_mtx);
}

static void
post_block_read(struct vqueue_info *vq, uint64_t sector)
{
	struct virtio_blk_hdr header = { .vbh_type = VBH_OP_READ,
	    .vbh_sector = sector };

	memcpy(guest_mem + 0x8000, &header, sizeof(header));
	/* Split the header, and put the status at the end of the data buffer. */
	vq->vq_desc[0] = (struct vring_desc){ .addr = 0x8000, .len = 8,
	    .flags = VRING_DESC_F_NEXT, .next = 1 };
	vq->vq_desc[1] = (struct vring_desc){ .addr = 0x8008, .len = 8,
	    .flags = VRING_DESC_F_NEXT, .next = 2 };
	vq->vq_desc[2] = (struct vring_desc){ .addr = 0x9000, .len = 513,
	    .flags = VRING_DESC_F_WRITE };
	vq->vq_avail->ring[0] = 0;
	vq->vq_avail->idx = 1;
	vi_pci_write(&pi, 0, notify, 2, vq->vq_num);
}

static void
test_block_queues(void)
{
	struct vqueue_info *vq = &blk_queues[1];
	struct virtio_blk_hdr header = { .vbh_type = VBH_OP_WRITE, .vbh_sector = 3 };

	block_fixture();
	post_block_read(&blk_queues[0], 2);
	/* The two queues use the same descriptor index, independently. */
	memcpy(guest_mem + 0xa000, &header, sizeof(header));
	vq->vq_desc[0] = (struct vring_desc){ .addr = 0xa000,
	    .len = sizeof(header) + 512, .flags = VRING_DESC_F_NEXT, .next = 1 };
	vq->vq_desc[1] = (struct vring_desc){ .addr = 0xb000, .len = 1,
	    .flags = VRING_DESC_F_WRITE };
	vq->vq_avail->ring[0] = 0;
	vq->vq_avail->idx = 1;
	vi_pci_write(&pi, 0, notify, 2, 1);
	assert(nsubmitted == 2 && submitted[0] != submitted[1]);
	assert(submitted[0]->br_iovcnt == 1 && submitted[0]->br_offset == 1024);
	assert(submitted[1]->br_iovcnt == 1 && submitted[1]->br_offset == 1536);
	assert(submitted[0]->br_iov[0].iov_len == 512);
	assert(submitted[1]->br_iov[0].iov_base == guest_mem + 0xa000 + sizeof(header));
	/* A short read must return an I/O error and its actual used length. */
	submitted[1]->br_resid = 0;
	submitted[1]->br_callback(submitted[1], 0);
	submitted[0]->br_resid = 128;
	submitted[0]->br_callback(submitted[0], 0);
	assert(vq->vq_used->idx == 1 && vq->vq_used->ring[0].len == 1);
	assert(blk_queues[0].vq_used->idx == 1 && blk_queues[0].vq_used->ring[0].len == 385);
	assert(guest_mem[0xb000] == VTBLK_S_OK && guest_mem[0x9200] == VTBLK_S_IOERR);
	block_fixture_done();
}

static void *
reset_block(void *arg __unused)
{
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, 0);
	return (NULL);
}

static void
test_block_reset(void)
{
	pthread_t resetter;
	bool resetting = false;
	int i;

	block_fixture();
	post_block_read(&blk_queues[0], 1);
	assert(nsubmitted == 1 && blk.vbsc_pending == 1);
	assert(pthread_create(&resetter, NULL, reset_block, NULL) == 0);
	for (i = 0; i < 5000 && !resetting; i++) {
		pthread_mutex_lock(&blk.vsc_mtx);
		resetting = blk.vbsc_vs.vs_resetting;
		pthread_mutex_unlock(&blk.vsc_mtx);
		if (!resetting)
			usleep(1000);
	}
	assert(resetting);
	assert(reg_read(VIRTIO_PCI_COMMON_STATUS, 1) != 0);
	submitted[0]->br_resid = 0;
	submitted[0]->br_callback(submitted[0], 0);
	assert(pthread_join(resetter, NULL) == 0);
	assert(reg_read(VIRTIO_PCI_COMMON_STATUS, 1) == 0);
	assert(!vq_ring_ready(&blk_queues[0]));
	assert(blk_queues[0].vq_used->idx == 0);
	block_fixture_done();

	block_fixture();
	post_block_read(&blk_queues[0], UINT64_MAX);
	assert(nsubmitted == 0 && guest_mem[0x9200] == VTBLK_S_IOERR);
	block_fixture_done();
}

/* A backend retaining a single packet models tap's bounce buffer. */
struct net_backend {
	uint8_t rx[60];
	uint8_t tx[60];
	size_t rx_len, tx_len, hdr_len;
	bool enabled, fail_cap;
	pthread_barrier_t *receiving;
};

int
netbe_init(net_backend_t **be __unused, nvlist_t *nvl __unused,
    net_be_rxeof_t cb __unused, void *arg __unused)
{
	return (EINVAL);
}

int
netbe_init_queue(net_backend_t **be __unused, nvlist_t *nvl __unused,
    net_be_rxeof_t cb __unused, void *arg __unused, unsigned index __unused,
    unsigned count __unused)
{
	return (EINVAL);
}

bool
netbe_multiqueue(nvlist_t *nvl __unused)
{
	return (false);
}

int
netbe_legacy_config(nvlist_t *nvl __unused, const char *opts __unused)
{
	return (0);
}

void
netbe_cleanup(net_backend_t *be __unused)
{
}

uint64_t
netbe_get_cap(net_backend_t *be __unused)
{
	return (VIRTIO_NET_F_CSUM);
}

int
netbe_set_cap(net_backend_t *be, uint64_t features __unused, unsigned len)
{
	if (be->fail_cap)
		return (EINVAL);
	be->hdr_len = len;
	return (0);
}

size_t
netbe_get_vnet_hdr_len(net_backend_t *be)
{
	return (be->hdr_len);
}

ssize_t
netbe_peek_recvlen(net_backend_t *be)
{
	return (be->rx_len);
}

ssize_t
netbe_peek_prefix(net_backend_t *be, void *buf, size_t len)
{
	len = MIN(len, be->rx_len);
	memcpy(buf, be->rx, len);
	return (len);
}

ssize_t
netbe_recv(net_backend_t *be, const struct iovec *iov, int count)
{
	size_t len;

	if (be->receiving != NULL) {
		pthread_barrier_wait(be->receiving);
		pthread_barrier_wait(be->receiving);
	}
	len = buf_to_iov(be->rx, be->rx_len, iov, count);
	be->rx_len = 0;
	return (len);
}

ssize_t
netbe_send(net_backend_t *be, const struct iovec *iov, int count)
{
	size_t offset = 0;

	for (int i = 0; i < count; i++) {
		assert(offset + iov[i].iov_len <= sizeof(be->tx));
		memcpy(be->tx + offset, iov[i].iov_base, iov[i].iov_len);
		offset += iov[i].iov_len;
	}
	be->tx_len = offset;
	return (offset);
}

ssize_t
netbe_send_deferred(net_backend_t *be, const struct iovec *iov, int count)
{
	return (netbe_send(be, iov, count));
}

int
netbe_tx_flush(net_backend_t *be __unused)
{
	return (0);
}

ssize_t
netbe_rx_discard(net_backend_t *be)
{
	size_t len = be->rx_len;

	be->rx_len = 0;
	return (len);
}

void
netbe_rx_enable(net_backend_t *be)
{
	be->enabled = true;
}

void
netbe_rx_disable(net_backend_t *be)
{
	be->enabled = false;
}

int
net_parsemac(const char *value __unused, uint8_t *mac __unused)
{
	return (EINVAL);
}

void
net_genmac(struct pci_devinst *dev __unused, uint8_t *mac)
{
	memset(mac, 0, 6);
}

int
net_parsemtu(const char *value __unused, unsigned long *mtu __unused)
{
	return (EINVAL);
}

static struct pci_vtnet_softc net;
static struct net_backend backend;

static void
net_fixture(bool reject_features, unsigned int pairs)
{
	memset(&net, 0, sizeof(net));
	memset(&backend, 0, sizeof(backend));
	memset(&pi, 0, sizeof(pi));
	memset(guest_mem, 0, sizeof(guest_mem));

	net.vsc_consts = vtnet_vi_consts;
	net.vsc_consts.vc_hv_caps |= VIRTIO_F_VERSION_1 |
	    VIRTIO_RING_F_EVENT_IDX | VIRTIO_NET_F_MRG_RXBUF;
	net.max_pairs = pairs;
	net.active_pairs = net.active_tx = 1;
	net.vsc_consts.vc_nvq = 2 * pairs + (pairs > 1);
	if (pairs > 1)
		net.vsc_consts.vc_hv_caps |= VTNET_MULTIQUEUE | VIRTIO_NET_F_CTRL_VQ;
	net.nbackends = 1;
	net.backends[0].be = &backend;
	net.backends[0].sc = &net;
	net.backends[0].waiting_pair = -1;
	net.batch_size = 64;
	assert(pthread_mutex_init(&net.vsc_mtx, NULL) == 0);
	assert(pthread_rwlock_init(&net.rx_lock, NULL) == 0);
	assert(pthread_mutex_init(&net.backends[0].tx_mtx, NULL) == 0);
	for (unsigned int i = 0; i < pairs; i++) {
		net.pairs[i].sc = &net;
		net.pairs[i].index = i;
		assert(pthread_mutex_init(&net.pairs[i].rx_mtx, NULL) == 0);
		assert(pthread_mutex_init(&net.pairs[i].tx_mtx, NULL) == 0);
		assert(pthread_cond_init(&net.pairs[i].tx_cond, NULL) == 0);
	}
	vi_softc_linkup(&net.vsc_vs, &net.vsc_consts, &net, &pi, net.vsc_queues);
	net.vsc_vs.vs_mtx = &net.vsc_mtx;
	for (int i = 0; i < net.vsc_consts.vc_nvq; i++)
		net.vsc_queues[i].vq_qsize = 8;
	for (unsigned int i = 0; i < pairs; i++) {
		net.vsc_queues[2 * i].vq_notify = pci_vtnet_ping_rxq;
		net.vsc_queues[2 * i + 1].vq_notify = pci_vtnet_ping_txq;
	}
	if (pairs > 1)
		net.vsc_queues[2 * pairs].vq_notify = pci_vtnet_ping_ctlq;
	assert(vi_intr_init(&net.vsc_vs, 1, 1) == 0);
	assert(vi_set_modern_bar(&net.vsc_vs, 0) == 0);
	common = pci_get_cfgdata32(&pi, find_cap(VIRTIO_PCI_CAP_COMMON_CFG) +
	    VIRTIO_PCI_CAP_OFFSET);
	notify = pci_get_cfgdata32(&pi, find_cap(VIRTIO_PCI_CAP_NOTIFY_CFG) +
	    VIRTIO_PCI_CAP_OFFSET);

	if (reject_features) {
		net.backend_caps = VIRTIO_NET_F_CSUM;
		net.vsc_consts.vc_hv_caps |= net.backend_caps;
		backend.fail_cap = true;
	}
	reg_write(VIRTIO_PCI_COMMON_GFSELECT, 4, 0);
	reg_write(VIRTIO_PCI_COMMON_GF, 4, VIRTIO_NET_F_MRG_RXBUF |
	    VIRTIO_RING_F_EVENT_IDX | net.backend_caps |
	    (pairs > 1 ? VIRTIO_NET_F_MQ | VIRTIO_NET_F_CTRL_VQ : 0));
	reg_write(VIRTIO_PCI_COMMON_GFSELECT, 4, 1);
	reg_write(VIRTIO_PCI_COMMON_GF, 4, 1 |
	    (pairs > 1 ? VIRTIO_NET_F_RSS >> 32 : 0));
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, VIRTIO_CONFIG_STATUS_ACK |
	    VIRTIO_CONFIG_STATUS_DRIVER | VIRTIO_CONFIG_S_FEATURES_OK);
	if (reject_features) {
		assert((reg_read(VIRTIO_PCI_COMMON_STATUS, 1) &
		    (VIRTIO_CONFIG_S_FEATURES_OK | VIRTIO_CONFIG_S_NEEDS_RESET)) ==
		    VIRTIO_CONFIG_S_NEEDS_RESET);
		return;
	}
	assert(net.features_negotiated && net.vhdrlen == VNET_HDR_LEN);
	for (int i = 0; i < net.vsc_consts.vc_nvq; i++) {
		reg_write(VIRTIO_PCI_COMMON_Q_SELECT, 2, i);
		reg_write(VIRTIO_PCI_COMMON_Q_DESCLO, 4, 0x1000 + i * 0x3000);
		reg_write(VIRTIO_PCI_COMMON_Q_AVAILLO, 4, 0x2000 + i * 0x3000);
		reg_write(VIRTIO_PCI_COMMON_Q_USEDLO, 4, 0x3000 + i * 0x3000);
		reg_write(VIRTIO_PCI_COMMON_Q_ENABLE, 2, 1);
		assert(vq_ring_ready(&net.vsc_queues[i]));
	}
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, VIRTIO_CONFIG_STATUS_DRIVER_OK);
}

static void
net_fixture_done(void)
{
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, 0);
	for (unsigned int i = 0; i < net.max_pairs; i++) {
		pthread_mutex_destroy(&net.pairs[i].rx_mtx);
		pthread_cond_destroy(&net.pairs[i].tx_cond);
		pthread_mutex_destroy(&net.pairs[i].tx_mtx);
	}
	pthread_mutex_destroy(&net.backends[0].tx_mtx);
	pthread_rwlock_destroy(&net.rx_lock);
	pthread_mutex_destroy(&net.vsc_mtx);
	pthread_mutex_destroy(&net.vsc_vs.vs_isr_mtx);
}

static void
test_network(void)
{
	struct vqueue_info *rx, *tx;
	struct virtio_net_rxhdr hdr = {0};
	uint8_t header[VNET_HDR_LEN];

	net_fixture(false, 1);
	rx = &net.vsc_queues[VTNET_RXQ];
	tx = &net.vsc_queues[VTNET_TXQ];
	for (unsigned int i = 0; i < sizeof(backend.rx); i++)
		backend.rx[i] = i;
	backend.rx_len = sizeof(backend.rx);

	/* Split the header across descriptors, and the frame across chains. */
	rx->vq_desc[0] = (struct vring_desc){ .addr = 0x9000, .len = 5,
	    .flags = VRING_DESC_F_WRITE | VRING_DESC_F_NEXT, .next = 1 };
	rx->vq_desc[1] = (struct vring_desc){ .addr = 0x9100, .len = 17,
	    .flags = VRING_DESC_F_WRITE };
	rx->vq_desc[2] = (struct vring_desc){ .addr = 0x9200, .len = 80,
	    .flags = VRING_DESC_F_WRITE };
	memset(guest_mem + 0x9200, 0xaa, 80);
	rx->vq_avail->ring[0] = 0;
	rx->vq_avail->idx = 1;
	assert(pci_vtnet_rx(&net.backends[0]));
	assert(net.backends[0].waiting_pair == 0 && !backend.enabled);
	assert(rx->vq_last_avail == 0 && rx->vq_used->idx == 0);
	assert(VQ_AVAIL_EVENT_IDX(rx) == 1);
	rx->vq_avail->ring[1] = 2;
	rx->vq_avail->idx = 2;
	vi_pci_modern_write(&pi, 0, notify, 2, VTNET_RXQ);
	assert(rx->vq_used->idx == 2 && net.backends[0].waiting_pair < 0);
	assert(rx->vq_used->ring[0].len == 22);
	assert(rx->vq_used->ring[1].len == 50);
	memcpy(header, guest_mem + 0x9000, 5);
	memcpy(header + 5, guest_mem + 0x9100, VNET_HDR_LEN - 5);
	hdr.vrh_bufs = htole16(2);
	assert(memcmp(header, &hdr, VNET_HDR_LEN) == 0);
	assert(memcmp(guest_mem + 0x9100 + VNET_HDR_LEN - 5, backend.rx, 10) == 0);
	assert(memcmp(guest_mem + 0x9200, backend.rx + 10, 50) == 0);
	assert(guest_mem[0x9200 + 50] == 0xaa);

	/* TX accepts a split modern header and publishes zero writable bytes. */
	tx->vq_desc[0] = (struct vring_desc){ .addr = 0xa000, .len = 5,
	    .flags = VRING_DESC_F_NEXT, .next = 1 };
	tx->vq_desc[1] = (struct vring_desc){ .addr = 0xa100,
	    .len = VNET_HDR_LEN - 5 + sizeof(backend.rx) };
	memcpy(guest_mem + 0xa100 + VNET_HDR_LEN - 5, backend.rx, sizeof(backend.rx));
	tx->vq_avail->ring[0] = 0;
	tx->vq_avail->idx = 1;
	assert(pci_vtnet_proctx(&net.pairs[0], &net.backends[0], tx));
	assert(backend.tx_len == sizeof(backend.rx) &&
	    memcmp(backend.rx, backend.tx, backend.tx_len) == 0);
	assert(tx->vq_used->idx == 1 && tx->vq_used->ring[0].len == 0);

	/* A malformed writable chain requests a reset instead of asserting. */
	backend.rx_len = sizeof(backend.rx);
	rx->vq_desc[3] = (struct vring_desc){ .addr = 0xb000, .len = 100 };
	rx->vq_avail->ring[2] = 3;
	rx->vq_avail->idx = 3;
	pci_vtnet_rx_callback(0, EVF_READ, &net.backends[0]);
	assert(net.rx_failed && !backend.enabled);
	assert(reg_read(VIRTIO_PCI_COMMON_STATUS, 1) & VIRTIO_CONFIG_S_NEEDS_RESET);
	net_fixture_done();

	net_fixture(true, 1);
	net_fixture_done();
}

static void
net_control_command(size_t len, uint8_t expected)
{
	struct vqueue_info *ctl = &net.vsc_queues[4];
	unsigned int avail = ctl->vq_avail->idx;

	guest_mem[0x16200] = 0xff;
	ctl->vq_desc[0] = (struct vring_desc){ .addr = 0x16000, .len = 2,
	    .flags = VRING_DESC_F_NEXT, .next = 1 };
	ctl->vq_desc[1] = (struct vring_desc){ .addr = 0x16002, .len = len - 2,
	    .flags = VRING_DESC_F_NEXT, .next = 2 };
	ctl->vq_desc[2] = (struct vring_desc){ .addr = 0x16200, .len = 1,
	    .flags = VRING_DESC_F_WRITE };
	ctl->vq_avail->ring[avail % ctl->vq_qsize] = 0;
	ctl->vq_avail->idx = avail + 1;
	vi_pci_modern_write(&pi, 0, notify, 2, 4);
	assert(ctl->vq_used->idx == avail + 1);
	assert(VQ_AVAIL_EVENT_IDX(ctl) == avail + 1);
	assert(guest_mem[0x16200] == expected);
}

static void
net_pair_command(unsigned int count, uint8_t expected)
{
	guest_mem[0x16000] = VTNET_CTRL_MQ;
	guest_mem[0x16001] = VTNET_CTRL_VQ_PAIRS_SET;
	le16enc(guest_mem + 0x16002, count);
	net_control_command(4, expected);
}

static void
test_network_rss(void)
{
	uint8_t *cmd = guest_mem + 0x16000;
	uint8_t frame[80] = {0};

	net_fixture(false, 2);
	cmd[0] = VTNET_CTRL_MQ;
	cmd[1] = VTNET_CTRL_RSS_CONFIG;
	le32enc(cmd + 2, VTNET_RSS_UDPV4 | VTNET_RSS_TCPV6);
	le16enc(cmd + 6, 1);
	le16enc(cmd + 8, 0);
	le16enc(cmd + 10, 0);
	le16enc(cmd + 12, 1);
	le16enc(cmd + 14, 1);
	cmd[16] = VTNET_RSS_KEY_SIZE;
	/* The first tuple bit selects the low bit of this key's first word. */
	cmd[20] = 1;
	net_control_command(17 + VTNET_RSS_KEY_SIZE, VTNET_CTRL_OK);
	assert(net.active_pairs == 2 && net.active_tx == 1);
	assert(net.rss.entries == 2);
	be16enc(frame + 12, ETHERTYPE_IP);
	frame[14] = 0x45;
	be16enc(frame + 16, 28);
	frame[23] = IPPROTO_UDP;
	frame[26] = 192;
	assert(vtnet_rss_queue(&net.rss, frame, sizeof(frame)) == 1);
	frame[26] = 10;
	assert(vtnet_rss_queue(&net.rss, frame, sizeof(frame)) == 0);
	frame[26] = 192;
	be16enc(frame + 20, 0x2000);
	assert(vtnet_rss_queue(&net.rss, frame, sizeof(frame)) == 0);
	be16enc(frame + 12, ETHERTYPE_IPV6);
	frame[14] = 0x60;
	be16enc(frame + 18, 20);
	frame[20] = IPPROTO_TCP;
	frame[22] = 0xfe;
	assert(vtnet_rss_queue(&net.rss, frame, sizeof(frame)) == 1);
	frame[20] = IPPROTO_FRAGMENT;
	assert(vtnet_rss_queue(&net.rss, frame, sizeof(frame)) == 0);

	/* Reject partial or invalid updates without replacing the active map. */
	net_control_command(17, VTNET_CTRL_ERR);
	le16enc(cmd + 12, 2);
	net_control_command(17 + VTNET_RSS_KEY_SIZE, VTNET_CTRL_ERR);
	le16enc(cmd + 6, UINT16_MAX);
	net_control_command(17 + VTNET_RSS_KEY_SIZE, VTNET_CTRL_ERR);
	assert(net.rss.entries == 2 && net.rss.table[1] == 1);
	/* Linux submits the 128-entry table with a trailing alignment byte. */
	le16enc(cmd + 6, 127);
	for (unsigned int i = 0; i < 128; i++)
		le16enc(cmd + 10 + 2 * i, i % 2);
	le16enc(cmd + 266, 2);
	cmd[268] = VTNET_RSS_KEY_SIZE;
	net_control_command(310, VTNET_CTRL_OK);
	assert(net.rss.entries == 128 && net.rss.table[127] == 1);
	net_control_command(311, VTNET_CTRL_ERR);
	net_pair_command(2, VTNET_CTRL_OK);
	assert(net.rss.entries == 0 && net.active_tx == 2);
	net_fixture_done();
}

static void
test_network_multiqueue(void)
{
	struct vqueue_info *rx0, *rx1, *tx1;
	uint8_t frame[60] = {0}, reverse[60];

	net_fixture(false, 2);
	rx0 = &net.vsc_queues[0];
	rx1 = &net.vsc_queues[2];
	tx1 = &net.vsc_queues[3];
	assert(net.active_pairs == 1);
	/* IPv4/UDP with reversed address and port tuples in the reply. */
	frame[0] = 2;
	frame[6] = 4;
	be16enc(frame + 12, ETHERTYPE_IP);
	frame[14] = 0x45;
	frame[23] = IPPROTO_UDP;
	frame[26] = 10;
	frame[29] = 1;
	frame[30] = 10;
	frame[33] = 2;
	be16enc(frame + 34, 1234);
	be16enc(frame + 36, 4321);
	memcpy(reverse, frame, sizeof(frame));
	memcpy(reverse, frame + 6, 6);
	memcpy(reverse + 6, frame, 6);
	memcpy(reverse + 26, frame + 30, 4);
	memcpy(reverse + 30, frame + 26, 4);
	be16enc(reverse + 34, 4321);
	be16enc(reverse + 36, 1234);
	assert(vtnet_flow_hash(frame, sizeof(frame)) ==
	    vtnet_flow_hash(reverse, sizeof(reverse)));
	net_pair_command(0, VTNET_CTRL_ERR);
	net_pair_command(3, VTNET_CTRL_ERR);
	assert(net.active_pairs == 1);
	net_pair_command(2, VTNET_CTRL_OK);
	assert(net.active_pairs == 2);

	memset(guest_mem + 0x18000, 0, VNET_HDR_LEN);
	memcpy(guest_mem + 0x18000 + VNET_HDR_LEN, frame, sizeof(frame));
	tx1->vq_desc[0] = (struct vring_desc){ .addr = 0x18000,
	    .len = VNET_HDR_LEN + sizeof(frame) };
	tx1->vq_avail->ring[0] = 0;
	tx1->vq_avail->idx = 1;
	assert(pci_vtnet_proctx(&net.pairs[1], &net.backends[0], tx1));
	assert(tx1->vq_used->idx == 1);

	rx0->vq_desc[0] = (struct vring_desc){ .addr = 0x19000, .len = 128,
	    .flags = VRING_DESC_F_WRITE };
	rx0->vq_avail->ring[0] = 0;
	rx0->vq_avail->idx = 1;
	rx1->vq_desc[0] = (struct vring_desc){ .addr = 0x19100, .len = 128,
	    .flags = VRING_DESC_F_WRITE };
	rx1->vq_avail->ring[0] = 0;
	rx1->vq_avail->idx = 1;
	memcpy(backend.rx, reverse, sizeof(reverse));
	backend.rx_len = sizeof(reverse);
	vi_pci_modern_write(&pi, 0, notify, 2, 2);
	pci_vtnet_rx_callback(0, EVF_READ, &net.backends[0]);
	assert(rx1->vq_used->idx == 1 && rx0->vq_used->idx == 0);
	assert(memcmp(guest_mem + 0x19100 + VNET_HDR_LEN, reverse,
	    sizeof(reverse)) == 0);
	/* A queued reply must be redirected after disabling the pair. */
	backend.rx_len = sizeof(reverse);
	pci_vtnet_rx_callback(0, EVF_READ, &net.backends[0]);
	assert(net.backends[0].waiting_pair == 1);
	net_pair_command(1, VTNET_CTRL_OK);
	assert(net.active_pairs == 1 && rx0->vq_used->idx == 1 &&
	    rx1->vq_used->idx == 1 && backend.rx_len == 0);
	net_fixture_done();
}

static void *
net_rx_thread(void *arg)
{
	pci_vtnet_rx_callback(0, EVF_READ, arg);
	return (NULL);
}

static void
test_network_parallel_rx(void)
{
	struct net_backend second = {0};
	struct vqueue_info *rx;
	pthread_barrier_t receiving;
	pthread_t tid[2];

	/* A global RX lock or taking two destinations at once will deadlock. */
	alarm(15);
	net_fixture(false, 2);
	net.nbackends = 2;
	net.backends[1].sc = &net;
	net.backends[1].be = &second;
	net.backends[1].waiting_pair = -1;
	net_pair_command(2, VTNET_CTRL_OK);
	net.rss.entries = 2;
	net.rss.table[1] = 1;
	net.rss.key[3] = 1;
	net.rss.types = VTNET_RSS_IPV4;
	assert(pthread_barrier_init(&receiving, NULL, 3) == 0);
	for (unsigned int i = 0; i < 2; i++) {
		struct net_backend *be = net.backends[i].be;

		be16enc(be->rx + 12, ETHERTYPE_IP);
		be->rx[14] = 0x45;
		be16enc(be->rx + 16, 20);
		be->rx[26] = i == 0 ? 10 : 192;
		be->rx_len = sizeof(be->rx);
		be->receiving = &receiving;
		rx = &net.vsc_queues[2 * i];
		for (unsigned int j = 0; j < 3; j++) {
			rx->vq_desc[j] = (struct vring_desc){
			    .addr = 0x18000 + i * 0x1000 + j * 128, .len = 128,
			    .flags = VRING_DESC_F_WRITE };
			rx->vq_avail->ring[j] = j;
		}
		rx->vq_avail->idx = 3;
		vi_pci_modern_write(&pi, 0, notify, 2, 2 * i);
	}
	for (int i = 0; i < 2; i++)
		assert(pthread_create(&tid[i], NULL, net_rx_thread, &net.backends[i]) == 0);
	pthread_barrier_wait(&receiving);
	/* Reset and queue reconfiguration must wait for both copies. */
	assert(pthread_rwlock_trywrlock(&net.rx_lock) == EBUSY);
	pthread_barrier_wait(&receiving);
	for (int i = 0; i < 2; i++) {
		assert(pthread_join(tid[i], NULL) == 0);
		assert(net.vsc_queues[2 * i].vq_used->idx == 1);
	}
	assert(guest_mem[0x18000 + VNET_HDR_LEN + 26] == 10);
	assert(guest_mem[0x19000 + VNET_HDR_LEN + 26] == 192);
	pthread_barrier_destroy(&receiving);

	/* A guest can redirect both physical rings to a single queue. */
	net_pair_command(1, VTNET_CTRL_OK);
	for (int i = 0; i < 2; i++) {
		net.backends[i].be->receiving = NULL;
		net.backends[i].be->rx_len = sizeof(backend.rx);
		assert(pthread_create(&tid[i], NULL, net_rx_thread, &net.backends[i]) == 0);
	}
	for (int i = 0; i < 2; i++)
		assert(pthread_join(tid[i], NULL) == 0);
	assert(net.vsc_queues[0].vq_used->idx == 3);
	assert(net.vsc_queues[2].vq_used->idx == 1);
	assert(guest_mem[0x18080 + VNET_HDR_LEN + 26] +
	    guest_mem[0x18100 + VNET_HDR_LEN + 26] == 202);
	net_fixture_done();
	assert(!second.enabled && !backend.enabled);
	alarm(0);
	puts("Concurrent VirtIO RX workers, RSS convergence and reset passed");
}

static uint8_t console_in[64], console_out[64];
static size_t console_in_len, console_in_offset, console_out_len, console_send_limit;

static ssize_t
console_send(int fd __unused, const void *buf, size_t len, int flags __unused)
{
	len = MIN(len, console_send_limit);
	if (len == 0) {
		errno = EAGAIN;
		return (-1);
	}
	assert(console_out_len + len <= sizeof(console_out));
	memcpy(console_out + console_out_len, buf, len);
	console_out_len += len;
	console_send_limit -= len;
	return (len);
}

static ssize_t
console_recv(int fd __unused, void *buf, size_t len, int flags)
{
	assert((flags & MSG_PEEK) != 0);
	len = MIN(len, console_in_len - console_in_offset);
	if (len == 0) {
		errno = EAGAIN;
		return (-1);
	}
	memcpy(buf, console_in + console_in_offset, len);
	return (len);
}

static ssize_t
console_readv(int fd __unused, const struct iovec *iov, int count)
{
	size_t len;

	len = buf_to_iov(console_in + console_in_offset,
	    console_in_len - console_in_offset, iov, count);
	if (len == 0) {
		errno = EAGAIN;
		return (-1);
	}
	console_in_offset += len;
	return (len);
}

static void
test_console(void)
{
	struct pci_vtcon_softc con = {0};
	struct pci_vtcon_sock sock = {0};
	struct pci_vtcon_control ctrl, received;
	struct vqueue_info *rx, *control;
	struct iovec iov[2];
	const char *name = "org.qemu.guest_agent.0";
	int queues[] = {2, 3, 4, 5};

	memset(&pi, 0, sizeof(pi));
	memset(guest_mem, 0, sizeof(guest_mem));
	con.vsc_consts = vtcon_vi_consts;
	con.vsc_consts.vc_hv_caps |= VIRTIO_F_VERSION_1;
	assert(pthread_mutex_init(&con.vsc_mtx, NULL) == 0);
	vi_softc_linkup(&con.vsc_vs, &con.vsc_consts, &con, &pi, con.vsc_queues);
	con.vsc_vs.vs_mtx = &con.vsc_mtx;
	for (unsigned int i = 0; i < nitems(con.vsc_queues); i++) {
		con.vsc_queues[i].vq_qsize = 8;
		con.vsc_queues[i].vq_notify = i % 2 == 0 ?
		    pci_vtcon_notify_rx : pci_vtcon_notify_tx;
	}
	con.vsc_control_port.vsp_sc = &con;
	con.vsc_control_port.vsp_txq = 2;
	con.vsc_control_port.vsp_rxq = 3;
	con.vsc_control_port.vsp_cb = pci_vtcon_control_tx;
	con.vsc_control_port.vsp_enabled = true;
	sock.vss_port = pci_vtcon_port_add(&con, 1, name, pci_vtcon_sock_tx, &sock);
	assert(sock.vss_port != NULL);
	sock.vss_conn_fd = 7;
	sock.vss_write_fd = 8;
	assert(vi_intr_init(&con.vsc_vs, 1, 1) == 0);
	assert(vi_set_modern_bar(&con.vsc_vs, 0) == 0);
	common = pci_get_cfgdata32(&pi, find_cap(VIRTIO_PCI_CAP_COMMON_CFG) +
	    VIRTIO_PCI_CAP_OFFSET);
	notify = pci_get_cfgdata32(&pi, find_cap(VIRTIO_PCI_CAP_NOTIFY_CFG) +
	    VIRTIO_PCI_CAP_OFFSET);
	reg_write(VIRTIO_PCI_COMMON_GFSELECT, 4, 0);
	reg_write(VIRTIO_PCI_COMMON_GF, 4, VTCON_F_MULTIPORT);
	negotiate();
	for (unsigned int i = 0; i < nitems(queues); i++) {
		reg_write(VIRTIO_PCI_COMMON_Q_SELECT, 2, queues[i]);
		reg_write(VIRTIO_PCI_COMMON_Q_DESCLO, 4, 0x1000 + i * 0x3000);
		reg_write(VIRTIO_PCI_COMMON_Q_AVAILLO, 4, 0x2000 + i * 0x3000);
		reg_write(VIRTIO_PCI_COMMON_Q_USEDLO, 4, 0x3000 + i * 0x3000);
		reg_write(VIRTIO_PCI_COMMON_Q_ENABLE, 2, 1);
		assert(vq_ring_ready(&con.vsc_queues[queues[i]]));
	}
	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, VIRTIO_CONFIG_STATUS_DRIVER_OK);
	control = &con.vsc_queues[2];
	rx = &con.vsc_queues[4];

	/* A control event with split input must survive RX queue starvation. */
	ctrl = (struct pci_vtcon_control){ .event = VTCON_DEVICE_READY, .value = 1 };
	iov[0] = (struct iovec){ .iov_base = &ctrl, .iov_len = 3 };
	iov[1] = (struct iovec){ .iov_base = (uint8_t *)&ctrl + 3,
	    .iov_len = sizeof(ctrl) - 3 };
	pci_vtcon_control_tx(&con.vsc_control_port, NULL, iov, 2);
	assert(con.vsc_ready && con.vsc_msgcount == 1);
	control->vq_desc[0] = (struct vring_desc){ .addr = 0xd000, .len = 4,
	    .flags = VRING_DESC_F_WRITE | VRING_DESC_F_NEXT, .next = 1 };
	control->vq_desc[1] = (struct vring_desc){ .addr = 0xd100, .len = 64,
	    .flags = VRING_DESC_F_WRITE };
	control->vq_avail->ring[0] = 0;
	control->vq_avail->idx = 1;
	vi_pci_modern_write(&pi, 0, notify, 2, 2);
	assert(con.vsc_msgcount == 0 && control->vq_used->idx == 1);
	memcpy(&received, guest_mem + 0xd000, 4);
	memcpy((uint8_t *)&received + 4, guest_mem + 0xd100, 4);
	assert(received.event == VTCON_DEVICE_ADD && received.id == 1);
	assert(control->vq_used->ring[0].len == sizeof(ctrl));

	/* Host bytes remain pending until the guest opens the port and posts
	 * writable buffers. */
	memcpy(console_in, "guest-agent", 11);
	console_in_len = 11;
	console_in_offset = 0;
	pci_vtcon_sock_rx(7, EVF_READ, &sock);
	assert(console_in_offset == 0);
	sock.vss_port->vsp_guest_open = true;
	pci_vtcon_sock_rx(7, EVF_READ, &sock);
	assert(console_in_offset == 0);
	rx->vq_desc[0] = (struct vring_desc){ .addr = 0xd200, .len = 4,
	    .flags = VRING_DESC_F_WRITE | VRING_DESC_F_NEXT, .next = 1 };
	rx->vq_desc[1] = (struct vring_desc){ .addr = 0xd300, .len = 16,
	    .flags = VRING_DESC_F_WRITE };
	rx->vq_avail->ring[0] = 0;
	rx->vq_avail->idx = 1;
	vi_pci_modern_write(&pi, 0, notify, 2, 4);
	pci_vtcon_sock_rx(7, EVF_READ, &sock);
	assert(console_in_offset == 11 && rx->vq_used->idx == 1);
	assert(memcmp(guest_mem + 0xd200, "gues", 4) == 0);
	assert(memcmp(guest_mem + 0xd300, "t-agent", 7) == 0);

	/* A short socket write is retried by the write event. */
	console_out_len = 0;
	console_send_limit = 3;
	iov[0] = (struct iovec){ .iov_base = __DECONST(char *, "abc"), .iov_len = 3 };
	iov[1] = (struct iovec){ .iov_base = __DECONST(char *, "defgh"), .iov_len = 5 };
	pci_vtcon_sock_tx(sock.vss_port, &sock, iov, 2);
	assert(console_out_len == 3 && sock.vss_txoffset == 3 &&
	    sock.vss_txlen == 8);
	console_send_limit = 64;
	pci_vtcon_sock_write(8, EVF_WRITE, &sock);
	assert(console_out_len == 8 && memcmp(console_out, "abcdefgh", 8) == 0);
	assert(sock.vss_txlen == 0);

	reg_write(VIRTIO_PCI_COMMON_STATUS, 1, 0);
	assert(sock.vss_conn_fd == -1 && !sock.vss_port->vsp_guest_open);
	assert(!con.vsc_ready && con.vsc_msgcount == 0);
	pthread_mutex_destroy(&con.vsc_mtx);
	pthread_mutex_destroy(&con.vsc_vs.vs_isr_mtx);
}

static void
test_adaptive_batch(void)
{
	struct vtnet_moderation rx = {0}, tx = {0};
	unsigned int i, limit;

	for (i = 1; i <= 32; i *= 2) {
		limit = vtnet_batch_limit(&rx, i * 100, 31);
		assert(limit == MIN(i, 31U));
		vtnet_batch_finish(&rx, limit, limit, 31);
	}
	assert(vtnet_batch_limit(&tx, 4000, 31) == 1);
	vtnet_batch_finish(&rx, 3, 31, 31);
	assert(vtnet_batch_limit(&rx, 5000, 31) == 15);
	assert(vtnet_batch_limit(&rx, 1005000, 31) == 1);
	vtnet_batch_finish(&rx, 1, 1, 1);
	assert(vtnet_batch_limit(&rx, 1005010, 1) == 1);
}

int
main(void)
{

	test_transport();
	test_abs_config();
	test_reports();
	test_report_reset();
	test_block_queues();
	test_block_reset();
	test_network();
	test_adaptive_batch();
	test_network_multiqueue();
	test_network_rss();
	test_network_parallel_rx();
	test_console();
	pthread_mutex_destroy(&sc.vsc_vs.vs_isr_mtx);
	puts("VirtIO PCI transport, input, block, network and console tests passed");
	return (0);
}
