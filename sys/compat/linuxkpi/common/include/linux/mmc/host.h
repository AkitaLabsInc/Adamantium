/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _LINUXKPI_LINUX_MMC_HOST_H_
#define _LINUXKPI_LINUX_MMC_HOST_H_

#include <linux/bitops.h>
#include <linux/types.h>

struct linuxkpi_mmc_host;
struct linuxkpi_mmc_host_ops {
	void (*enable_sdio_irq)(struct linuxkpi_mmc_host *, int);
};

struct linuxkpi_mmc_host {
	const struct linuxkpi_mmc_host_ops *ops;
	unsigned int max_req_size, max_blk_size, max_blk_count;
};

#define MMC_PM_KEEP_POWER	BIT(0)
#define MMC_PM_WAKE_SDIO_IRQ	BIT(1)

#ifndef LINUXKPI_SDIO_NOMAP
#define mmc_host linuxkpi_mmc_host
#define mmc_host_ops linuxkpi_mmc_host_ops
#endif
#endif
