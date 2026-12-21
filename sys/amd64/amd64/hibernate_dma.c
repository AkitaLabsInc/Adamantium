/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * PCI DMA ownership fencing for the software hibernation transport and
 * full-device suspend rehearsal. Restore each endpoint's original bus-master
 * permission before its driver resumes.
 */
#include <sys/param.h>
#include <sys/bus.h>
#include <sys/kernel.h>
#include <sys/malloc.h>
#include <sys/sysctl.h>
#include <sys/systm.h>

#include <machine/hibernate_dma.h>
#include <machine/hibernate_pci.h>

#include "opt_pci.h"

SYSCTL_DECL(_hw_hibernate);
static int dma_test;
static unsigned int dma_cycles, dma_endpoints;
SYSCTL_INT(_hw_hibernate, OID_AUTO, dma_test, CTLFLAG_RW | CTLFLAG_MPSAFE,
    &dma_test, 0, "Fence PCI endpoint DMA during an ACPI suspend bounce");
SYSCTL_UINT(_hw_hibernate, OID_AUTO, dma_test_cycles, CTLFLAG_RD,
    &dma_cycles, 0, "Completed PCI DMA fence and restore cycles");
SYSCTL_UINT(_hw_hibernate, OID_AUTO, dma_test_endpoints, CTLFLAG_RD,
    &dma_endpoints, 0, "Endpoints checked during the last DMA test cycle");

bool
hibernate_dma_test_enabled(void)
{
	return (dma_test != 0);
}

#ifdef DEV_PCI
#include <sys/pciio.h>
#include <dev/pci/pcireg.h>
#include <dev/pci/pcivar.h>

static MALLOC_DEFINE(M_HIBERNATE_DMA, "hibernate_dma", "Hibernation PCI DMA journal");

struct hibernate_dma_endpoint {
	device_t dev;
	bool busmaster;
};

struct hibernate_dma_guard {
	size_t count;
	struct hibernate_dma_endpoint endpoints[];
};

int
hibernate_dma_fingerprint(const uint8_t *nonce, uint8_t *digest)
{
	struct hibernate_pci_fingerprint fp = {0};
	struct pci_devinfo *dinfo;
	uint32_t id, class, subsystem;

	bus_topo_assert();
	STAILQ_FOREACH(dinfo, &pci_devq, pci_links) {
		pcicfgregs *cfg = &dinfo->cfg;

		if ((cfg->hdrtype & PCIM_HDRTYPE) != PCIM_HDRTYPE_NORMAL)
			continue;
		id = pci_read_config(cfg->dev, PCIR_VENDOR, 4);
		class = pci_read_config(cfg->dev, PCIR_REVID, 4);
		subsystem = pci_read_config(cfg->dev, PCIR_SUBVEND_0, 4);
		if (id == UINT32_MAX || class == UINT32_MAX)
			return (ENXIO);
		hibernate_pci_add(&fp, cfg->domain, cfg->bus, cfg->slot, cfg->func,
		    id, class, subsystem);
	}
	hibernate_pci_finish(&fp, nonce, digest);
	return (0);
}

bool
hibernate_pci_dma_ready(device_t dev)
{
	uint16_t command = pci_read_config(dev, PCIR_COMMAND, 2);

	return (command != UINT16_MAX && pci_get_powerstate(dev) == PCI_POWERSTATE_D0 &&
	    (command & (PCIM_CMD_MEMEN | PCIM_CMD_BUSMASTEREN)) ==
	    (PCIM_CMD_MEMEN | PCIM_CMD_BUSMASTEREN));
}

int
hibernate_pci_dma_fence(device_t dev)
{
	uint16_t command;
	int error;

	error = pci_disable_busmaster(dev);
	if (error != 0)
		return (error);
	command = pci_read_config(dev, PCIR_COMMAND, 2);
	if (command == UINT16_MAX || (command & PCIM_CMD_BUSMASTEREN) != 0)
		return (EIO);
	if (!pcie_wait_for_pending_transactions(dev, 1000))
		return (ETIMEDOUT);
	return (0);
}

int
hibernate_pci_dma_enable(device_t dev)
{
	uint16_t command;
	int error;

	error = pci_enable_busmaster(dev);
	if (error != 0)
		return (error);
	command = pci_read_config(dev, PCIR_COMMAND, 2);
	return (command != UINT16_MAX && (command & PCIM_CMD_BUSMASTEREN) != 0 ? 0 : EIO);
}

