/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Polled PCIe NVM transport for an already suspended controller. The
 * reserved, physically contiguous workspace contains all command queues,
 * DMA descriptors, bounce buffers and mutable transport state. No normal
 * NVMe request, busdma mapping, interrupt or scheduler is used.
 */
#include <sys/param.h>
#include <sys/bus.h>
#include <sys/systm.h>

#include <machine/atomic.h>
#include <machine/bus.h>
#include <machine/cpu.h>
#include <machine/cpufunc.h>
#include <machine/hibernate_nvme.h>
#include <machine/vmparam.h>
#include <x86/clock.h>
#include <x86/x86_var.h>
#include <vm/vm.h>
#include <vm/pmap.h>

#include <dev/nvme/nvme.h>
#include <geom/geom_hibernate.h>

#include "opt_pci.h"
#ifdef DEV_PCI
#include <sys/rman.h>
#include <dev/pci/pcireg.h>
#include <dev/pci/pcivar.h>
#endif

#define HIB_NVME_ENTRIES	8
#define HIB_NVME_MAX_IO		(128 * 1024)
#define HIB_NVME_TIMEOUT	30

#define REG(member) offsetof(struct nvme_registers, member)

struct hib_nvme_queue {
	uint16_t tail, head, cid;
	uint16_t phase;
	struct nvme_command sq[HIB_NVME_ENTRIES] __aligned(PAGE_SIZE);
	struct nvme_completion cq[HIB_NVME_ENTRIES] __aligned(PAGE_SIZE);
};

struct hibernate_nvme {
	struct hibernate_image_io io;
	struct g_hibernate_nvme transport;
	uint64_t physical, offset, timeout, ready_timeout;
	uint32_t stride, max_io;
	device_t pci;
	int msix_cap, msi_cap;
	uint16_t msix_ctrl, msi_ctrl, command;
	bool interrupts_masked;
	bool started, failed;
	struct hib_nvme_queue queues[2];
	uint64_t prp[HIB_NVME_MAX_IO / PAGE_SIZE - 1] __aligned(PAGE_SIZE);
	uint8_t data[HIB_NVME_MAX_IO] __aligned(PAGE_SIZE);
};

static int
mask_interrupts(struct hibernate_nvme *s)
{
#ifdef DEV_PCI
	s->command = pci_read_config(s->pci, PCIR_COMMAND, 2);
	if (s->command == UINT16_MAX)
		return (ENXIO);
	if (pci_find_cap(s->pci, PCIY_MSIX, &s->msix_cap) == 0)
		s->msix_ctrl = pci_read_config(s->pci, s->msix_cap + PCIR_MSIX_CTRL, 2);
	else
		s->msix_cap = 0;
	if (pci_find_cap(s->pci, PCIY_MSI, &s->msi_cap) == 0)
		s->msi_ctrl = pci_read_config(s->pci, s->msi_cap + PCIR_MSI_CTRL, 2);
	else
		s->msi_cap = 0;
	if (s->msix_ctrl == UINT16_MAX || s->msi_ctrl == UINT16_MAX)
		return (ENXIO);
	s->interrupts_masked = true;
	pci_write_config(s->pci, PCIR_COMMAND, s->command | PCIM_CMD_INTxDIS, 2);
	if (s->msix_cap != 0)
		pci_write_config(s->pci, s->msix_cap + PCIR_MSIX_CTRL,
		    s->msix_ctrl | PCIM_MSIXCTRL_FUNCTION_MASK, 2);
	if (s->msi_cap != 0)
		pci_write_config(s->pci, s->msi_cap + PCIR_MSI_CTRL,
		    s->msi_ctrl & ~PCIM_MSICTRL_MSI_ENABLE, 2);
	if ((pci_read_config(s->pci, PCIR_COMMAND, 2) & PCIM_CMD_INTxDIS) == 0 ||
	    (s->msix_cap != 0 && (pci_read_config(s->pci,
	    s->msix_cap + PCIR_MSIX_CTRL, 2) & PCIM_MSIXCTRL_FUNCTION_MASK) == 0) ||
	    (s->msi_cap != 0 && (pci_read_config(s->pci,
	    s->msi_cap + PCIR_MSI_CTRL, 2) & PCIM_MSICTRL_MSI_ENABLE) != 0))
		return (EIO);
	return (0);
#else
	return (EOPNOTSUPP);
#endif
}

static void
restore_interrupts(struct hibernate_nvme *s)
{
#ifdef DEV_PCI
	if (!s->interrupts_masked)
		return;
	if (s->msix_cap != 0)
		pci_write_config(s->pci, s->msix_cap + PCIR_MSIX_CTRL, s->msix_ctrl, 2);
	if (s->msi_cap != 0)
		pci_write_config(s->pci, s->msi_cap + PCIR_MSI_CTRL, s->msi_ctrl, 2);
	pci_write_config(s->pci, PCIR_COMMAND, s->command, 2);
	s->interrupts_masked = false;
#endif
}

