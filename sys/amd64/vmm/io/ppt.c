/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2011 NetApp, Inc.
 * All rights reserved.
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
 * THIS SOFTWARE IS PROVIDED BY NETAPP, INC ``AS IS'' AND
 * ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
 * ARE DISCLAIMED.  IN NO EVENT SHALL NETAPP, INC OR CONTRIBUTORS BE LIABLE
 * FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
 * DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS
 * OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
 * HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
 * LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY
 * OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF
 * SUCH DAMAGE.
 */

#include <sys/param.h>
#include <sys/systm.h>
#include <sys/bus.h>
#include <sys/kernel.h>
#include <sys/lock.h>
#include <sys/malloc.h>
#include <sys/module.h>
#include <sys/mutex.h>
#include <sys/pciio.h>
#include <sys/rman.h>
#include <sys/smp.h>
#include <sys/sx.h>
#include <sys/sysctl.h>
#include <sys/taskqueue.h>

#include <dev/pci/pcivar.h>
#include <dev/pci/pcireg.h>

#include <machine/atomic.h>
#include <machine/resource.h>
#include <machine/vmm.h>
#include <machine/vmm_dev.h>

#include <dev/vmm/vmm_ktr.h>
#include <dev/vmm/vmm_vm.h>

#include "vmm_lapic.h"

#include "iommu.h"
#include "ppt.h"
#include "vioapic.h"

/* XXX locking */

#define	MAX_MSIMSGS	32

/*
 * If the MSI-X table is located in the middle of a BAR then that MMIO
 * region gets split into two segments - one segment above the MSI-X table
 * and the other segment below the MSI-X table - with a hole in place of
 * the MSI-X table so accesses to it can be trapped and emulated.
 *
 * So, allocate a MMIO segment for each BAR register + 1 additional segment.
 */
#define	MAX_MMIOSEGS	((PCIR_MAX_BAR_0 + 1) + 1)

MALLOC_DEFINE(M_PPTMSIX, "pptmsix", "Passthru MSI-X resources");

static struct sx ppt_mtx;
SX_SYSINIT(ppt_mtx, &ppt_mtx, "ppt_mtx");
#define	PPT_LOCK()		sx_xlock(&ppt_mtx)
#define	PPT_UNLOCK()		sx_xunlock(&ppt_mtx)
#define	PPT_ASSERT_LOCKED()	sx_assert(&ppt_mtx, SA_XLOCKED)

struct pptintr_arg {				/* pptintr(pptintr_arg) */
	struct pptdev	*pptdev;
	uint64_t	addr;
	uint64_t	msg_data;
};

struct pptseg {
	vm_paddr_t	gpa;
	size_t		len;
	int		wired;
	int		wc_bar;
};

struct pptdev {
	device_t	dev;
	struct vm	*vm;			/* owner of this device */
	bool		resetting;		/* reset in progress */
	bool		suspended;
	bool		needs_bus_reset;
	bool		iommu_failed;
	bool		fresh_bus_reset;
	uint32_t	bus_reset_generation;	/* last observed conventional reset */
	int		reset_error;		/* failed reset requires recovery */
	int		reset_method;		/* most recent reset mechanism */
	int		irq_cpu;		/* -1 selects normal interrupt routing */
	int		wc_bars;		/* explicit prefetchable GPU BAR mask */
	TAILQ_ENTRY(pptdev)	next;
	SLIST_ENTRY(pptdev)	vm_next;
	struct pptseg mmio[MAX_MMIOSEGS];
	uint64_t	intx_interrupts;
	uint64_t	intx_rearms;
	struct {
		struct resource *res;
		void		*cookie;
		struct mtx	lock;
		struct vioapic_source source;
		struct task	rearm;
		int		gsi;
		bool		active;
		bool		pending;
	} intx;
	struct {
		int	num_msgs;		/* guest state */

		int	startrid;		/* host state */
		struct resource *res[MAX_MSIMSGS];
		void	*cookie[MAX_MSIMSGS];
		struct pptintr_arg arg[MAX_MSIMSGS];
	} msi;

	struct {
		int num_msgs;
		int startrid;
		int msix_table_rid;
		int msix_pba_rid;
		struct resource *msix_table_res;
		struct resource *msix_pba_res;
		struct resource **res;
		void **cookie;
		struct pptintr_arg *arg;
	} msix;
};

SYSCTL_DECL(_hw_vmm);
SYSCTL_NODE(_hw_vmm, OID_AUTO, ppt, CTLFLAG_RW | CTLFLAG_MPSAFE, 0,
    "bhyve passthru devices");

static int num_pptdevs;
SYSCTL_INT(_hw_vmm_ppt, OID_AUTO, devices, CTLFLAG_RD, &num_pptdevs, 0,
    "number of pci passthru devices");

static TAILQ_HEAD(, pptdev) pptdev_list = TAILQ_HEAD_INITIALIZER(pptdev_list);

enum {
	PPT_RESET_NONE,
	PPT_RESET_FLR,
	PPT_RESET_POWER,
	PPT_RESET_RESUME,
	PPT_RESET_BUS,
};

static int ppt_wait_for_config(device_t dev);
static int ppt_teardown_intx(struct pptdev *ppt);

static bool
ppt_config_ready(device_t dev)
{
	return (pci_config_ready(dev));
}

static int
ppt_vm_sysctl(SYSCTL_HANDLER_ARGS)
{
	struct pptdev *ppt = arg1;
	char name[VM_MAX_NAMELEN + 1] = "";

	PPT_LOCK();
	if (ppt->vm != NULL)
		strlcpy(name, vm_name(ppt->vm), sizeof(name));
	PPT_UNLOCK();
	return (sysctl_handle_string(oidp, name, sizeof(name), req));
}

static int
ppt_available_sysctl(SYSCTL_HANDLER_ARGS)
{
	struct pptdev *ppt = arg1;
	int available;

	PPT_LOCK();
	available = ppt->vm == NULL && !ppt->resetting && !ppt->suspended &&
	    ppt->reset_error == 0 && !ppt->needs_bus_reset &&
	    !ppt->iommu_failed && ppt->intx.res == NULL &&
	    ppt_config_ready(ppt->dev);
	PPT_UNLOCK();
	return (sysctl_handle_int(oidp, &available, 0, req));
}

static int
ppt_reset_status_sysctl(SYSCTL_HANDLER_ARGS)
{
	struct pptdev *ppt = arg1;
	int value;

	PPT_LOCK();
	if (arg2 == 0)
		value = ppt->reset_error;
	else if (arg2 == 1)
		value = ppt->reset_method;
	else
		value = ppt->needs_bus_reset;
	PPT_UNLOCK();
	return (sysctl_handle_int(oidp, &value, 0, req));
}

static int
ppt_irq_cpu_sysctl(SYSCTL_HANDLER_ARGS)
{
	struct pptdev *ppt = arg1;
	int cpu, error;

	PPT_LOCK();
	cpu = ppt->irq_cpu;
	PPT_UNLOCK();
	error = sysctl_handle_int(oidp, &cpu, 0, req);
	if (error != 0 || req->newptr == NULL)
		return (error);
	if (cpu < -1 || cpu > mp_maxid ||
	    (cpu >= 0 && !CPU_ISSET(cpu, &all_cpus)))
		return (EINVAL);
	PPT_LOCK();
	if (ppt->vm != NULL || ppt->resetting || ppt->suspended)
		error = EBUSY;
	else
		ppt->irq_cpu = cpu;
	PPT_UNLOCK();
	return (error);
}

