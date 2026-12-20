/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Plain IVSHMEM PCI interface backed by a private VMM device-memory segment.
 */

#include <sys/param.h>
#include <sys/endian.h>
#include <sys/mman.h>
#include <sys/stat.h>

#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <libutil.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sysexits.h>
#include <unistd.h>

#include <dev/vmm/vmm_mem.h>
#include <vmmapi.h>

#include "config.h"
#include "config_schema.h"
#include "pci_emul.h"
#include "pci_ivshmem.h"

#define IVSHMEM_VENDOR		0x1af4
#define IVSHMEM_DEVICE		0x1110
#define IVSHMEM_REG_SIZE	256
#define IVSHMEM_MEM_BAR		2
#define IVSHMEM_SIZE_MIN	(1 * 1024 * 1024UL)
#define IVSHMEM_SIZE_DEFAULT	(64 * 1024 * 1024UL)
#define IVSHMEM_SIZE_MAX	(512 * 1024 * 1024UL)

static const struct config_option ivshmem_config_options[] = {
	{ "size", CONFIG_OPTION_STRING },
	{ "viewer", CONFIG_OPTION_BOOL },
};
static const struct config_option_set ivshmem_config_option_set = {
	.prefix = "pci.B.S.F.",
	.options = ivshmem_config_options,
	.count = nitems(ivshmem_config_options),
};
CONFIG_OPTION_SET(ivshmem_config_option_set);

struct pci_ivshmem_softc {
	uint64_t gpa;
	bool mapped;
};

static size_t shared_size;
static void *shared_memory;
static bool shared_viewer;

static size_t
ivshmem_parse_size(const nvlist_t *nvl)
{
	const char *value;
	uint64_t size;

	value = get_config_value_node(nvl, "size");
	if (value == NULL)
		return (IVSHMEM_SIZE_DEFAULT);
	if (expand_number(value, &size) != 0 || size < IVSHMEM_SIZE_MIN ||
	    size > IVSHMEM_SIZE_MAX || !powerof2(size))
		errx(EX_USAGE, "ivshmem: size must be a power of two from 1M to 512M");
	return (size);
}

/*
 * Inspect the configuration before allocating system memory.  The host
 * admission check includes the shared region, and only one region per VM
 * can be exported through the device-memory interface.
 */
size_t
pci_ivshmem_configure(void)
{
	char path[sizeof("pci.XXX.XX.X")];
	nvlist_t *nvl;
	const char *device;
	int bus, slot, func;

	shared_size = 0;
	shared_viewer = false;
	for (bus = 0; bus <= PCI_BUSMAX; bus++) {
		snprintf(path, sizeof(path), "pci.%d", bus);
		if (find_config_node(path) == NULL)
			continue;
		for (slot = 0; slot <= PCI_SLOTMAX; slot++) {
			for (func = 0; func <= PCI_FUNCMAX; func++) {
				snprintf(path, sizeof(path), "pci.%d.%d.%d",
				    bus, slot, func);
				nvl = find_config_node(path);
				if (nvl == NULL)
					continue;
				device = get_config_value_node(nvl, "device");
				if (device == NULL || strcmp(device, "ivshmem") != 0)
					continue;
				if (shared_size != 0)
					errx(EX_USAGE, "Only one ivshmem device is supported");
				shared_size = ivshmem_parse_size(nvl);
				shared_viewer = get_config_bool_node_default(nvl,
				    "viewer", false);
			}
		}
	}
	return (shared_size);
}

int
pci_ivshmem_reserve(struct vmctx *ctx)
{
	char path[MAXPATHLEN];
	struct group *group;
	struct stat st;
	int fd, error;

	if (shared_size == 0)
		return (0);

	shared_memory = vm_create_devmem(ctx, VM_IVSHMEM, "ivshmem", shared_size);
	if (shared_memory == MAP_FAILED)
		return (-1);
	/* Commit the pages before another guest can pass admission. */
	memset(shared_memory, 0, shared_size);
	if (!shared_viewer)
		return (0);

	/*
	 * An administrator can explicitly expose this region to a local
	 * desktop viewer. Grant wheel read access only to this device;
	 * other VM memory and guest-agent endpoints retain their modes.
	 */
	if (geteuid() != 0) {
		errno = EPERM;
		return (-1);
	}
	group = getgrnam("wheel");
	if (group == NULL) {
		errno = ENOENT;
		return (-1);
	}
	if (snprintf(path, sizeof(path), "/dev/vmm.io/%s.ivshmem",
	    vm_get_name(ctx)) >= (int)sizeof(path)) {
		errno = ENAMETOOLONG;
		return (-1);
	}
	fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd == -1)
		return (-1);
	error = fstat(fd, &st);
	if (error == 0 && (!S_ISCHR(st.st_mode) || st.st_uid != 0)) {
		errno = EPERM;
		error = -1;
	}
	if (error == 0)
		error = fchown(fd, 0, group->gr_gid);
	if (error == 0)
		error = fchmod(fd, 0640);
	if (error != 0) {
		int saved = errno;

		(void)close(fd);
		errno = saved;
	} else
		error = close(fd);
	return (error);
}