static uint32_t
read_reg(struct hibernate_nvme *s, bus_size_t reg)
{
	return (bus_read_4(&s->transport.registers, reg));
}

static void
write_reg(struct hibernate_nvme *s, bus_size_t reg, uint32_t value)
{
	bus_write_4(&s->transport.registers, reg, value);
}

static void
write_address(struct hibernate_nvme *s, bus_size_t reg, uint64_t value)
{
	write_reg(s, reg, (uint32_t)value);
	write_reg(s, reg + 4, value >> 32);
}

static uint64_t
physical(struct hibernate_nvme *s, const void *p)
{
	return (s->physical + ((uintptr_t)p - (uintptr_t)s));
}

static int
wait_status(struct hibernate_nvme *s, uint32_t mask, uint32_t value,
    uint64_t timeout)
{
	uint64_t start = rdtsc_ordered();
	uint32_t status;

	for (;;) {
		status = read_reg(s, REG(csts));
		if (status == UINT32_MAX)
			return (ENXIO);
		if ((status & mask) == value)
			return (0);
		if (rdtsc_ordered() - start >= timeout)
			return (ETIMEDOUT);
		cpu_spinwait();
	}
}

static int
reset(struct hibernate_nvme *s)
{
	uint32_t cc = read_reg(s, REG(cc));
	int error;

	if (cc == UINT32_MAX)
		return (ENXIO);
	if ((cc & NVMEM(NVME_CC_REG_EN)) != 0) {
		error = wait_status(s, NVMEM(NVME_CSTS_REG_RDY),
		    NVMEM(NVME_CSTS_REG_RDY), s->ready_timeout);
		if (error != 0)
			return (error);
		write_reg(s, REG(cc), cc & ~NVMEM(NVME_CC_REG_EN));
	}
	return (wait_status(s, NVMEM(NVME_CSTS_REG_RDY), 0, s->ready_timeout));
}

static int
submit(struct hibernate_nvme *s, unsigned int id, struct nvme_command *cmd)
{
	struct hib_nvme_queue *q = &s->queues[id];
	struct nvme_completion *cpl = &q->cq[q->head];
	uint64_t start;
	uint16_t status;

	if (s->failed)
		return (EIO);
	cmd->cid = ++q->cid;
	q->sq[q->tail] = *cmd;
	q->tail = (q->tail + 1) % HIB_NVME_ENTRIES;
	atomic_thread_fence_seq_cst();
	write_reg(s, REG(doorbell) + (2 * id) * s->stride, q->tail);
	start = rdtsc_ordered();
	for (;;) {
		status = atomic_load_acq_16(&cpl->status);
		if (NVME_STATUS_GET_P(status) == q->phase)
			break;
		if (rdtsc_ordered() - start >= s->timeout) {
			s->failed = true;
			return (ETIMEDOUT);
		}
		if (NVMEV(NVME_CSTS_REG_CFS, read_reg(s, REG(csts))) != 0)
			goto fail;
		cpu_spinwait();
	}
	if (cpl->sqid != id || cpl->sqhd != q->tail || cpl->cid != cmd->cid ||
	    NVME_STATUS_GET_SC(status) != 0 || NVME_STATUS_GET_SCT(status) != 0)
		goto fail;
	q->head = (q->head + 1) % HIB_NVME_ENTRIES;
	if (q->head == 0)
		q->phase ^= 1;
	atomic_thread_fence_seq_cst();
	write_reg(s, REG(doorbell) + (2 * id + 1) * s->stride, q->head);
	return (0);
fail:
	s->failed = true;
	return (EIO);
}

static int
identify(struct hibernate_nvme *s)
{
	struct nvme_controller_data *controller = (void *)s->data;
	struct nvme_namespace_data *ns = (void *)s->data;
	struct nvme_command cmd = {
	    .opc = NVME_OPC_IDENTIFY, .cdw10 = 1,
	    .prp1 = physical(s, s->data) };
	uint8_t format;
	int error;

	error = submit(s, 0, &cmd);
	if (error != 0)
		return (error);
	if (memcmp(controller->sn, s->transport.serial, sizeof(controller->sn)) != 0 ||
	    controller->mic != 0 || controller->nn < s->transport.nsid)
		return (ENXIO);
	if (controller->mdts != 0 && controller->mdts < 32 - PAGE_SHIFT)
		s->max_io = MIN(s->max_io, 1U << (PAGE_SHIFT + controller->mdts));
	cmd = (struct nvme_command){ .opc = NVME_OPC_IDENTIFY,
	    .nsid = s->transport.nsid, .prp1 = physical(s, s->data) };
	error = submit(s, 0, &cmd);
	if (error != 0)
		return (error);
	format = nvme_ns_data_format_index(ns);
	if (format > ns->nlbaf || ns->lbaf[format] != s->transport.lbaf ||
	    ns->nsze != s->transport.sectors || ns->dps != 0 || ns->nmic != 0 ||
	    ns->nsattr != 0 ||
	    memcmp(ns->nguid, s->transport.nguid, sizeof(ns->nguid)) != 0 ||
	    memcmp(ns->eui64, s->transport.eui64, sizeof(ns->eui64)) != 0 ||
	    s->max_io < s->io.block_size)
		return (ENXIO);
	return (0);
}

