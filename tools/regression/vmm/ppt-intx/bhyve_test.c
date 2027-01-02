/* SPDX-License-Identifier: BSD-2-Clause */
/* Exercise the bhyve PCI register paths against a simulated PPT owner. */
#undef NDEBUG
#include <sys/param.h>
#include <assert.h>
#include <err.h>
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sysexits.h>

#include "sys/queue.h"
#include "dev/pci/pcireg.h"

#ifndef __packed
#define	__packed	__attribute__((packed))
#endif
#ifndef __unused
#define	__unused	__attribute__((unused))
#endif

#define	GSI	20
#define	MSI	0x40
#define	MSIX	0x50
#define	PCIE	0x60

struct pci_devinst;
struct pci_devemu {
	void (*pe_lintr_update)(struct pci_devinst *);
};
struct pci_irq { int ioapic_irq; };
struct intxinfo { struct pci_irq ii_irq; };
struct businfo { struct { struct intxinfo si_intpins[4]; } slotinfo[1]; };
static struct businfo bus;
static struct businfo *pci_businfo[] = {&bus};
#define	pci_irq_route(pi, irq)	((irq)->ioapic_irq = GSI)
#define	pci_irq_intline(irq)	11
#define	pci_irq_assert(pi)	abort()
#define	pci_irq_deassert(pi)	abort()
#define	register_bar(pi, i)	abort()
#define	unregister_bar(pi, i)	abort()
#define	romen(pi)		false
static void pci_lintr_update(struct pci_devinst *);

struct pcisel { int pc_bus, pc_dev, pc_func; };
struct passthru_mmio_mapping { int unused; };
typedef void *cfgread_handler;
typedef void *cfgwrite_handler;
static uint16_t status_write;

static uint32_t
passthru_read_config(struct pcisel *sel, int off, int bytes)
{
	assert(off == PCIE + PCIER_DEVICE_CTL && bytes == 2);
	return (0);
}

static void
passthru_write_config(struct pcisel *sel, int off, int bytes, uint32_t val)
{
	/* Guest Command writes must never touch the physical Command word. */
	assert(bytes == 2 && (off == PCIR_STATUS || off == PCIE + PCIER_DEVICE_CTL));
	if (off == PCIR_STATUS)
		status_write = val;
	else
		assert((val & PCIEM_CTL_INITIATE_FLR) == 0);
}

static enum { NONE, LINE, MESSAGE, TABLE } owner;
static int resets, reset_error, changes;
struct vmctx;

static int
vm_setup_pptdev_intx(struct vmctx *vm, int bus, int slot, int fn, int gsi)
{
	assert(bus == 1 && slot == 2 && fn == 3);
	if (gsi == -1) {
		assert(owner == LINE);
		owner = NONE;
	} else {
		assert(gsi == GSI && owner == NONE);
		owner = LINE;
	}
	changes++;
	return (0);
}

static int
vm_setup_pptdev_msi(struct vmctx *vm, int bus, int slot, int fn,
    uint64_t addr, uint32_t data, int count)
{
	if (count != 0) {
		assert(owner == NONE || owner == MESSAGE);
		owner = MESSAGE;
	} else if (owner == MESSAGE)
		owner = NONE;
	return (0);
}

static int
vm_setup_pptdev_msix(struct vmctx *vm, int bus, int slot, int fn, int entry,
    uint64_t addr, uint32_t data, uint32_t control)
{
	assert(owner == NONE || owner == TABLE);
	owner = TABLE;
	return (0);
}

static int
vm_disable_pptdev_msix(struct vmctx *vm, int bus, int slot, int fn)
{
	if (owner == TABLE)
		owner = NONE;
	return (0);
}

static int
vm_reset_pptdev(struct vmctx *vm, int bus, int slot, int fn)
{
	resets++;
	if (reset_error == 0 || reset_error == EIO)
		owner = NONE;
	if (reset_error == 0)
		return (0);
	errno = reset_error;
	return (-1);
}

#include "bhyve.inc"

static struct pci_devemu emul = { .pe_lintr_update = passthru_update_intx };
static struct msix_table_entry table[2];
static struct pci_devinst pi = {
	.pi_d = &emul,
	.pi_lintr = { .pin = 1, .lock = PTHREAD_MUTEX_INITIALIZER },
	.pi_msix = { .table = table, .table_count = 2 }
};
static struct passthru_softc sc = {
	.psc_pi = &pi,
	.psc_sel = { .pc_bus = 1, .pc_dev = 2, .pc_func = 3 },
	.psc_io_mtx = PTHREAD_MUTEX_INITIALIZER,
	.psc_msi = { .capoff = MSI, .msgctrl = PCIM_MSICTRL_64BIT },
	.psc_msix = { .capoff = MSIX },
	.psc_pcie = { .capoff = PCIE }
};

static void
write_reg(int off, int size, uint32_t value)
{
	if (passthru_cfgwrite_default(&sc, &pi, off, size, value) != 0) {
		/* pci_cfgrw() finishes emulated Command byte and word writes. */
		assert(off == PCIR_COMMAND || off == PCIR_COMMAND + 1);
		pci_emul_cmdsts_write(&pi, off, value, size);
	}
	assert(sc.psc_intx_active == (owner == LINE));
}

