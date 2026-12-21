/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _LINUXKPI_LINUX_MMC_CARD_H_
#define _LINUXKPI_LINUX_MMC_CARD_H_

#include <linux/device.h>
#include <linux/mmc/host.h>

struct linuxkpi_sdio_func;
struct linuxkpi_mmc_card {
	struct device dev;
	struct linuxkpi_mmc_host *host;
	struct linuxkpi_sdio_func *sdio_func[7];
	unsigned int sdio_funcs;
	bool uhs;
};

static inline bool
mmc_card_uhs(const struct linuxkpi_mmc_card *card)
{
	return (card->uhs);
}

#ifndef LINUXKPI_SDIO_NOMAP
#define mmc_card linuxkpi_mmc_card
#endif
#endif