static int
request(struct hibernate_nvme *s, uint8_t opc, uint64_t offset, size_t len)
{
	struct nvme_command cmd = { .opc = opc, .nsid = s->transport.nsid };
	uint64_t lba, addr;
	size_t pages;

	if (!s->started || s->failed)
		return (EIO);
	if (len != 0) {
		lba = (s->offset + offset) / s->io.block_size;
		cmd.cdw10 = (uint32_t)lba;
		cmd.cdw11 = lba >> 32;
		cmd.cdw12 = len / s->io.block_size - 1;
		addr = physical(s, s->data);
		cmd.prp1 = addr;
		pages = howmany(len, PAGE_SIZE);
		if (pages == 2)
			cmd.prp2 = addr + PAGE_SIZE;
		else if (pages > 2) {
			for (size_t i = 1; i < pages; i++)
				s->prp[i - 1] = addr + i * PAGE_SIZE;
			cmd.prp2 = physical(s, s->prp);
		}
	}
	return (submit(s, 1, &cmd));
}

static int
io_read(void *arg, uint64_t offset, void *buffer, size_t len)
{
	struct hibernate_nvme *s = arg;
	uint8_t *p = buffer;
	uint32_t block = s->io.block_size;
	size_t within, n, transfer;
	int error;

	if (offset > s->io.size || len > s->io.size - offset ||
	    (buffer == NULL && len != 0))
		return (EINVAL);
	while (len != 0) {
		within = offset % block;
		n = MIN(len, s->max_io - within);
		transfer = roundup2(n + within, block);
		error = request(s, NVME_OPC_READ, offset - within, transfer);
		if (error != 0)
			return (error);
		memcpy(p, s->data + within, n);
		offset += n;
		p += n;
		len -= n;
	}
	return (0);
}

static int
io_write(void *arg, uint64_t offset, const void *buffer, size_t len)
{
	struct hibernate_nvme *s = arg;
	const uint8_t *p = buffer;
	size_t n;
	int error;

	if (offset > s->io.size || len > s->io.size - offset ||
	    offset % s->io.block_size != 0 || len % s->io.block_size != 0 ||
	    (buffer == NULL && len != 0))
		return (EINVAL);
	while (len != 0) {
		n = MIN(len, s->max_io);
		memcpy(s->data, p, n);
		error = request(s, NVME_OPC_WRITE, offset, n);
		if (error != 0)
			return (error);
		offset += n;
		p += n;
		len -= n;
	}
	return (0);
}

static int
io_flush(void *arg)
{
	return (request(arg, NVME_OPC_FLUSH, 0, 0));
}

size_t
hibernate_nvme_workspace_size(void)
{
	return (round_page(sizeof(struct hibernate_nvme)));
}

int
hibernate_nvme_prepare(struct hibernate_nvme **result, uint64_t paddr,
    size_t bytes, const struct g_hibernate_disk *disk)
{
	struct hibernate_nvme *s;
	size_t required = hibernate_nvme_workspace_size();
	uint32_t block = disk->sector_size;

	if (disk->type != G_HIBERNATE_DISK_NVME_PCI ||
	    paddr == 0 || paddr % PAGE_SIZE != 0 || bytes < required ||
	    paddr >= (UINT64_C(1) << 32) || required > (UINT64_C(1) << 32) - paddr ||
	    tsc_freq == 0 || tsc_freq > UINT64_MAX / 128 ||
	    block < 512 || block > PAGE_SIZE || !powerof2(block) ||
	    disk->length == 0 || disk->offset % block != 0 ||
	    disk->length % block != 0 || disk->offset > UINT64_MAX - disk->length ||
	    disk->nvme.nsid == 0 || disk->nvme.max_io < block ||
	    (disk->offset + disk->length) / block > disk->nvme.sectors ||
	    disk->nvme.registers.r_size < REG(doorbell) + 4 * sizeof(uint32_t))
		return (EINVAL);
	s = (void *)PHYS_TO_DMAP(paddr);
	memset(s, 0, sizeof(*s));
	s->physical = paddr;
	s->offset = disk->offset;
	s->transport = disk->nvme;
	s->pci = disk->pci;
	s->max_io = rounddown(MIN(HIB_NVME_MAX_IO, disk->nvme.max_io), block);
	s->timeout = s->ready_timeout = tsc_freq * HIB_NVME_TIMEOUT;
	s->io = (struct hibernate_image_io){ .arg = s, .size = disk->length,
	    .block_size = block, .read = io_read, .write = io_write, .flush = io_flush };
	*result = s;
	return (0);
}

