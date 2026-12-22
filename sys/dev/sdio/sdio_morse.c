/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Morse Micro hosted SDIO address-window and firmware staging support.
 */
#include <sys/param.h>
#include <sys/bus.h>
#include <sys/elf32.h>
#include <sys/endian.h>
#include <sys/errno.h>
#include <sys/systm.h>

#include <dev/sdio/sdio_subr.h>
#include <dev/sdio/sdio_morse.h>

/* MM6108/MM8108 address window register interface, as documented by the
 * vendor's SDIO implementation. Each function has its own 64 KiB aperture. */
#define MORSE_WINDOW_LOW	0x10000
#define MORSE_WINDOW_HIGH	0x10001
#define MORSE_WINDOW_WIDTH	0x10002
#define MORSE_WINDOW_SIZE	0x10000
#define MORSE_ACCESS_BYTE	0
#define MORSE_ACCESS_WORD	2

int
sdio_morse_init(struct sdio_morse *bus, struct sdio_func *registers,
    struct sdio_func *bulk)
{
	if (bus == NULL || registers == NULL || bulk == NULL ||
	    registers->dev == NULL || bulk->dev == NULL ||
	    registers->fn != 1 || bulk->fn != 2 ||
	    registers->vendor != SDIO_MORSE_VENDOR ||
	    bulk->vendor != SDIO_MORSE_VENDOR ||
	    device_get_parent(registers->dev) != device_get_parent(bulk->dev))
		return (EINVAL);
	memset(bus, 0, sizeof(*bus));
	bus->functions[0] = registers;
	bus->functions[1] = bulk;
	return (0);
}

/* Call after a device reset or loss of power. The shared host claim also
 * serializes the window cache with all in-flight SDIO operations. */
void
sdio_morse_invalidate(struct sdio_morse *bus)
{
	sdio_claim_host(bus->functions[0]);
	bus->valid[0] = bus->valid[1] = false;
	sdio_release_host(bus->functions[0]);
}

static int
morse_window(struct sdio_morse *bus, unsigned int function, uint32_t address,
    uint8_t width)
{
	struct sdio_func *f = bus->functions[function];
	uint32_t value = (address & 0xffff0000U) | width;
	int error;

	if (bus->valid[function] && bus->window[function] == value)
		return (0);
	bus->valid[function] = false;
	sdio_write_1(f, MORSE_WINDOW_LOW, address >> 16, &error);
	if (error != 0)
		return (error);
	sdio_write_1(f, MORSE_WINDOW_HIGH, address >> 24, &error);
	if (error != 0)
		return (error);
	sdio_write_1(f, MORSE_WINDOW_WIDTH, width, &error);
	if (error == 0) {
		bus->window[function] = value;
		bus->valid[function] = true;
	}
	return (error);
}

static int
morse_transfer(struct sdio_morse *bus, uint32_t address, uint8_t *read_buffer,
    const uint8_t *write_buffer, size_t length)
{
	unsigned int function;
	struct sdio_func *f;
	size_t done = 0;
	int error = 0;

	if (bus == NULL || bus->functions[0] == NULL ||
	    bus->functions[1] == NULL ||
	    (length != 0 && read_buffer == NULL && write_buffer == NULL) ||
	    length > (uint64_t)UINT32_MAX - address + 1)
		return (EINVAL);
	function = length > sizeof(uint32_t) ? 1 : 0;
	f = bus->functions[function];
	sdio_claim_host(f);
	while (done < length) {
		uint32_t current = address + done;
		uint32_t offset = current & (MORSE_WINDOW_SIZE - 1);
		size_t count = MIN(length - done, MORSE_WINDOW_SIZE - offset);
		uint8_t width = MORSE_ACCESS_WORD;

		/* Unaligned prefixes and tails use native byte transactions.
		 * Never allow a transfer to cross the current aperture. */
		if ((current & 3) != 0 || count < 4) {
			width = MORSE_ACCESS_BYTE;
			count = 1;
		} else
			count &= ~(size_t)3;
		error = morse_window(bus, function, current, width);
		if (error != 0)
			break;
		if (width == MORSE_ACCESS_WORD) {
			if (write_buffer != NULL)
				error = sdio_write_multi(f, offset, write_buffer + done,
				    count, true);
			else
				error = sdio_read_multi(f, offset, read_buffer + done,
				    count, true);
		} else if (write_buffer != NULL)
			sdio_write_1(f, offset, write_buffer[done], &error);
		else
			read_buffer[done] = sdio_read_1(f, offset, &error);
		if (error != 0)
			break;
		done += count;
	}
	if (error != 0)
		bus->valid[0] = bus->valid[1] = false;
	sdio_release_host(f);
	return (error);
}

int
sdio_morse_read(struct sdio_morse *bus, uint32_t address, void *data, size_t length)
{
	return (morse_transfer(bus, address, data, NULL, length));
}