/* The host authorizes WC only for complete, prefetchable display BARs. */
static int
ppt_wc_mask(struct pptdev *ppt)
{
	struct pci_map *pm;
	int bar, cap, mask = 0;
	device_t dev = ppt->dev;

	PPT_ASSERT_LOCKED();
	if (!vm_ppt_wc_supported() || !ppt_config_ready(dev) ||
	    pci_get_class(dev) != PCIC_DISPLAY)
		return (0);
	for (pm = pci_first_bar(dev); pm != NULL; pm = pci_next_bar(pm)) {
		if (pm->pm_reg < PCIR_BAR(0) || pm->pm_reg > PCIR_BAR(5) ||
		    !PCI_BAR_MEM(pm->pm_value) ||
		    (pm->pm_value & PCIM_BAR_MEM_PREFETCH) == 0)
			continue;
		bar = (pm->pm_reg - PCIR_BAR(0)) / 4;
		mask |= 1 << bar;
	}
	/* MSI-X table and pending-bit array accesses require device ordering. */
	if (pci_find_cap(dev, PCIY_MSIX, &cap) == 0) {
		bar = pci_read_config(dev, cap + PCIR_MSIX_TABLE, 4) & PCIM_MSIX_BIR_MASK;
		mask &= ~(1 << bar);
		bar = pci_read_config(dev, cap + PCIR_MSIX_PBA, 4) & PCIM_MSIX_BIR_MASK;
		mask &= ~(1 << bar);
	}
	return (mask);
}

static int
ppt_wc_sysctl(SYSCTL_HANDLER_ARGS)
{
	struct pptdev *ppt = arg1;
	int mask, i, error;

	PPT_LOCK();
	if (arg2 == 1)
		mask = ppt_wc_mask(ppt);
	else if (arg2 == 2) {
		mask = 0;
		for (i = 0; i < MAX_MMIOSEGS; i++) {
			if (ppt->mmio[i].len != 0)
				mask |= ppt->mmio[i].wc_bar;
		}
	} else
		mask = ppt->wc_bars;
	PPT_UNLOCK();
	error = sysctl_handle_int(oidp, &mask, 0, req);
	if (error != 0 || req->newptr == NULL)
		return (error);
	PPT_LOCK();
	if (ppt->vm != NULL || ppt->resetting || ppt->suspended)
		error = EBUSY;
	else if (mask < 0 || (mask & ~ppt_wc_mask(ppt)) != 0)
		error = EINVAL;
	else
		ppt->wc_bars = mask;
	PPT_UNLOCK();
	return (error);
}

static void
ppt_bind_irq(struct pptdev *ppt, struct resource *res)
{
	int error;

	PPT_ASSERT_LOCKED();
	if (ppt->irq_cpu == -1)
		return;
	error = bus_bind_intr(ppt->dev, res, ppt->irq_cpu);
	if (error != 0)
		device_printf(ppt->dev, "cannot bind interrupt to CPU %d: %d\n",
		    ppt->irq_cpu, error);
}

static int
ppt_probe(device_t dev)
{
	int bus, slot, func;
	struct pci_devinfo *dinfo;

	dinfo = (struct pci_devinfo *)device_get_ivars(dev);

	bus = pci_get_bus(dev);
	slot = pci_get_slot(dev);
	func = pci_get_function(dev);

	/*
	 * To qualify as a pci passthrough device a device must:
	 * - be allowed by administrator to be used in this role
	 * - be an endpoint device
	 */
	if ((dinfo->cfg.hdrtype & PCIM_HDRTYPE) != PCIM_HDRTYPE_NORMAL)
		return (ENXIO);
	else if (vmm_is_pptdev(bus, slot, func))
		return (0);
	else
		/*
		 * Returning BUS_PROBE_NOWILDCARD here matches devices that the
		 * SR-IOV infrastructure specified as "ppt" passthrough devices.
		 * All normal devices that did not have "ppt" specified as their
		 * driver will not be matched by this.
		 */
		return (BUS_PROBE_NOWILDCARD);
}

static int
ppt_attach(device_t dev)
{
	struct pptdev *ppt;
	uint16_t cmd, cmd1;
	int error;

	ppt = device_get_softc(dev);

	PPT_LOCK();
	cmd1 = cmd = pci_read_config(dev, PCIR_COMMAND, 2);
	if (cmd == 0xffff) {
		PPT_UNLOCK();
		return (ENXIO);
	}
	cmd |= PCIM_CMD_INTxDIS;
	cmd &= ~(PCIM_CMD_PORTEN | PCIM_CMD_MEMEN | PCIM_CMD_BUSMASTEREN);
	pci_write_config(dev, PCIR_COMMAND, cmd, 2);
	error = iommu_remove_device(iommu_host_domain(), dev, pci_get_rid(dev));
	if (error != 0) {
		pci_write_config(dev, PCIR_COMMAND, cmd1, 2);
		PPT_UNLOCK();
		return (error);
	}
	num_pptdevs++;
	TAILQ_INSERT_TAIL(&pptdev_list, ppt, next);
	ppt->dev = dev;
	ppt->bus_reset_generation = pci_get_bus_reset_generation(dev);
	ppt->irq_cpu = -1;
	ppt->wc_bars = 0;
	ppt->reset_error = 0;
	ppt->reset_method = PPT_RESET_NONE;
	PPT_UNLOCK();
	SYSCTL_ADD_PROC(device_get_sysctl_ctx(dev),
	    SYSCTL_CHILDREN(device_get_sysctl_tree(dev)), OID_AUTO, "vm",
	    CTLTYPE_STRING | CTLFLAG_RD | CTLFLAG_MPSAFE, ppt, 0, ppt_vm_sysctl,
	    "A", "Virtual machine owning this device (empty if unassigned)");
	SYSCTL_ADD_PROC(device_get_sysctl_ctx(dev),
	    SYSCTL_CHILDREN(device_get_sysctl_tree(dev)), OID_AUTO, "available",
	    CTLTYPE_INT | CTLFLAG_RD | CTLFLAG_MPSAFE, ppt, 0,
	    ppt_available_sysctl, "I", "Device available for assignment");
	SYSCTL_ADD_U64(device_get_sysctl_ctx(dev),
	    SYSCTL_CHILDREN(device_get_sysctl_tree(dev)), OID_AUTO,
	    "intx_interrupts", CTLFLAG_RD, &ppt->intx_interrupts, 0,
	    "Physical INTx assertions forwarded to a guest since attach");
	SYSCTL_ADD_U64(device_get_sysctl_ctx(dev),
	    SYSCTL_CHILDREN(device_get_sysctl_tree(dev)), OID_AUTO,
	    "intx_rearms", CTLFLAG_RD, &ppt->intx_rearms, 0,
	    "Physical INTx unmask operations after guest acknowledgement");
	SYSCTL_ADD_PROC(device_get_sysctl_ctx(dev),
	    SYSCTL_CHILDREN(device_get_sysctl_tree(dev)), OID_AUTO, "irq_cpu",
	    CTLTYPE_INT | CTLFLAG_RW | CTLFLAG_MPSAFE, ppt, 0,
	    ppt_irq_cpu_sysctl, "I", "Host CPU for MSI/MSI-X (-1 for automatic)");
	SYSCTL_ADD_PROC(device_get_sysctl_ctx(dev),
	    SYSCTL_CHILDREN(device_get_sysctl_tree(dev)), OID_AUTO, "wc_bars",
	    CTLTYPE_INT | CTLFLAG_RW | CTLFLAG_MPSAFE, ppt, 0,
	    ppt_wc_sysctl, "I", "Opt-in write-combining GPU BAR mask");
	SYSCTL_ADD_PROC(device_get_sysctl_ctx(dev),
	    SYSCTL_CHILDREN(device_get_sysctl_tree(dev)), OID_AUTO, "wc_supported",
	    CTLTYPE_INT | CTLFLAG_RD | CTLFLAG_MPSAFE, ppt, 1,
	    ppt_wc_sysctl, "I", "Eligible prefetchable GPU BAR mask");
	SYSCTL_ADD_PROC(device_get_sysctl_ctx(dev),
	    SYSCTL_CHILDREN(device_get_sysctl_tree(dev)), OID_AUTO, "wc_active",
	    CTLTYPE_INT | CTLFLAG_RD | CTLFLAG_MPSAFE, ppt, 2,
	    ppt_wc_sysctl, "I", "Currently mapped write-combining BAR mask");
	SYSCTL_ADD_PROC(device_get_sysctl_ctx(dev),
	    SYSCTL_CHILDREN(device_get_sysctl_tree(dev)), OID_AUTO, "reset_error",
	    CTLTYPE_INT | CTLFLAG_RD | CTLFLAG_MPSAFE, ppt, 0,
	    ppt_reset_status_sysctl, "I", "Last reset or resume error");
	SYSCTL_ADD_PROC(device_get_sysctl_ctx(dev),
	    SYSCTL_CHILDREN(device_get_sysctl_tree(dev)), OID_AUTO, "reset_method",
	    CTLTYPE_INT | CTLFLAG_RD | CTLFLAG_MPSAFE, ppt, 1,
	    ppt_reset_status_sysctl, "I", "Last reset (0=none, 1=FLR, 2=power, 3=resume, 4=bus)");
	SYSCTL_ADD_PROC(device_get_sysctl_ctx(dev),
	    SYSCTL_CHILDREN(device_get_sysctl_tree(dev)), OID_AUTO, "needs_bus_reset",
	    CTLTYPE_INT | CTLFLAG_RD | CTLFLAG_MPSAFE, ppt, 2,
	    ppt_reset_status_sysctl, "I", "Conventional reset required before reuse");

	if (bootverbose)
		device_printf(dev, "attached\n");

	return (0);
}