int
hibernate_nvme_start(struct hibernate_nvme *s)
{
	struct nvme_command cmd;
	uint32_t lo, hi, cc, status;
	int error;

	lo = read_reg(s, REG(cap_lo));
	hi = read_reg(s, REG(cap_hi));
	cc = read_reg(s, REG(cc));
	status = read_reg(s, REG(csts));
	if (status == UINT32_MAX || lo == UINT32_MAX ||
	    NVMEV(NVME_CSTS_REG_CFS, status) != 0 ||
	    ((cc & NVMEM(NVME_CC_REG_EN)) != 0 &&
	    NVME_CSTS_GET_SHST(status) != NVME_SHST_COMPLETE))
		return (EBUSY);
	s->stride = sizeof(uint32_t) << NVME_CAP_HI_DSTRD(hi);
	if (!NVME_CAP_HI_CSS_NVM(hi) || NVME_CAP_HI_MPSMIN(hi) != 0 ||
	    NVME_CAP_LO_MQES(lo) + 1 < HIB_NVME_ENTRIES ||
	    s->transport.registers.r_size < REG(doorbell) + 3 * s->stride + 4)
		return (EOPNOTSUPP);
	s->ready_timeout = (tsc_freq / 2) * MAX(1, NVME_CAP_LO_TO(lo));
	error = mask_interrupts(s);
	if (error != 0)
		return (error);
	error = reset(s);
	if (error != 0)
		return (error);
	s->queues[0].phase = s->queues[1].phase = 1;
	write_reg(s, REG(aqa), ((HIB_NVME_ENTRIES - 1) << 16) |
	    (HIB_NVME_ENTRIES - 1));
	write_address(s, REG(asq), physical(s, s->queues[0].sq));
	write_address(s, REG(acq), physical(s, s->queues[0].cq));
	atomic_thread_fence_seq_cst();
	write_reg(s, REG(cc), NVMEM(NVME_CC_REG_EN) |
	    NVMEF(NVME_CC_REG_IOSQES, 6) | NVMEF(NVME_CC_REG_IOCQES, 4));
	error = wait_status(s, NVMEM(NVME_CSTS_REG_RDY) | NVMEM(NVME_CSTS_REG_CFS),
	    NVMEM(NVME_CSTS_REG_RDY), s->ready_timeout);
	if (error == 0)
		error = identify(s);
	if (error != 0)
		return (error);
	cmd = (struct nvme_command){ .opc = NVME_OPC_SET_FEATURES,
	    .cdw10 = NVME_FEAT_NUMBER_OF_QUEUES };
	error = submit(s, 0, &cmd);
	if (error != 0)
		return (error);
	cmd = (struct nvme_command){ .opc = NVME_OPC_CREATE_IO_CQ,
	    .prp1 = physical(s, s->queues[1].cq),
	    .cdw10 = ((HIB_NVME_ENTRIES - 1) << 16) | 1,
	    .cdw11 = NVME_CREATE_IO_CQ_PC };
	error = submit(s, 0, &cmd);
	if (error != 0)
		return (error);
	cmd = (struct nvme_command){ .opc = NVME_OPC_CREATE_IO_SQ,
	    .prp1 = physical(s, s->queues[1].sq),
	    .cdw10 = ((HIB_NVME_ENTRIES - 1) << 16) | 1,
	    .cdw11 = (1 << 16) | NVME_CREATE_IO_SQ_PC };
	error = submit(s, 0, &cmd);
	if (error == 0)
		s->started = true;
	return (error);
}

const struct hibernate_image_io *
hibernate_nvme_io(struct hibernate_nvme *s)
{
	return (&s->io);
}

int
hibernate_nvme_stop(struct hibernate_nvme *s)
{
	int error = 0, reset_error;

	/* Shut down normally after the durable image flush. Even after an
	 * error, reset must be acknowledged before any DMA pages are released. */
	if (s->started && !s->failed) {
		write_reg(s, REG(cc), read_reg(s, REG(cc)) |
		    NVMEF(NVME_CC_REG_SHN, NVME_SHN_NORMAL));
		error = wait_status(s, NVMEM(NVME_CSTS_REG_SHST),
		    NVMEF(NVME_CSTS_REG_SHST, NVME_SHST_COMPLETE), s->timeout);
	}
	s->started = false;
	reset_error = reset(s);
	if (reset_error == 0)
		restore_interrupts(s);
	return (reset_error != 0 ? reset_error : error);
}