static int
restore_endpoints(struct hibernate_dma_guard *guard)
{
	int error = 0, result;

	for (size_t i = guard->count; i != 0; i--) {
		const struct hibernate_dma_endpoint *entry = &guard->endpoints[i - 1];

		if (!entry->busmaster)
			continue;
		result = hibernate_pci_dma_enable(entry->dev);
		if (result != 0) {
			device_printf(entry->dev, "hibernation DMA permission restore failed: %d\n", result);
			if (error == 0)
				error = result;
		}
	}
	return (error);
}

int
hibernate_dma_quiesce(struct hibernate_dma_guard **result)
{
	struct hibernate_dma_guard *guard;
	struct pci_devinfo *dinfo;
	device_t dev;
	uint16_t command;
	int error;

	bus_topo_assert();
	*result = NULL;
	/* Drivers and filesystems are already suspended, so do not wait for
	 * memory pressure or perform any I/O while allocating this journal. */
	guard = malloc(sizeof(*guard) + (size_t)pci_numdevs * sizeof(guard->endpoints[0]),
	    M_HIBERNATE_DMA, M_NOWAIT | M_ZERO);
	if (guard == NULL)
		return (ENOMEM);
	STAILQ_FOREACH(dinfo, &pci_devq, pci_links) {
		/* Bridges forward transactions for downstream endpoints. Fence
		 * the endpoint functions while preserving the configuration path. */
		if ((dinfo->cfg.hdrtype & PCIM_HDRTYPE) != PCIM_HDRTYPE_NORMAL)
			continue;
		dev = dinfo->cfg.dev;
		command = pci_read_config(dev, PCIR_COMMAND, 2);
		if (command == UINT16_MAX) {
			error = ENXIO;
			goto fail;
		}
		KASSERT(guard->count < pci_numdevs, ("PCI topology changed under lock"));
		guard->endpoints[guard->count++] = (struct hibernate_dma_endpoint){
		    .dev = dev, .busmaster = (command & PCIM_CMD_BUSMASTEREN) != 0 };
		error = hibernate_pci_dma_fence(dev);
		if (error != 0)
			goto fail;
	}
	*result = guard;
	return (0);
fail:
	device_printf(dev, "hibernation DMA fence failed: %d\n", error);
	(void)restore_endpoints(guard);
	free(guard, M_HIBERNATE_DMA);
	return (error);
}

int
hibernate_dma_restore(struct hibernate_dma_guard *guard)
{
	int error;

	bus_topo_assert();
	if (guard == NULL)
		return (0);
	error = restore_endpoints(guard);
	if (error == 0) {
		dma_endpoints = guard->count;
		dma_cycles++;
	}
	free(guard, M_HIBERNATE_DMA);
	return (error);
}

int
hibernate_dma_cold_resume(struct hibernate_dma_guard *guard)
{
	int error = 0, result;

	bus_topo_assert();
	if (guard == NULL)
		return (EINVAL);
	for (size_t i = 0; i < guard->count; i++) {
		result = hibernate_pci_dma_fence(guard->endpoints[i].dev);
		if (result != 0 && error == 0)
			error = result;
	}
	if (error == 0) {
		dma_endpoints = guard->count;
		dma_cycles++;
	}
	free(guard, M_HIBERNATE_DMA);
	return (error);
}
#else
int
hibernate_dma_fingerprint(const uint8_t *nonce __unused, uint8_t *digest __unused)
{
	return (EOPNOTSUPP);
}

bool
hibernate_pci_dma_ready(device_t dev __unused)
{
	return (false);
}

int
hibernate_pci_dma_fence(device_t dev __unused)
{
	return (EOPNOTSUPP);
}

int
hibernate_pci_dma_enable(device_t dev __unused)
{
	return (EOPNOTSUPP);
}

int
hibernate_dma_quiesce(struct hibernate_dma_guard **result)
{
	*result = NULL;
	return (EOPNOTSUPP);
}

int
hibernate_dma_restore(struct hibernate_dma_guard *guard __unused)
{
	return (0);
}

int
hibernate_dma_cold_resume(struct hibernate_dma_guard *guard __unused)
{
	return (EOPNOTSUPP);
}
#endif