/* Disable DMA and decoding on an unassigned function. */
static int
ppt_stop_dma(device_t dev)
{
	uint16_t cmd;

	if (!ppt_config_ready(dev))
		return (ENXIO);
	cmd = pci_read_config(dev, PCIR_COMMAND, 2);
	if (cmd == 0xffff)
		return (ENXIO);
	cmd |= PCIM_CMD_INTxDIS;
	cmd &= ~(PCIM_CMD_PORTEN | PCIM_CMD_MEMEN | PCIM_CMD_BUSMASTEREN);
	pci_write_config(dev, PCIR_COMMAND, cmd, 2);
	cmd = pci_read_config(dev, PCIR_COMMAND, 2);
	if (cmd == 0xffff ||
	    (cmd & (PCIM_CMD_PORTEN | PCIM_CMD_MEMEN | PCIM_CMD_BUSMASTEREN)) != 0 ||
	    !ppt_config_ready(dev))
		return (EIO);
	return (0);
}

static int
ppt_detach(device_t dev)
{
	struct pptdev *ppt;
	int error;

	error = 0;
	ppt = device_get_softc(dev);

	PPT_LOCK();
	if (ppt->vm != NULL || ppt->resetting) {
		error = EBUSY;
		goto out;
	}
	if (ppt->reset_error != 0 || ppt->suspended || ppt->needs_bus_reset ||
	    ppt->iommu_failed) {
		error = EBUSY;
		goto out;
	}
	/* Retry cleanup of an inactive handler before freeing its softc. */
	error = ppt_teardown_intx(ppt);
	if (error != 0)
		goto out;
	/* Do not install an identity mapping for an unresponsive function. */
	error = ppt_stop_dma(dev);
	if (error != 0)
		goto out;
	if (iommu_host_domain() != NULL) {
		error = iommu_add_device(iommu_host_domain(), dev,
		    pci_get_rid(dev));
		if (error != 0)
			goto out;
	}
	num_pptdevs--;
	TAILQ_REMOVE(&pptdev_list, ppt, next);
out:
	PPT_UNLOCK();

	return (error);
}

static int
ppt_suspend(device_t dev)
{
	struct pptdev *ppt = device_get_softc(dev);
	int error = 0;

	PPT_LOCK();
	/* A host-initiated PCI bus reset must not reset a guest-owned device. */
	if (ppt->vm != NULL || ppt->resetting)
		error = EBUSY;
	else {
		/*
		 * An idle function with inaccessible configuration may need
		 * an upstream link reset. It is outside every DMA domain.
		 * A responsive function that fails to disable DMA is unsafe.
		 */
		error = ppt_stop_dma(dev);
		if (error == ENXIO)
			error = 0;
		if (error == 0)
			ppt->suspended = true;
	}
	PPT_UNLOCK();
	return (error);
}

static int
ppt_resume(device_t dev)
{
	struct pptdev *ppt = device_get_softc(dev);
	bool bus_reset;
	uint32_t generation;
	int error;

	PPT_LOCK();
	if (ppt->vm != NULL || ppt->resetting) {
		PPT_UNLOCK();
		return (EBUSY);
	}
	ppt->resetting = true;
	PPT_UNLOCK();
	error = ppt_wait_for_config(dev);
	if (error == 0)
		error = ppt_stop_dma(dev);
	PPT_LOCK();
	generation = pci_get_bus_reset_generation(dev);
	bus_reset = generation != ppt->bus_reset_generation;
	ppt->bus_reset_generation = generation;
	ppt->fresh_bus_reset = bus_reset && error == 0 && !ppt->iommu_failed;
	ppt->suspended = error != 0;
	if (error != 0)
		ppt->reset_error = error;
	else if (!ppt->iommu_failed && (bus_reset || !ppt->needs_bus_reset)) {
		ppt->needs_bus_reset = false;
		ppt->reset_error = 0;
	}
	ppt->reset_method = bus_reset ? PPT_RESET_BUS : PPT_RESET_RESUME;
	ppt->resetting = false;
	wakeup(ppt);
	PPT_UNLOCK();
	return (error);
}

static device_method_t ppt_methods[] = {
	/* Device interface */
	DEVMETHOD(device_probe,		ppt_probe),
	DEVMETHOD(device_attach,	ppt_attach),
	DEVMETHOD(device_detach,	ppt_detach),
	DEVMETHOD(device_suspend,	ppt_suspend),
	DEVMETHOD(device_resume,	ppt_resume),
	{0, 0}
};

DEFINE_CLASS_0(ppt, ppt_driver, ppt_methods, sizeof(struct pptdev));
DRIVER_MODULE(ppt, pci, ppt_driver, NULL, NULL);

