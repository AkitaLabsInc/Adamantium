/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _DEV_SDIO_SDIO_TRANSFER_H_
#define _DEV_SDIO_SDIO_TRANSFER_H_

#include <sys/param.h>
#include <sys/errno.h>
#ifndef _KERNEL
#include <stdbool.h>
#endif
#include <dev/mmc/mmcreg.h>

/* SDIO CMD52/CMD53 use a 17-bit register address. */
static inline bool
sdio_transfer_range(uint32_t address, uint32_t length, bool increment)
{
	return (address < 0x20000U &&
	    (!increment || length <= 0x20000U - address));
}

static inline bool
sdio_cis_range(uint32_t address, uint32_t length)
{
	const uint32_t end = SD_IO_CIS_START + SD_IO_CIS_SIZE;

	return (address >= SD_IO_CIS_START && address < end &&
	    length <= end - address);
}

/* CCCR IENx bit zero enables the card-wide interrupt output. Preserve
 * other functions' enables when registering or releasing one callback. */
static inline uint8_t
sdio_irq_enable(uint8_t value, unsigned int function, bool enable)
{
	if (function == 0 || function > 7)
		return (value);
	if (enable)
		return (value | (1U << function) | 1U);
	value &= ~(1U << function);
	return ((value & 0xfe) != 0 ? value : value & ~1U);
}

/* R5 status occupies bits 15:8; bits 7:0 are the CMD52 read data. */
static inline int
sdio_r5_error(uint32_t response)
{
	if (response & R5_COM_CRC_ERROR)
		return (EILSEQ);
	if (response & R5_ILLEGAL_COMMAND)
		return (EOPNOTSUPP);
	if (response & R5_FUNCTION_NUMBER)
		return (ENXIO);
	if (response & R5_OUT_OF_RANGE)
		return (EINVAL);
	if (response & R5_ERROR)
		return (EIO);
	return (0);
}

static inline uint32_t
sdio_byte_count(uint32_t size, uint16_t blocksize)
{
	return (MIN(MIN(size, blocksize), 512U));
}

#endif
