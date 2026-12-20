/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#undef NDEBUG
#include <assert.h>
#include "../pci_ivshmem.c"

static uint8_t memory[IVSHMEM_SIZE_MIN];
static int maps, unmaps;
static bool reject_map;

nvlist_t *
find_config_node(const char *path)
{
	return (strcmp(path, "pci.0") == 0 ||
	    strcmp(path, "pci.0.8.0") == 0 ? (nvlist_t *)&memory : NULL);
}

const char *
get_config_value_node(const nvlist_t *node __unused, const char *name)
{
	if (strcmp(name, "device") == 0)
		return ("ivshmem");
	if (strcmp(name, "size") == 0)
		return ("1M");
	return (NULL);
}

bool
get_config_bool_node_default(const nvlist_t *node __unused,
    const char *name __unused, bool value)
{
	return (value);
}

const char *
vm_get_name(struct vmctx *ctx __unused)
{
	return ("ivshmem-test");
}

void *
vm_create_devmem(struct vmctx *ctx __unused, int segid, const char *name,
    size_t len)
{
	assert(segid == VM_IVSHMEM && strcmp(name, "ivshmem") == 0);
	assert(len == sizeof(memory));
	memset(memory, 0xab, sizeof(memory));
	return (memory);
}

int
vm_mmap_memseg(struct vmctx *ctx __unused, vm_paddr_t gpa __unused, int segid,
    vm_ooffset_t offset, size_t len, int prot)
{
	assert(segid == VM_IVSHMEM && offset == 0 && len == sizeof(memory));
	assert(prot == (PROT_READ | PROT_WRITE));
	maps++;
	if (reject_map) {
		errno = EINVAL;
		return (-1);
	}
	return (0);
}

int
vm_munmap_memseg(struct vmctx *ctx __unused, vm_paddr_t gpa __unused, size_t len)
{
	assert(len == sizeof(memory));
	unmaps++;
	return (0);
}

void
pci_emul_alloc_bar(struct pci_devinst *pi, int idx, enum pcibar_type type,
    uint64_t size)
{
	pi->pi_bar[idx].type = type;
	pi->pi_bar[idx].size = size;
	if (type == PCIBAR_MEM64)
		pi->pi_bar[idx].lobits = PCIM_BAR_MEM_64;
}

int
main(void)
{
	struct pci_devinst pi = {0};
	struct pci_ivshmem_softc *sc;

	assert(pci_ivshmem_configure() == sizeof(memory));
	assert(pci_ivshmem_reserve(NULL) == 0 && memory[0] == 0);
	memory[0] = 0xab;
	assert(pci_ivshmem_init(&pi, (nvlist_t *)&memory) == 0 && memory[0] == 0);
	sc = pi.pi_arg;
	assert(pci_get_cfgdata16(&pi, PCIR_VENDOR) == IVSHMEM_VENDOR);
	assert(pci_get_cfgdata16(&pi, PCIR_DEVICE) == IVSHMEM_DEVICE);
	assert(pci_get_cfgdata8(&pi, PCIR_REVID) == 1);
	assert(pi.pi_bar[0].size == IVSHMEM_REG_SIZE);
	assert(pi.pi_bar[2].size == sizeof(memory));
	assert((pi.pi_bar[2].lobits & PCIM_BAR_MEM_PREFETCH) != 0);
	assert(pci_ivshmem_read(&pi, 0, 8, 4) == 0);
	pci_ivshmem_write(&pi, 0, 12, 4, 0xffffffff);
	assert(pci_ivshmem_read(&pi, 0, 8, 4) == 0);
	pci_ivshmem_write(&pi, 2, 64, 4, 0x12345678);
	assert(pci_ivshmem_read(&pi, 2, 64, 4) == 0x12345678);
	assert(memory[64] == 0x78);
	pci_ivshmem_write(&pi, 2, sizeof(memory) - 2, 4, 0xabcdef);
	assert(pci_ivshmem_read(&pi, 2, sizeof(memory) - 2, 4) == 0);
	pci_ivshmem_baraddr(&pi, 2, 1, 0x80000000);
	assert(sc->mapped && maps == 1);
	pci_ivshmem_baraddr(&pi, 2, 1, 0x81000000);
	assert(sc->mapped && maps == 2 && unmaps == 1);
	pci_ivshmem_baraddr(&pi, 2, 0, 0);
	assert(!sc->mapped && unmaps == 2);
	reject_map = true;
	pci_ivshmem_baraddr(&pi, 2, 1, 0x90000000);
	assert(!sc->mapped && maps == 3);
	assert(pci_ivshmem_read(&pi, 2, 64, 4) == 0x12345678);
	free(sc);
	puts("IVSHMEM configuration, device memory, BAR relocation and bounds passed");
	return (0);
}