static int
ppt_find(struct vm *vm, int bus, int slot, int func, struct pptdev **pptp)
{
	device_t dev;
	struct pptdev *ppt;
	int b, s, f;

	PPT_ASSERT_LOCKED();

	for (;;) {
		TAILQ_FOREACH(ppt, &pptdev_list, next) {
			dev = ppt->dev;
			b = pci_get_bus(dev);
			s = pci_get_slot(dev);
			f = pci_get_function(dev);
			if (bus == b && slot == s && func == f)
				break;
		}

		if (ppt == NULL)
			return (ENOENT);
		if (ppt->vm != vm)	/* Make sure we own this device. */
			return (EBUSY);
		if (ppt->suspended)
			return (EBUSY);
		if (!ppt->resetting)
			break;
		/*
		 * Once resetting is set, every exit from ppt_reset_device(),
		 * ppt_assign_device(), and ppt_unassign_device() reacquires
		 * ppt_mtx, clears resetting, and wakes us. The wait itself
		 * is bounded.
		 */
		sx_sleep(ppt, &ppt_mtx, 0, "pptrst", 0);
	}

	*pptp = ppt;
	return (0);
}

static void
ppt_unmap_all_mmio(struct vm *vm, struct pptdev *ppt)
{
	int i;
	struct pptseg *seg;

	for (i = 0; i < MAX_MMIOSEGS; i++) {
		seg = &ppt->mmio[i];
		if (seg->len == 0)
			continue;
		(void)vm_unmap_mmio(vm, seg->gpa, seg->len);
		bzero(seg, sizeof(struct pptseg));
	}
}

/*
 * The filter takes only the per-function spin lock and then the virtual
 * I/O APIC lock.  PCI Command is written as a word so that write-one-to-
 * clear bits in Status are never acknowledged on behalf of the guest.
 */
static int
ppt_intx_filter(void *arg)
{
	struct pptdev *ppt = arg;
	uint32_t csr;
	int result;

	result = FILTER_STRAY;
	mtx_lock_spin(&ppt->intx.lock);
	if (!ppt->intx.active || ppt->intx.pending)
		goto out;
	csr = pci_read_config(ppt->dev, PCIR_COMMAND, 4);
	if (csr == 0xffffffff || (csr & PCIM_CMD_INTxDIS) != 0 ||
	    ((csr >> 16) & PCIM_STATUS_INTxSTATE) == 0)
		goto out;
	pci_write_config(ppt->dev, PCIR_COMMAND,
	    (uint16_t)csr | PCIM_CMD_INTxDIS, 2);
	ppt->intx.pending = true;
	atomic_add_64(&ppt->intx_interrupts, 1);
	vioapic_assert_source(ppt->vm, ppt->intx.gsi, &ppt->intx.source);
	result = FILTER_HANDLED;
out:
	mtx_unlock_spin(&ppt->intx.lock);
	return (result);
}

/* Unmasking a still-pending PCIe function will generate a new assertion. */
static void
ppt_intx_rearm(void *arg, int pending __unused)
{
	struct pptdev *ppt = arg;
	uint16_t cmd;

	mtx_lock_spin(&ppt->intx.lock);
	if (ppt->intx.active && ppt->intx.pending) {
		ppt->intx.pending = false;
		cmd = pci_read_config(ppt->dev, PCIR_COMMAND, 2);
		if (cmd != 0xffff) {
			pci_write_config(ppt->dev, PCIR_COMMAND,
			    cmd & ~PCIM_CMD_INTxDIS, 2);
			atomic_add_64(&ppt->intx_rearms, 1);
		}
	}
	mtx_unlock_spin(&ppt->intx.lock);
}

/* Called with PPT_LOCK or exclusive ownership during a reset. */
static int
ppt_teardown_intx(struct pptdev *ppt)
{
	uint16_t cmd;
	int error;

	if (ppt->intx.res == NULL)
		return (0);
	mtx_lock_spin(&ppt->intx.lock);
	if (ppt->intx.active) {
		ppt->intx.active = false;
		cmd = pci_read_config(ppt->dev, PCIR_COMMAND, 2);
		if (cmd != 0xffff)
			pci_write_config(ppt->dev, PCIR_COMMAND,
			    cmd | PCIM_CMD_INTxDIS, 2);
		vioapic_cancel_source(ppt->vm, ppt->intx.gsi,
		    &ppt->intx.source);
	}
	mtx_unlock_spin(&ppt->intx.lock);

	/*
	 * On failure a filter can still be installed.  Leave its lock and
	 * resource intact, but drain all work referring to the old VM.
	 */
	error = 0;
	if (ppt->intx.cookie != NULL) {
		error = bus_teardown_intr(ppt->dev, ppt->intx.res,
		    ppt->intx.cookie);
		if (error == 0)
			ppt->intx.cookie = NULL;
	}
	taskqueue_drain(taskqueue_fast, &ppt->intx.rearm);
	if (error == 0)
		error = bus_release_resource(ppt->dev, ppt->intx.res);
	if (error != 0)
		return (error);
	mtx_destroy(&ppt->intx.lock);
	bzero(&ppt->intx, sizeof(ppt->intx));
	return (0);
}

int
ppt_setup_intx(struct vm *vm, int bus, int slot, int func, int gsi)
{
	struct pptdev *ppt;
	uint16_t cmd;
	int cap, error, pin, rid;

	if (gsi != -1 && (gsi < 16 || gsi >= vioapic_pincount(vm)))
		return (EINVAL);
	PPT_LOCK();
	error = ppt_find(vm, bus, slot, func, &ppt);
	if (error != 0)
		goto out;
	if (gsi == -1) {
		error = ppt_teardown_intx(ppt);
		goto out;
	}
	if (ppt->msi.num_msgs != 0 || ppt->msix.num_msgs != 0 ||
	    ppt->intx.res != NULL) {
		error = EBUSY;
		goto out;
	}
	/* Require a PCIe function with per-function status and masking. */
	pin = pci_read_config(ppt->dev, PCIR_INTPIN, 1);
	if (pin < 1 || pin > 4 ||
	    pci_find_cap(ppt->dev, PCIY_EXPRESS, &cap) != 0) {
		error = ENOTSUP;
		goto out;
	}
	cmd = pci_read_config(ppt->dev, PCIR_COMMAND, 2);
	if (cmd == 0xffff) {
		error = ENXIO;
		goto out;
	}
	pci_write_config(ppt->dev, PCIR_COMMAND, cmd | PCIM_CMD_INTxDIS, 2);
	cmd = pci_read_config(ppt->dev, PCIR_COMMAND, 2);
	if (cmd == 0xffff || (cmd & PCIM_CMD_INTxDIS) == 0) {
		error = ENOTSUP;
		goto out;
	}
	rid = 0;
	ppt->intx.res = bus_alloc_resource_any(ppt->dev, SYS_RES_IRQ, &rid,
	    RF_ACTIVE | RF_SHAREABLE);
	if (ppt->intx.res == NULL) {
		error = ENXIO;
		goto out;
	}
	/* pci_setup_intr() unmasks RID 0 before returning to its caller. */
	mtx_init(&ppt->intx.lock, "ppt intx", NULL, MTX_SPIN);
	TASK_INIT(&ppt->intx.rearm, 0, ppt_intx_rearm, ppt);
	ppt->intx.source.rearm = &ppt->intx.rearm;
	ppt->intx.gsi = gsi;
	ppt->intx.active = true;
	error = bus_setup_intr(ppt->dev, ppt->intx.res,
	    INTR_TYPE_NET | INTR_MPSAFE, ppt_intx_filter, NULL, ppt,
	    &ppt->intx.cookie);
	if (error == 0) {
		/* An immediate assertion can legitimately re-mask the pin. */
		mtx_lock_spin(&ppt->intx.lock);
		cmd = pci_read_config(ppt->dev, PCIR_COMMAND, 2);
		if (cmd == 0xffff)
			error = ENXIO;
		else if (!ppt->intx.pending && (cmd & PCIM_CMD_INTxDIS) != 0)
			error = ENOTSUP;
		mtx_unlock_spin(&ppt->intx.lock);
	}
	if (error != 0)
		(void)ppt_teardown_intx(ppt);
out:
	PPT_UNLOCK();
	return (error);
}