static void
test_command(void)
{
	uint32_t value;

	/* Opt-in only. The PCI Interrupt Line register is not the GSI. */
	pci_lintr_route(&pi);
	assert(owner == NONE && changes == 0);
	sc.psc_intx = true;
	pci_lintr_route(&pi);
	assert(owner == LINE && changes == 1);
	assert(pci_get_cfgdata8(&pi, PCIR_INTLINE) == 11);
	write_reg(PCIR_COMMAND + 1, 1, PCIM_CMD_INTxDIS >> 8);
	assert(owner == NONE && changes == 2);
	assert(passthru_cfgread_default(&sc, &pi, PCIR_COMMAND + 1, 1, &value) == -1);
	assert(pci_get_cfgdata8(&pi, PCIR_COMMAND + 1) == (PCIM_CMD_INTxDIS >> 8));
	write_reg(PCIR_COMMAND, 1, PCIM_CMD_BUSMASTEREN);
	assert(owner == NONE && changes == 2);
	write_reg(PCIR_COMMAND, 2, 0);
	assert(owner == LINE);
	write_reg(PCIR_COMMAND, 4, (PCIM_STATUS_RMABORT << 16) | PCIM_CMD_INTxDIS);
	assert(owner == NONE && status_write == PCIM_STATUS_RMABORT);
	write_reg(PCIR_COMMAND, 4, 0);
	assert(owner == LINE);
}

static void
test_message_transitions(void)
{
	pci_set_cfgdata16(&pi, MSI + 2, PCIM_MSICTRL_64BIT | PCIM_MSICTRL_VECTOR);
	write_reg(MSI + 2, 1, PCIM_MSICTRL_MSI_ENABLE);
	assert(owner == MESSAGE && pi.pi_msi.enabled);
	write_reg(MSI + 3, 1, 0);
	assert(pci_get_cfgdata16(&pi, MSI + 2) ==
	    (PCIM_MSICTRL_64BIT | PCIM_MSICTRL_VECTOR | PCIM_MSICTRL_MSI_ENABLE));
	write_reg(PCIR_COMMAND, 2, PCIM_CMD_INTxDIS);
	assert(owner == MESSAGE);
	write_reg(MSI + 2, 2, 0);
	assert(owner == NONE);
	write_reg(PCIR_COMMAND, 2, 0);
	assert(owner == LINE);
	write_reg(MSI, 4, PCIM_MSICTRL_MSI_ENABLE << 16);
	assert(owner == MESSAGE);
	write_reg(MSI + 2, 1, 0);
	assert(owner == LINE);

	pci_set_cfgdata16(&pi, MSIX + 2, 1);
	write_reg(MSIX + 3, 1, PCIM_MSIXCTRL_MSIX_ENABLE >> 8);
	assert(owner == TABLE && pi.pi_msix.enabled);
	write_reg(MSIX + 2, 1, 0xff);
	assert(pci_get_cfgdata16(&pi, MSIX + 2) == (PCIM_MSIXCTRL_MSIX_ENABLE | 1));
	write_reg(MSIX + 2, 2, PCIM_MSIXCTRL_MSIX_ENABLE | PCIM_MSIXCTRL_FUNCTION_MASK);
	assert(owner == TABLE && pi.pi_msix.function_mask);
	write_reg(MSIX + 3, 1, 0);
	assert(owner == LINE);
}

static void
test_flr(void)
{
	int before;

	/* Failure before interrupt teardown leaves the old route intact. */
	before = changes;
	reset_error = ENOTSUP;
	assert(passthru_reset(&sc) == ENOTSUP);
	assert(owner == LINE && changes == before);
	reset_error = 0;
	write_reg(PCIE + PCIER_DEVICE_CTL, 2, PCIEM_CTL_INITIATE_FLR);
	assert(owner == LINE && changes == before + 1);

	/* Successful FLR clears the message state and guest INTx Disable. */
	write_reg(MSIX + 2, 2, PCIM_MSIXCTRL_MSIX_ENABLE);
	write_reg(PCIR_COMMAND, 2, PCIM_CMD_INTxDIS);
	assert(owner == TABLE);
	assert(passthru_reset(&sc) == 0 && owner == LINE);
	assert(!pi.pi_msix.enabled && table[0].vector_control == PCIM_MSIX_VCTRL_MASK);
	assert(pci_get_cfgdata16(&pi, PCIR_COMMAND) == 0);

	/* A destructive failure cannot install a new physical IRQ. */
	reset_error = EIO;
	assert(passthru_reset(&sc) == EIO);
	assert(owner == NONE && !sc.psc_intx_active && resets == 4);
}

int
main(void)
{
	pi.pi_arg = &sc;
	test_command();
	test_message_transitions();
	test_flr();
	puts("bhyve INTx routing, Command, MSI, MSI-X and FLR passed");
	return (0);
}
