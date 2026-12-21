/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _LINUXKPI_LINUX_MMC_SDIO_FUNC_H_
#define _LINUXKPI_LINUX_MMC_SDIO_FUNC_H_

#include <linux/device.h>
#include <linux/device/driver.h>
#include <linux/errno.h>
#include <linux/mmc/card.h>
#include <linux/mod_devicetable.h>

struct linuxkpi_sdio_func;
typedef void linuxkpi_sdio_irq_handler_t(struct linuxkpi_sdio_func *);

struct linuxkpi_sdio_func {
	struct device dev;
	struct linuxkpi_mmc_card *card;
	void *native;
	unsigned int num, max_blksize, cur_blksize, enable_timeout;
	uint16_t vendor, device;
	uint8_t class;
	linuxkpi_sdio_irq_handler_t *irq_handler;
};

struct linuxkpi_sdio_driver {
	const char *name;
	const struct sdio_device_id *id_table;
	int (*probe)(struct linuxkpi_sdio_func *, const struct sdio_device_id *);
	void (*remove)(struct linuxkpi_sdio_func *);
	void (*shutdown)(struct linuxkpi_sdio_func *);
	struct device_driver drv;
	driver_t bsddriver;
};

#define SDIO_ANY_ID	((uint16_t)~0)
#define SDIO_DEVICE(v, d)	.class = 0xff, .vendor = (v), .device = (d)
#define SDIO_DEVICE_CLASS(c)	.class = (c), .vendor = SDIO_ANY_ID, \
				.device = SDIO_ANY_ID

int linuxkpi_sdio_register_driver(struct linuxkpi_sdio_driver *);
int linuxkpi_sdio_unregister_driver(struct linuxkpi_sdio_driver *);
int linuxkpi_sdio_driver_event(module_t, int, void *);
void linuxkpi_sdio_claim_host(struct linuxkpi_sdio_func *);
void linuxkpi_sdio_release_host(struct linuxkpi_sdio_func *);
int linuxkpi_sdio_enable_func(struct linuxkpi_sdio_func *);
int linuxkpi_sdio_disable_func(struct linuxkpi_sdio_func *);
int linuxkpi_sdio_set_block_size(struct linuxkpi_sdio_func *, unsigned int);
int linuxkpi_sdio_claim_irq(struct linuxkpi_sdio_func *, linuxkpi_sdio_irq_handler_t *);
int linuxkpi_sdio_release_irq(struct linuxkpi_sdio_func *);
uint8_t linuxkpi_sdio_readb(struct linuxkpi_sdio_func *, unsigned int, int *);
uint16_t linuxkpi_sdio_readw(struct linuxkpi_sdio_func *, unsigned int, int *);
uint32_t linuxkpi_sdio_readl(struct linuxkpi_sdio_func *, unsigned int, int *);
void linuxkpi_sdio_writeb(struct linuxkpi_sdio_func *, uint8_t, unsigned int, int *);
void linuxkpi_sdio_writew(struct linuxkpi_sdio_func *, uint16_t, unsigned int, int *);
void linuxkpi_sdio_writel(struct linuxkpi_sdio_func *, uint32_t, unsigned int, int *);
uint8_t linuxkpi_sdio_f0_readb(struct linuxkpi_sdio_func *, unsigned int, int *);
void linuxkpi_sdio_f0_writeb(struct linuxkpi_sdio_func *, uint8_t, unsigned int, int *);
int linuxkpi_sdio_memcpy_fromio(struct linuxkpi_sdio_func *, void *, unsigned int, int);
int linuxkpi_sdio_memcpy_toio(struct linuxkpi_sdio_func *, unsigned int, const void *, int);
int linuxkpi_sdio_readsb(struct linuxkpi_sdio_func *, void *, unsigned int, int);
int linuxkpi_sdio_writesb(struct linuxkpi_sdio_func *, unsigned int, const void *, int);
unsigned int linuxkpi_sdio_align_size(struct linuxkpi_sdio_func *, unsigned int);

static inline void
linuxkpi_sdio_set_drvdata(struct linuxkpi_sdio_func *func, void *data)
{
	dev_set_drvdata(&func->dev, data);
}

static inline void *
linuxkpi_sdio_get_drvdata(struct linuxkpi_sdio_func *func)
{
	return (dev_get_drvdata(&func->dev));
}

/* Power preservation has to be negotiated with the actual CAM host. */
static inline int
sdio_set_host_pm_flags(struct linuxkpi_sdio_func *func __unused, unsigned int flags)
{
	return (flags != 0 ? -EOPNOTSUPP : 0);
}

static inline unsigned int
sdio_get_host_pm_caps(struct linuxkpi_sdio_func *func __unused)
{
	return (0);
}

#ifndef LINUXKPI_SDIO_NOMAP
#define sdio_func linuxkpi_sdio_func
#define sdio_driver linuxkpi_sdio_driver
#define sdio_irq_handler_t linuxkpi_sdio_irq_handler_t
#define sdio_set_drvdata linuxkpi_sdio_set_drvdata
#define sdio_get_drvdata linuxkpi_sdio_get_drvdata
#define sdio_register_driver linuxkpi_sdio_register_driver
#define sdio_unregister_driver linuxkpi_sdio_unregister_driver
#define sdio_claim_host linuxkpi_sdio_claim_host
#define sdio_release_host linuxkpi_sdio_release_host
#define sdio_enable_func linuxkpi_sdio_enable_func
#define sdio_disable_func linuxkpi_sdio_disable_func
#define sdio_set_block_size linuxkpi_sdio_set_block_size
#define sdio_claim_irq linuxkpi_sdio_claim_irq
#define sdio_release_irq linuxkpi_sdio_release_irq
#define sdio_readb linuxkpi_sdio_readb
#define sdio_readw linuxkpi_sdio_readw
#define sdio_readl linuxkpi_sdio_readl
#define sdio_writeb linuxkpi_sdio_writeb
#define sdio_writew linuxkpi_sdio_writew
#define sdio_writel linuxkpi_sdio_writel
#define sdio_f0_readb linuxkpi_sdio_f0_readb
#define sdio_f0_writeb linuxkpi_sdio_f0_writeb
#define sdio_memcpy_fromio linuxkpi_sdio_memcpy_fromio
#define sdio_memcpy_toio linuxkpi_sdio_memcpy_toio
#define sdio_readsb linuxkpi_sdio_readsb
#define sdio_writesb linuxkpi_sdio_writesb
#define sdio_align_size linuxkpi_sdio_align_size
/* Native SDIO child PNP information is published by the CAM sdiob bus. */
#define MODULE_DEVICE_TABLE_BUS_sdio(_bus, _table) \
	MODULE_PNP_INFO("V8:class;V16:vendor;V16:device", sdiob, \
	    lkpi_ ## _table, _table, nitems(_table) - 1)
#define module_sdio_driver(driver) \
static moduledata_t driver##_module = { \
	#driver, linuxkpi_sdio_driver_event, &(driver) \
}; \
DECLARE_MODULE(driver, driver##_module, SI_SUB_DRIVERS, SI_ORDER_MIDDLE); \
MODULE_DEPEND(driver, linuxkpi_sdio, 1, 1, 1)
#endif
#endif