static void
ppt_teardown_msi(struct pptdev *ppt)
{
	int i, rid;
	void *cookie;
	struct resource *res;

	if (ppt->msi.num_msgs == 0)
		return;

	for (i = 0; i < ppt->msi.num_msgs; i++) {
		rid = ppt->msi.startrid + i;
		res = ppt->msi.res[i];
		cookie = ppt->msi.cookie[i];

		if (cookie != NULL)
			bus_teardown_intr(ppt->dev, res, cookie);

		if (res != NULL)
			bus_release_resource(ppt->dev, SYS_RES_IRQ, rid, res);

		ppt->msi.res[i] = NULL;
		ppt->msi.cookie[i] = NULL;
	}

	if (ppt->msi.startrid == 1)
		pci_release_msi(ppt->dev);

	ppt->msi.num_msgs = 0;
}

static void
ppt_teardown_msix_intr(struct pptdev *ppt, int idx)
{
	int rid;
	struct resource *res;
	void *cookie;

	rid = ppt->msix.startrid + idx;
	res = ppt->msix.res[idx];
	cookie = ppt->msix.cookie[idx];

	if (cookie != NULL)
		bus_teardown_intr(ppt->dev, res, cookie);

	if (res != NULL)
		bus_release_resource(ppt->dev, SYS_RES_IRQ, rid, res);

	ppt->msix.res[idx] = NULL;
	ppt->msix.cookie[idx] = NULL;
}

static void
ppt_teardown_msix(struct pptdev *ppt)
{
	int i;

	if (ppt->msix.num_msgs == 0)
		return;

	for (i = 0; i < ppt->msix.num_msgs; i++)
		ppt_teardown_msix_intr(ppt, i);

	free(ppt->msix.res, M_PPTMSIX);
	free(ppt->msix.cookie, M_PPTMSIX);
	free(ppt->msix.arg, M_PPTMSIX);

	pci_release_msi(ppt->dev);

	if (ppt->msix.msix_table_res) {
		bus_release_resource(ppt->dev, SYS_RES_MEMORY,
				     ppt->msix.msix_table_rid,
				     ppt->msix.msix_table_res);
		ppt->msix.msix_table_res = NULL;
		ppt->msix.msix_table_rid = 0;
	}
	if (ppt->msix.msix_pba_res) {
		bus_release_resource(ppt->dev, SYS_RES_MEMORY,
				     ppt->msix.msix_pba_rid,
				     ppt->msix.msix_pba_res);
		ppt->msix.msix_pba_res = NULL;
		ppt->msix.msix_pba_rid = 0;
	}

	ppt->msix.num_msgs = 0;
}

int
ppt_assigned_devices(struct vm *vm)
{
	struct pptdev *ppt;
	int num;

	vm_assert_memseg_xlocked(vm);
	num = 0;
	SLIST_FOREACH(ppt, &vm->pptdevs, vm_next)
		num++;
	return (num);
}

bool
ppt_is_mmio(struct vm *vm, vm_paddr_t gpa)
{
	int i;
	struct pptdev *ppt;
	struct pptseg *seg;

	/* Writers must freeze all of this VM's vCPUs to change the list. */
	SLIST_FOREACH(ppt, &vm->pptdevs, vm_next) {
		for (i = 0; i < MAX_MMIOSEGS; i++) {
			seg = &ppt->mmio[i];
			if (seg->len == 0)
				continue;
			if (gpa >= seg->gpa && gpa < seg->gpa + seg->len)
				return (true);
		}
	}

	return (false);
}

/*
 * Wait for config space to become accessible before restoring PCI state.
 * Give NVIDIA functions additional time to return from a reset or a
 * power transition. Check both IDs and the command register: a vendor
 * response alone does not mean that configuration is usable.
 */
static int
ppt_wait_for_config(device_t dev)
{
	return (pci_wait_for_config(dev, pci_get_vendor(dev) == 0x10de ? 5000 : 1000));
}

/*
 * Devices with no PM capability can still be usable with a prior bus
 * reset or driver-managed initialization. Report the actual mechanism
 * used, and verify both transitions when the capability is present.
 */
static int
ppt_power_reset(device_t dev, int *method, bool require_reset)
{
	int cap, error;
	uint16_t status;

	if (pci_find_cap(dev, PCIY_PMG, &cap) != 0)
		return (require_reset ? EOPNOTSUPP : 0);
	status = pci_read_config(dev, cap + PCIR_POWER_STATUS, 2);
	if (status == 0xffff)
		return (ENXIO);
	/* Some NVIDIA functions explicitly preserve state across D3hot/D0. */
	if (pci_get_vendor(dev) == 0x10de && (status & PCIM_PSTAT_NOSOFTRESET) != 0)
		return (require_reset ? EOPNOTSUPP : 0);
	*method = PPT_RESET_POWER;
	error = pci_set_powerstate(dev, PCI_POWERSTATE_D0);
	if (error == 0)
		error = ppt_wait_for_config(dev);
	if (error != 0)
		return (error);
	error = pci_set_powerstate(dev, PCI_POWERSTATE_D3);
	if (error == 0 && (!ppt_config_ready(dev) ||
	    pci_get_powerstate(dev) != PCI_POWERSTATE_D3))
		error = EIO;
	/* Always try to return the isolated function to D0. */
	if (pci_set_powerstate(dev, PCI_POWERSTATE_D0) != 0 && error == 0)
		error = EIO;
	if (error == 0)
		error = ppt_wait_for_config(dev);
	if (error == 0 && pci_get_powerstate(dev) != PCI_POWERSTATE_D0)
		error = EIO;
	return (error);
}

static int
ppt_pci_reset(device_t dev, int *method, bool require_reset)
{
	int error, ready;

	*method = PPT_RESET_NONE;
	error = ppt_wait_for_config(dev);
	if (error != 0)
		return (error);
	/* All guest interrupt resources have been released at this point. */
	error = ppt_stop_dma(dev);
	if (error != 0)
		return (error);
	pci_save_state(dev);
	if (pcie_flr(dev,
	    max(pcie_get_max_completion_timeout(dev) / 1000, 10), true))
		*method = PPT_RESET_FLR;
	else
		error = ppt_power_reset(dev, method, require_reset);

	ready = ppt_wait_for_config(dev);
	if (ready == 0) {
		pci_restore_state(dev);
		ready = ppt_stop_dma(dev);
		if (ready == 0 && pci_get_vendor(dev) == 0x10de &&
		    !pcie_wait_for_pending_transactions(dev, 1000))
			ready = EBUSY;
	}
	return (error != 0 ? error : ready);
}

static uint16_t
ppt_bar_enables(struct pptdev *ppt)
{
	struct pci_map *pm;
	uint16_t cmd;

	cmd = 0;
	for (pm = pci_first_bar(ppt->dev); pm != NULL; pm = pci_next_bar(pm)) {
		if (PCI_BAR_IO(pm->pm_value))
			cmd |= PCIM_CMD_PORTEN;
		if (PCI_BAR_MEM(pm->pm_value))
			cmd |= PCIM_CMD_MEMEN;
	}
	return (cmd);
}