static void
pci_ivshmem_baraddr(struct pci_devinst *pi, int bar, int enabled, uint64_t gpa)
{
	struct pci_ivshmem_softc *sc = pi->pi_arg;

	if (bar != IVSHMEM_MEM_BAR)
		return;
	if (sc->mapped) {
		if (enabled && sc->gpa == gpa)
			return;
		if (vm_munmap_memseg(pi->pi_vmctx, sc->gpa, shared_size) != 0)
			err(EX_OSERR, "ivshmem: cannot remove previous BAR mapping");
		sc->mapped = false;
	}
	if (enabled) {
		if (vm_mmap_memseg(pi->pi_vmctx, gpa, VM_IVSHMEM, 0, shared_size,
		    PROT_READ | PROT_WRITE) != 0) {
			/* PCI probing can temporarily place a BAR outside the
			 * guest physical address space. MMIO emulation remains
			 * available until the next valid BAR assignment. */
			warn("ivshmem: direct BAR mapping");
			return;
		}
		sc->gpa = gpa;
		sc->mapped = true;
	}
}

/*
 * Revision 1 with no interrupt server: IVPosition is zero, legacy
 * interrupt bits are reserved and doorbell writes have no effect.
 * The data BAR normally bypasses emulation via the VMM mapping.
 */
static uint64_t
pci_ivshmem_read(struct pci_devinst *pi __unused, int bar, uint64_t off, int size)
{
	uint64_t value = 0;

	if (bar == IVSHMEM_MEM_BAR && size > 0 && size <= (int)sizeof(value) &&
	    off <= shared_size && (uint64_t)size <= shared_size - off) {
		memcpy(&value, (uint8_t *)shared_memory + off, size);
		return (le64toh(value));
	}
	return (0);
}

static void
pci_ivshmem_write(struct pci_devinst *pi __unused, int bar, uint64_t off,
    int size, uint64_t value)
{
	if (bar == IVSHMEM_MEM_BAR && size > 0 && size <= (int)sizeof(value) &&
	    off <= shared_size && (uint64_t)size <= shared_size - off) {
		value = htole64(value);
		memcpy((uint8_t *)shared_memory + off, &value, size);
	}
}

static int
pci_ivshmem_init(struct pci_devinst *pi, nvlist_t *nvl)
{
	struct pci_ivshmem_softc *sc;

	if (shared_memory == NULL || shared_memory == MAP_FAILED ||
	    shared_size != ivshmem_parse_size(nvl))
		return (EINVAL);
	sc = calloc(1, sizeof(*sc));
	if (sc == NULL)
		return (ENOMEM);
	pi->pi_arg = sc;

	/* A monitor reboot reuses the segment. Drop stale application data. */
	memset(shared_memory, 0, shared_size);
	pci_set_cfgdata16(pi, PCIR_VENDOR, IVSHMEM_VENDOR);
	pci_set_cfgdata16(pi, PCIR_DEVICE, IVSHMEM_DEVICE);
	pci_set_cfgdata16(pi, PCIR_SUBVEND_0, IVSHMEM_VENDOR);
	pci_set_cfgdata16(pi, PCIR_SUBDEV_0, IVSHMEM_DEVICE);
	pci_set_cfgdata8(pi, PCIR_CLASS, PCIC_MEMORY);
	pci_set_cfgdata8(pi, PCIR_SUBCLASS, PCIS_MEMORY_RAM);
	pci_set_cfgdata8(pi, PCIR_REVID, 1);
	pci_emul_alloc_bar(pi, 0, PCIBAR_MEM32, IVSHMEM_REG_SIZE);
	pci_emul_alloc_bar(pi, IVSHMEM_MEM_BAR, PCIBAR_MEM64, shared_size);
	pi->pi_bar[IVSHMEM_MEM_BAR].lobits |= PCIM_BAR_MEM_PREFETCH;
	pci_set_cfgdata32(pi, PCIR_BAR(IVSHMEM_MEM_BAR),
	    pi->pi_bar[IVSHMEM_MEM_BAR].lobits);

	return (0);
}

static const struct pci_devemu pci_de_ivshmem = {
	.pe_emu = "ivshmem",
	.pe_init = pci_ivshmem_init,
	.pe_barread = pci_ivshmem_read,
	.pe_barwrite = pci_ivshmem_write,
	.pe_baraddr = pci_ivshmem_baraddr,
	/* External writers and an application protocol preclude a coherent
	 * checkpoint without explicit coordination. */
};
PCI_EMUL_SET(pci_de_ivshmem);
