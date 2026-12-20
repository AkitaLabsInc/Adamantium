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

/* Guest RAM, PCI config space, and interrupts for the transport tests. */
static _Alignas(16) uint8_t guest_mem[0x10000];
static unsigned int interrupts;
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
	memset(guest_mem, 0, sizeof(guest_mem));
	memset(&pi, 0, sizeof(pi));
	memset(&sc, 0, sizeof(sc));
	interrupts = event_enables = 0;
	vi_softc_linkup(&sc.vsc_vs, &vtinput_vi_consts, &sc, &pi, sc.vsc_queues);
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

int
main(void)
{

	test_transport();
	test_abs_config();
	test_reports();
	test_report_reset();
	puts("VirtIO PCI transport and input tests passed");
	return (0);
}