int
ppt_assign_device(struct vm *vm, int bus, int slot, int func)
{
	struct pptdev *ppt;
	bool bus_reset;
	int error, method, remove_error;
	uint16_t cmd, enables;

	PPT_LOCK();
	/* Passing NULL requires the device to be unowned. */
	error = ppt_find(NULL, bus, slot, func, &ppt);
	if (error != 0)
		goto out_locked;
	error = ppt_teardown_intx(ppt);
	if (error != 0)
		goto out_locked;
	if (ppt->reset_error != 0 || ppt->needs_bus_reset || ppt->iommu_failed) {
		error = ppt->reset_error != 0 ? ppt->reset_error : EBUSY;
		goto out_locked;
	}

	ppt->resetting = true;
	ppt->vm = vm;
	bus_reset = pci_get_vendor(ppt->dev) == 0x10de && ppt->fresh_bus_reset;
	ppt->fresh_bus_reset = false;

	/* Release the lock to allow for longer reset cycles */
	PPT_UNLOCK();
	if (bus_reset) {
		method = PPT_RESET_BUS;
		error = ppt_stop_dma(ppt->dev);
		if (error == 0 && !pcie_wait_for_pending_transactions(ppt->dev, 1000))
			error = EBUSY;
	} else
		error = ppt_pci_reset(ppt->dev, &method, false);
	PPT_LOCK();
	ppt->reset_method = method;
	ppt->reset_error = error;
	if (error != 0) {
		if (pci_get_vendor(ppt->dev) == 0x10de)
			ppt->needs_bus_reset = true;
		device_printf(ppt->dev, "reset failed (%d), recover link before reuse\n",
		    error);
		goto out_reset;
	}
	cmd = pci_read_config(ppt->dev, PCIR_COMMAND, 2);
	if (cmd == 0xffff || !ppt_config_ready(ppt->dev)) {
		error = EIO;
		ppt->reset_error = error;
		ppt->needs_bus_reset = pci_get_vendor(ppt->dev) == 0x10de;
		goto out_reset;
	}

	error = iommu_add_device(vm_iommu_domain(vm), ppt->dev,
	    pci_get_rid(ppt->dev));
	if (error != 0)
		goto out_reset;
	enables = PCIM_CMD_BUSMASTEREN | ppt_bar_enables(ppt);
	cmd |= enables;
	pci_write_config(ppt->dev, PCIR_COMMAND, cmd, 2);
	cmd = pci_read_config(ppt->dev, PCIR_COMMAND, 2);
	if (cmd == 0xffff || (cmd & enables) != enables || !ppt_config_ready(ppt->dev)) {
		(void)ppt_stop_dma(ppt->dev);
		remove_error = iommu_remove_device(vm_iommu_domain(vm), ppt->dev,
		    pci_get_rid(ppt->dev));
		ppt->iommu_failed = remove_error != 0;
		error = remove_error != 0 ? remove_error : EIO;
		ppt->reset_error = error;
		ppt->needs_bus_reset = pci_get_vendor(ppt->dev) == 0x10de;
		goto out_reset;
	}
	SLIST_INSERT_HEAD(&vm->pptdevs, ppt, vm_next);
out_reset:
	if (error != 0)
		ppt->vm = NULL;
	ppt->resetting = false;
	wakeup(ppt);
out_locked:
	PPT_UNLOCK();
	return (error);
}

int
ppt_unassign_device(struct vm *vm, int bus, int slot, int func)
{
	struct pptdev *ppt;
	int error, intx_error, reset_error, method;
	uint16_t cmd;

	PPT_LOCK();
	error = ppt_find(vm, bus, slot, func, &ppt);
	if (error != 0)
		goto out;

	intx_error = ppt_teardown_intx(ppt);
	cmd = pci_read_config(ppt->dev, PCIR_COMMAND, 2);
	if (cmd != 0xffff) {
		cmd |= PCIM_CMD_INTxDIS;
		cmd &= ~PCIM_CMD_BUSMASTEREN;
		pci_write_config(ppt->dev, PCIR_COMMAND, cmd, 2);
	}
	ppt->resetting = true;

	/* Release the lock to allow for longer reset/teardown cycles */
	PPT_UNLOCK();
	ppt_unmap_all_mmio(vm, ppt);
	ppt_teardown_msi(ppt);
	ppt_teardown_msix(ppt);
	/* ppt_pci_reset gates decode only after the MSI-X table teardown. */
	reset_error = ppt_pci_reset(ppt->dev, &method,
	    pci_get_vendor(ppt->dev) == 0x10de);
	if (reset_error != 0)
		device_printf(ppt->dev, "reset failed (%d), recover link before reuse\n",
		    reset_error);
	PPT_LOCK();
	ppt->reset_method = method;
	ppt->reset_error = reset_error;
	ppt->needs_bus_reset = reset_error != 0 && pci_get_vendor(ppt->dev) == 0x10de;

	error = iommu_remove_device(vm_iommu_domain(vm), ppt->dev,
	    pci_get_rid(ppt->dev));
	if (error == 0)
		error = reset_error != 0 ? reset_error : intx_error;
	else {
		ppt->iommu_failed = true;
		ppt->reset_error = error;
	}
	SLIST_REMOVE(&vm->pptdevs, ppt, pptdev, vm_next);
	ppt->vm = NULL;
	ppt->resetting = false;
	wakeup(ppt);
out:
	PPT_UNLOCK();
	return (error);
}

int
ppt_reset_device(struct vm *vm, int bus, int slot, int func)
{
	struct pptdev *ppt;
	uint16_t cmd, enables, original_cmd;
	int error;

	PPT_LOCK();
	error = ppt_find(vm, bus, slot, func, &ppt);
	if (error != 0)
		goto out_locked;

	/*
	 * FLR takes at least 100 ms.  Reserve this function, but do not let a
	 * guest hold the global PPT lock and delay operations on other VMs.
	 */
	ppt->resetting = true;
	PPT_UNLOCK();

	original_cmd = pci_read_config(ppt->dev, PCIR_COMMAND, 2);
	if (original_cmd == 0xffff) {
		error = ENXIO;
		goto out;
	}
	if (!pcie_flr_supported(ppt->dev)) {
		error = ENOTSUP;
		goto out;
	}

	/*
	 * Disable physical INTx before releasing its handler.  This also makes
	 * an asserted Function send Deassert_INTx before FLR, as required by
	 * PCIe.
	 */
	if (ppt->intx.res != NULL) {
		if (ppt_teardown_intx(ppt) != 0) {
			error = EIO;
			goto out;
		}
		original_cmd |= PCIM_CMD_INTxDIS;
	}
	cmd = original_cmd | PCIM_CMD_INTxDIS;
	cmd &= ~PCIM_CMD_BUSMASTEREN;
	pci_write_config(ppt->dev, PCIR_COMMAND, cmd, 2);
	ppt_teardown_msi(ppt);
	ppt_teardown_msix(ppt);
	/* Gate decode after MSI-X teardown, which writes the table BAR. */
	cmd &= ~(PCIM_CMD_PORTEN | PCIM_CMD_MEMEN);
	pci_write_config(ppt->dev, PCIR_COMMAND, cmd, 2);

	/*
	 * Save the host-owned state after interrupt teardown, then restore BARs
	 * and PCIe controls after FLR.  The IOMMU domain remains intact.  bhyve
	 * removes guest BAR mappings before this ioctl; a later guest MEMEN write
	 * recreates them.
	 */
	pci_save_state(ppt->dev);

	/*
	 * A guest-requested FLR must not be escalated to a power reset.  The
	 * support check above and force=true mean that pcie_flr() cannot fail
	 * for a stable function.  If its support nevertheless disappears
	 * between the two checks, destructive preparation has already torn down
	 * host interrupt resources.  Return EIO so bhyve discards the now-stale
	 * guest interrupt state even though the FLR was not initiated.
	 */
	if (!pcie_flr(ppt->dev,
	    max(pcie_get_max_completion_timeout(ppt->dev) / 1000, 10), true)) {
		device_printf(ppt->dev, "guest FLR could not be performed\n");
		error = EIO;
		goto restore;
	}
	error = 0;

	/*
	 * Restore the decode and DMA enables which were set before the FLR;
	 * the guest command register is intentionally virtual.  Do not infer
	 * writable enables from the BAR resources here.  For example, a VF can
	 * use PF-owned BAR apertures while its own MEMEN bit is RsvdP.
	 *
	 * A post-reset readback failure does not undo the guest-visible reset.
	 */
restore:
	if (ppt_wait_for_config(ppt->dev) != 0) {
		device_printf(ppt->dev,
		    "config space unavailable after guest FLR\n");
		error = EIO;
		goto out;
	}
	pci_restore_state(ppt->dev);
	enables = original_cmd &
	    (PCIM_CMD_PORTEN | PCIM_CMD_MEMEN | PCIM_CMD_BUSMASTEREN);
	cmd = pci_read_config(ppt->dev, PCIR_COMMAND, 2);
	if (cmd == 0xffff) {
		device_printf(ppt->dev,
		    "config space unavailable after guest FLR\n");
		error = EIO;
		goto out;
	}
	cmd &= ~(PCIM_CMD_PORTEN | PCIM_CMD_MEMEN | PCIM_CMD_BUSMASTEREN |
	    PCIM_CMD_INTxDIS);
	cmd |= enables | (original_cmd & PCIM_CMD_INTxDIS);
	pci_write_config(ppt->dev, PCIR_COMMAND, cmd, 2);
	cmd = pci_read_config(ppt->dev, PCIR_COMMAND, 2);
	if (cmd == 0xffff || (cmd & enables) != enables) {
		device_printf(ppt->dev,
		    "failed to restore command register after guest FLR\n");
		error = EIO;
	}
out:
	PPT_LOCK();
	ppt->resetting = false;
	wakeup(ppt);
out_locked:
	PPT_UNLOCK();
	return (error);
}