int
sdio_morse_write(struct sdio_morse *bus, uint32_t address, const void *data,
    size_t length)
{
	return (morse_transfer(bus, address, NULL, data, length));
}

static bool
morse_region_allowed(const struct sdio_morse_region *regions, size_t count,
    uint32_t address, uint64_t length)
{
	for (size_t i = 0; i < count; i++)
		if (address >= regions[i].start &&
		    (uint64_t)address + length <=
		    (uint64_t)regions[i].start + regions[i].length &&
		    (uint64_t)address + length <= (uint64_t)UINT32_MAX + 1)
			return (true);
	return (false);
}

/*
 * Stage the file-backed loadable ELF32 segments into caller-approved RAM.
 * Combined hosted/self-hosted images can also contain flash segments at
 * 0x400000 and 0xc00000, which are skipped in hosted operation. Validate
 * the complete segment table before the first write. Read the staged
 * contents back after all writes, while the chip is still in reset.
 * A successful comparison checks transfer integrity only. The chip-specific
 * driver owns reset, board calibration, security-manifest and boot checks.
 */
int
sdio_morse_stage_firmware(struct sdio_morse *bus, const void *image, size_t size,
    const struct sdio_morse_region *regions, size_t region_count, uint32_t *entry)
{
	static const uint8_t padding[3] = { 0xff, 0xff, 0xff };
	const uint8_t *bytes = image;
	Elf32_Ehdr header;
	Elf32_Phdr segment;
	uint32_t offset, address, filesz, memsz, phoff, boot;
	uint16_t count;
	unsigned int loaded = 0;
	uint8_t verify[256];
	bool has_entry = false;
	int error;

	if (entry == NULL)
		return (EINVAL);
	*entry = 0;
	if (bus == NULL || image == NULL || size < sizeof(header) ||
	    regions == NULL || region_count == 0)
		return (EINVAL);
	memcpy(&header, image, sizeof(header));
	if (!IS_ELF(header) || header.e_ident[EI_CLASS] != ELFCLASS32 ||
	    header.e_ident[EI_DATA] != ELFDATA2LSB ||
	    header.e_ident[EI_VERSION] != EV_CURRENT ||
	    le32toh(header.e_version) != EV_CURRENT ||
	    le16toh(header.e_ehsize) != sizeof(header) ||
	    le16toh(header.e_phentsize) != sizeof(segment))
		return (ENOEXEC);
	phoff = le32toh(header.e_phoff);
	count = le16toh(header.e_phnum);
	boot = le32toh(header.e_entry);
	if (phoff < sizeof(header) || phoff > size || count == 0 ||
	    count > (size - phoff) / sizeof(segment) ||
	    (boot != 0 && !morse_region_allowed(regions, region_count, boot, 1)))
		return (ENOEXEC);
	for (unsigned int pass = 0; pass < 3; pass++) {
		for (unsigned int i = 0; i < count; i++) {
			uint64_t padded;

			memcpy(&segment, bytes + phoff + i * sizeof(segment), sizeof(segment));
			if (le32toh(segment.p_type) != PT_LOAD)
				continue;
			address = le32toh(segment.p_paddr);
			filesz = le32toh(segment.p_filesz);
			memsz = le32toh(segment.p_memsz);
			offset = le32toh(segment.p_offset);
			if (address == 0x400000 || address == 0xc00000 || filesz == 0)
				continue;
			padded = roundup2((uint64_t)filesz, 4);
			if ((address & 3) != 0 || filesz > memsz ||
			    offset > size || filesz > size - offset ||
			    !morse_region_allowed(regions, region_count, address,
			    MAX(padded, memsz)))
				return (ENOEXEC);
			if (pass == 0) {
				loaded++;
				if (boot >= address && boot - address < filesz)
					has_entry = true;
				continue;
			}
			if (pass == 2) {
				for (uint64_t done = 0; done < padded;) {
					size_t n = MIN(sizeof(verify), padded - done);
					size_t payload = MIN(n, filesz - done);

					error = sdio_morse_read(bus, address + done, verify, n);
					if (error != 0)
						return (error);
					if (memcmp(verify, bytes + offset + done, payload) != 0 ||
					    memcmp(verify + payload, padding, n - payload) != 0) {
						sdio_morse_invalidate(bus);
						return (EIO);
					}
					done += n;
				}
				continue;
			}
			error = sdio_morse_write(bus, address, bytes + offset, filesz);
			if (error != 0)
				return (error);
			if (padded != filesz) {
				error = sdio_morse_write(bus, address + filesz, padding,
				    padded - filesz);
				if (error != 0)
					return (error);
			}
		}
		if (loaded == 0 || (boot != 0 && !has_entry))
			return (ENOEXEC);
	}
	*entry = boot;
	return (0);
}