int
ppt_unassign_all(struct vm *vm)
{
	struct pptdev *ppt, *next;
	int bus, slot, func;
	device_t dev;

	vm_assert_memseg_xlocked(vm);
	SLIST_FOREACH_SAFE(ppt, &vm->pptdevs, vm_next, next) {
		dev = ppt->dev;
		bus = pci_get_bus(dev);
		slot = pci_get_slot(dev);
		func = pci_get_function(dev);
		vm_unassign_pptdev(vm, bus, slot, func);
	}

	return (0);
}

static struct pci_map *
ppt_valid_bar_mapping(struct pptdev *ppt, vm_paddr_t hpa, size_t len)
{
	struct pci_map *pm;
	pci_addr_t base, size;

	for (pm = pci_first_bar(ppt->dev); pm != NULL; pm = pci_next_bar(pm)) {
		if (!PCI_BAR_MEM(pm->pm_value) || pm->pm_size >= sizeof(pci_addr_t) * NBBY)
			continue;
		base = pm->pm_value & PCIM_BAR_MEM_BASE;
		size = (pci_addr_t)1 << pm->pm_size;
		if (hpa >= base && len <= size && hpa - base <= size - len)
			return (pm);
	}
	return (NULL);
}

int
ppt_map_mmio(struct vm *vm, int bus, int slot, int func,
	     vm_paddr_t gpa, size_t len, vm_paddr_t hpa)
{
	int i, error, wc_bar = 0;
	struct pptseg *seg;
	struct pptdev *ppt;
	struct pci_map *bar;

	if (len % PAGE_SIZE != 0 || len == 0 || gpa % PAGE_SIZE != 0 ||
	    hpa % PAGE_SIZE != 0 || gpa + len < gpa || hpa + len < hpa)
		return (EINVAL);

	PPT_LOCK();
	error = ppt_find(vm, bus, slot, func, &ppt);
	if (error)
		goto out;

	bar = ppt_valid_bar_mapping(ppt, hpa, len);
	if (bar == NULL) {
		error = EINVAL;
		goto out;
	}
	/* A partially trapped BAR may have a host UC alias. Keep it UC. */
	if (ppt->wc_bars != 0 && bar->pm_reg >= PCIR_BAR(0) &&
	    bar->pm_reg <= PCIR_BAR(5) &&
	    hpa == (bar->pm_value & PCIM_BAR_MEM_BASE) &&
	    len == ((pci_addr_t)1 << bar->pm_size))
		wc_bar = (1 << ((bar->pm_reg - PCIR_BAR(0)) / 4)) &
		    ppt->wc_bars & ppt_wc_mask(ppt);

	error = ENOSPC;
	for (i = 0; i < MAX_MMIOSEGS; i++) {
		seg = &ppt->mmio[i];
		if (seg->len == 0) {
			error = wc_bar != 0 ? vm_map_mmio_wc(vm, gpa, len, hpa) :
			    vm_map_mmio(vm, gpa, len, hpa);
			if (error == 0) {
				seg->gpa = gpa;
				seg->len = len;
				seg->wc_bar = wc_bar;
			}
			break;
		}
	}
out:
	PPT_UNLOCK();
	return (error);
}

int
ppt_unmap_mmio(struct vm *vm, int bus, int slot, int func,
	       vm_paddr_t gpa, size_t len)
{
	int i, error;
	struct pptseg *seg;
	struct pptdev *ppt;

	PPT_LOCK();
	error = ppt_find(vm, bus, slot, func, &ppt);
	if (error)
		goto out;

	error = ENOENT;
	for (i = 0; i < MAX_MMIOSEGS; i++) {
		seg = &ppt->mmio[i];
		if (seg->gpa == gpa && seg->len == len) {
			error = vm_unmap_mmio(vm, seg->gpa, seg->len);
			if (error == 0) {
				seg->gpa = 0;
				seg->len = 0;
			}
			break;
		}
	}
out:
	PPT_UNLOCK();
	return (error);
}

static int
pptintr(void *arg)
{
	struct pptdev *ppt;
	struct pptintr_arg *pptarg;

	pptarg = arg;
	ppt = pptarg->pptdev;

	if (ppt->vm != NULL)
		lapic_intr_msi(ppt->vm, pptarg->addr, pptarg->msg_data);
	else {
		/*
		 * XXX
		 * This is not expected to happen - panic?
		 */
	}

	/*
	 * For legacy interrupts give other filters a chance in case
	 * the interrupt was not generated by the passthrough device.
	 */
	if (ppt->msi.startrid == 0)
		return (FILTER_STRAY);
	else
		return (FILTER_HANDLED);
}

int
ppt_setup_msi(struct vm *vm, int bus, int slot, int func,
	      uint64_t addr, uint64_t msg, int numvec)
{
	int i, rid, flags;
	int msi_count, startrid, error, tmp;
	struct pptdev *ppt;

	if (numvec < 0 || numvec > MAX_MSIMSGS)
		return (EINVAL);

	PPT_LOCK();
	error = ppt_find(vm, bus, slot, func, &ppt);
	if (error)
		goto out;

	/* Reject attempts to enable MSI while MSI-X is active. */
	if ((ppt->msix.num_msgs != 0 || ppt->intx.res != NULL) && numvec != 0) {
		error = EBUSY;
		goto out;
	}

	/* Free any allocated resources */
	ppt_teardown_msi(ppt);

	if (numvec == 0)		/* nothing more to do */
		goto out;

	flags = RF_ACTIVE;
	msi_count = pci_msi_count(ppt->dev);
	if (msi_count == 0) {
		startrid = 0;		/* legacy interrupt */
		msi_count = 1;
		flags |= RF_SHAREABLE;
	} else
		startrid = 1;		/* MSI */

	/*
	 * The device must be capable of supporting the number of vectors
	 * the guest wants to allocate.
	 */
	if (numvec > msi_count) {
		error = EINVAL;
		goto out;
	}

	/*
	 * Make sure that we can allocate all the MSI vectors that are needed
	 * by the guest.
	 */
	if (startrid == 1) {
		tmp = numvec;
		error = pci_alloc_msi(ppt->dev, &tmp);
		if (error)
			goto out;
		else if (tmp != numvec) {
			pci_release_msi(ppt->dev);
			error = ENOSPC;
			goto out;
		} else {
			/* success */
		}
	}

	ppt->msi.startrid = startrid;

	/*
	 * Allocate the irq resource and attach it to the interrupt handler.
	 */
	for (i = 0; i < numvec; i++) {
		ppt->msi.num_msgs = i + 1;
		ppt->msi.cookie[i] = NULL;

		rid = startrid + i;
		ppt->msi.res[i] = bus_alloc_resource_any(ppt->dev, SYS_RES_IRQ,
							 &rid, flags);
		if (ppt->msi.res[i] == NULL)
			break;

		ppt->msi.arg[i].pptdev = ppt;
		ppt->msi.arg[i].addr = addr;
		ppt->msi.arg[i].msg_data = msg + i;

		error = bus_setup_intr(ppt->dev, ppt->msi.res[i],
				       INTR_TYPE_NET | INTR_MPSAFE,
				       pptintr, NULL, &ppt->msi.arg[i],
				       &ppt->msi.cookie[i]);
		if (error != 0)
			break;
		if (startrid != 0)
			ppt_bind_irq(ppt, ppt->msi.res[i]);
	}

	if (i < numvec) {
		ppt_teardown_msi(ppt);
		error = ENXIO;
	}

out:
	PPT_UNLOCK();
	return (error);
}

int
ppt_setup_msix(struct vm *vm, int bus, int slot, int func,
	       int idx, uint64_t addr, uint64_t msg, uint32_t vector_control)
{
	struct pptdev *ppt;
	struct pci_devinfo *dinfo;
	int numvec, alloced, rid, error;
	size_t res_size, cookie_size, arg_size;

	if (idx < 0)
		return (EINVAL);
	PPT_LOCK();
	error = ppt_find(vm, bus, slot, func, &ppt);
	if (error)
		goto out;

	/* Reject attempts to enable MSI-X while MSI is active. */
	if (ppt->msi.num_msgs != 0 || ppt->intx.res != NULL) {
		error = EBUSY;
		goto out;
	}

	dinfo = device_get_ivars(ppt->dev);
	if (dinfo == NULL) {
		error = ENXIO;
		goto out;
	}

	/*
	 * First-time configuration:
	 * 	Allocate the MSI-X table
	 *	Allocate the IRQ resources
	 *	Set up some variables in ppt->msix
	 */
	if (ppt->msix.num_msgs == 0) {
		numvec = pci_msix_count(ppt->dev);
		if (numvec <= 0) {
			error = EINVAL;
			goto out;
		}

		ppt->msix.startrid = 1;
		ppt->msix.num_msgs = numvec;

		res_size = numvec * sizeof(ppt->msix.res[0]);
		cookie_size = numvec * sizeof(ppt->msix.cookie[0]);
		arg_size = numvec * sizeof(ppt->msix.arg[0]);

		ppt->msix.res = malloc(res_size, M_PPTMSIX, M_WAITOK | M_ZERO);
		ppt->msix.cookie = malloc(cookie_size, M_PPTMSIX,
					  M_WAITOK | M_ZERO);
		ppt->msix.arg = malloc(arg_size, M_PPTMSIX, M_WAITOK | M_ZERO);

		rid = dinfo->cfg.msix.msix_table_bar;
		ppt->msix.msix_table_res = bus_alloc_resource_any(ppt->dev,
					       SYS_RES_MEMORY, &rid, RF_ACTIVE);

		if (ppt->msix.msix_table_res == NULL) {
			ppt_teardown_msix(ppt);
			error = ENOSPC;
			goto out;
		}
		ppt->msix.msix_table_rid = rid;

		if (dinfo->cfg.msix.msix_table_bar !=
		    dinfo->cfg.msix.msix_pba_bar) {
			rid = dinfo->cfg.msix.msix_pba_bar;
			ppt->msix.msix_pba_res = bus_alloc_resource_any(
			    ppt->dev, SYS_RES_MEMORY, &rid, RF_ACTIVE);

			if (ppt->msix.msix_pba_res == NULL) {
				ppt_teardown_msix(ppt);
				error = ENOSPC;
				goto out;
			}
			ppt->msix.msix_pba_rid = rid;
		}

		alloced = numvec;
		error = pci_alloc_msix(ppt->dev, &alloced);
		if (error || alloced != numvec) {
			ppt_teardown_msix(ppt);
			if (error == 0)
				error = ENOSPC;
			goto out;
		}
	}

	if (idx >= ppt->msix.num_msgs) {
		error = EINVAL;
		goto out;
	}

	if ((vector_control & PCIM_MSIX_VCTRL_MASK) == 0) {
		/* Tear down the IRQ if it's already set up */
		ppt_teardown_msix_intr(ppt, idx);

		/* Allocate the IRQ resource */
		ppt->msix.cookie[idx] = NULL;
		rid = ppt->msix.startrid + idx;
		ppt->msix.res[idx] = bus_alloc_resource_any(ppt->dev, SYS_RES_IRQ,
							    &rid, RF_ACTIVE);
		if (ppt->msix.res[idx] == NULL) {
			error = ENXIO;
			goto out;
		}

		ppt->msix.arg[idx].pptdev = ppt;
		ppt->msix.arg[idx].addr = addr;
		ppt->msix.arg[idx].msg_data = msg;

		/* Setup the MSI-X interrupt */
		error = bus_setup_intr(ppt->dev, ppt->msix.res[idx],
				       INTR_TYPE_NET | INTR_MPSAFE,
				       pptintr, NULL, &ppt->msix.arg[idx],
				       &ppt->msix.cookie[idx]);
		if (error != 0) {
			bus_release_resource(ppt->dev, SYS_RES_IRQ, rid, ppt->msix.res[idx]);
			ppt->msix.cookie[idx] = NULL;
			ppt->msix.res[idx] = NULL;
			error = ENXIO;
			goto out;
		}
		ppt_bind_irq(ppt, ppt->msix.res[idx]);
	} else {
		/* Masked, tear it down if it's already been set up */
		ppt_teardown_msix_intr(ppt, idx);
	}
out:
	PPT_UNLOCK();
	return (error);
}

int
ppt_disable_msix(struct vm *vm, int bus, int slot, int func)
{
	struct pptdev *ppt;
	int error;

	PPT_LOCK();
	error = ppt_find(vm, bus, slot, func, &ppt);
	if (error != 0) {
		PPT_UNLOCK();
		return (error);
	}
	ppt_teardown_msix(ppt);
	PPT_UNLOCK();
	return (0);
}
