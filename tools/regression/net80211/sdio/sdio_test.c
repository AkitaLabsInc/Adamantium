/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Exercise LinuxKPI SDIO attachment and I/O through a simulated newbus card.
 */
#include <sys/param.h>
#include <sys/bus.h>
#include <sys/kernel.h>
#include <sys/module.h>
#include <sys/systm.h>

#include <dev/mmc/mmcreg.h>
#include <dev/sdio/sdio_subr.h>
#include <dev/sdio/sdiob.h>
#include "sdio_if.h"

#define LINUXKPI_SDIO_NOMAP
#include <linux/mmc/sdio_func.h>

#define CHECK(expr) do { \
	if (!(expr)) { \
		printf("sdio_test: %s failed at line %d\n", #expr, __LINE__); \
		return (EINVAL); \
	} \
} while (0)

struct test_card {
	struct sdio_func funcs[3];
	uint8_t registers[3][1024];
	sdio_irq_handler_t *irq;
	void *irq_arg;
	unsigned int claims;
};

static struct linuxkpi_sdio_func *functions[2];
static unsigned int interrupts;

static void
test_claim(device_t dev)
{
	struct test_card *card = device_get_softc(dev);
	card->claims++;
}

static void
test_release(device_t dev)
{
	struct test_card *card = device_get_softc(dev);
	KASSERT(card->claims != 0, ("unbalanced SDIO host claim"));
	card->claims--;
}

static int
test_read(device_t dev, uint8_t fn, uint32_t addr, uint8_t *val)
{
	struct test_card *card = device_get_softc(dev);

	if (fn >= nitems(card->registers) || addr >= sizeof(card->registers[0]))
		return (EINVAL);
	*val = card->registers[fn][addr];
	return (0);
}

static int
test_write(device_t dev, uint8_t fn, uint32_t addr, uint8_t val)
{
	struct test_card *card = device_get_softc(dev);

	if (fn >= nitems(card->registers) || addr >= sizeof(card->registers[0]))
		return (EINVAL);
	card->registers[fn][addr] = val;
	if (fn == 0 && addr == SD_IO_CCCR_FN_ENABLE)
		card->registers[0][SD_IO_CCCR_FN_READY] = val;
	return (0);
}

static int
test_read_extended(device_t dev, uint8_t fn, uint32_t addr, uint32_t size,
    uint8_t *buf, bool increment)
{
	int error;

	for (unsigned int i = 0; i < size; i++) {
		error = test_read(dev, fn, addr + (increment ? i : 0), &buf[i]);
		if (error != 0)
			return (error);
	}
	return (0);
}

static int
test_write_extended(device_t dev, uint8_t fn, uint32_t addr, uint32_t size,
    uint8_t *buf, bool increment)
{
	int error;

	for (unsigned int i = 0; i < size; i++) {
		error = test_write(dev, fn, addr + (increment ? i : 0), buf[i]);
		if (error != 0)
			return (error);
	}
	return (0);
}

static int
test_claim_irq(device_t dev, uint8_t fn, sdio_irq_handler_t *handler, void *arg)
{
	struct test_card *card = device_get_softc(dev);
	CHECK(fn == 1 && card->irq == NULL && card->claims != 0);
	card->irq = handler;
	card->irq_arg = arg;
	return (0);
}

static int
test_release_irq(device_t dev, uint8_t fn)
{
	struct test_card *card = device_get_softc(dev);
	CHECK(fn == 1 && card->irq != NULL && card->claims != 0);
	card->irq = NULL;
	card->irq_arg = NULL;
	return (0);
}

static int
test_ivar(device_t dev __unused, device_t child __unused, int which,
    uintptr_t *value)
{
	if (which != SDIOB_IVAR_SUPPORT_MULTIBLK)
		return (ENOENT);
	*value = true;
	return (0);
}

static int
test_bus_probe(device_t dev __unused)
{
	return (BUS_PROBE_DEFAULT);
}

static int
test_bus_attach(device_t dev)
{
	struct test_card *card = device_get_softc(dev);
	device_t child;

	for (unsigned int i = 1; i < nitems(card->funcs); i++) {
		child = device_add_child(dev, NULL, DEVICE_UNIT_ANY);
		if (child == NULL)
			return (ENXIO);
		card->funcs[i] = (struct sdio_func){ .dev = child, .fn = i,
		    .class = 7, .vendor = 0xfefe, .device = 0xfdfd,
		    .max_blksize = 512, .timeout = 100 };
		device_set_ivars(child, &card->funcs[i]);
	}
	bus_attach_children(dev);
	return (0);
}

static device_method_t test_bus_methods[] = {
	DEVMETHOD(device_probe, test_bus_probe),
	DEVMETHOD(device_attach, test_bus_attach),
	DEVMETHOD(device_detach, bus_generic_detach),
	DEVMETHOD(bus_driver_added, bus_generic_driver_added),
	DEVMETHOD(bus_read_ivar, test_ivar),
	DEVMETHOD(sdio_claim_host, test_claim),
	DEVMETHOD(sdio_release_host, test_release),
	DEVMETHOD(sdio_read_direct, test_read),
	DEVMETHOD(sdio_write_direct, test_write),
	DEVMETHOD(sdio_read_extended, test_read_extended),
	DEVMETHOD(sdio_write_extended, test_write_extended),
	DEVMETHOD(sdio_claim_irq, test_claim_irq),
	DEVMETHOD(sdio_release_irq, test_release_irq),
	DEVMETHOD_END
};

/* The fixture presents an isolated SDIO card to the actual bridge. */
static driver_t test_bus_driver = {
	"sdiob", test_bus_methods, sizeof(struct test_card)
};

static const struct sdio_device_id test_ids[] = {
	{ SDIO_DEVICE(0xfefe, 0xfdfd), .driver_data = 42 },
	{ }
};

static int
test_driver_probe(struct linuxkpi_sdio_func *func, const struct sdio_device_id *id)
{
	if (id->driver_data != 42 || func->num < 1 || func->num > 2 ||
	    func->card->sdio_funcs != 2 || func->card->sdio_func[func->num - 1] != func)
		return (-EINVAL);
	functions[func->num - 1] = func;
	return (0);
}

static void
test_driver_remove(struct linuxkpi_sdio_func *func)
{
	functions[func->num - 1] = NULL;
}

static struct linuxkpi_sdio_driver test_driver = {
	.name = "lkpi_sdio_test_card", .id_table = test_ids,
	.probe = test_driver_probe, .remove = test_driver_remove,
};

static void
test_interrupt(struct linuxkpi_sdio_func *func)
{
	KASSERT(func == functions[0], ("incorrect SDIO interrupt function"));
	interrupts++;
}

static int
test_io(device_t dev)
{
	struct test_card *card = device_get_softc(dev);
	struct linuxkpi_sdio_func *f = functions[0];
	uint8_t input[4] = { 1, 2, 3, 4 }, output[4];
	int error;

	CHECK(f != NULL && functions[1] != NULL && f->card == functions[1]->card);
	CHECK(linuxkpi_sdio_enable_func(f) == 0);
	CHECK(linuxkpi_sdio_set_block_size(f, 512) == 0 && f->cur_blksize == 512);
	CHECK(linuxkpi_sdio_set_block_size(f, 513) == -EINVAL);
	linuxkpi_sdio_writel(f, 0x12345678, 8, &error);
	CHECK(error == 0 && linuxkpi_sdio_readl(f, 8, &error) == 0x12345678 && error == 0);
	CHECK(linuxkpi_sdio_memcpy_toio(functions[1], 16, input, 4) == 0);
	CHECK(linuxkpi_sdio_memcpy_fromio(functions[1], output, 16, 4) == 0);
	CHECK(memcmp(input, output, sizeof(input)) == 0);
	CHECK(linuxkpi_sdio_writesb(f, 32, input, 4) == 0);
	CHECK(linuxkpi_sdio_readsb(f, output, 32, 4) == 0 && output[0] == 4 && output[3] == 4);
	CHECK(linuxkpi_sdio_readb(f, 2048, &error) == 0xff && error == -EINVAL);
	CHECK(linuxkpi_sdio_claim_irq(f, test_interrupt) == 0 && card->irq != NULL);
	CHECK(linuxkpi_sdio_claim_irq(f, test_interrupt) == -EBUSY);
	linuxkpi_sdio_claim_host(f);
	card->irq(&card->funcs[1], card->irq_arg);
	f->card->host->ops->enable_sdio_irq(f->card->host, false);
	card->irq(&card->funcs[1], card->irq_arg);
	f->card->host->ops->enable_sdio_irq(f->card->host, true);
	linuxkpi_sdio_release_host(f);
	CHECK(interrupts == 1 && linuxkpi_sdio_release_irq(f) == 0 && card->irq == NULL);
	CHECK(linuxkpi_sdio_disable_func(f) == 0 && card->claims == 0);
	return (0);
}

static int
run_test(void)
{
	device_t dev;
	devclass_t root;
	int error;

	error = -linuxkpi_sdio_register_driver(&test_driver);
	if (error != 0)
		return (error);
	bus_topo_lock();
	root = device_get_devclass(root_bus);
	error = devclass_add_driver(root, &test_bus_driver, BUS_PASS_DEFAULT, NULL);
	if (error == 0) {
		dev = device_add_child(root_bus, "sdiob", DEVICE_UNIT_ANY);
		if (dev == NULL)
			error = ENXIO;
		else {
			error = device_probe_and_attach(dev);
			if (error == 0)
				error = test_io(dev);
			device_delete_child(root_bus, dev);
		}
		devclass_delete_driver(root, &test_bus_driver);
	}
	bus_topo_unlock();
	if (linuxkpi_sdio_unregister_driver(&test_driver) != 0 && error == 0)
		error = EBUSY;
	if (error == 0 && (functions[0] != NULL || functions[1] != NULL))
		error = EBUSY;
	if (error == 0)
		printf("LinuxKPI SDIO multifunction attachment, transfers, IRQ and detach passed\n");
	return (error);
}

static int
sdio_test_event(module_t mod __unused, int event, void *arg __unused)
{
	switch (event) {
	case MOD_LOAD:
		return (run_test());
	case MOD_UNLOAD:
		return (0);
	default:
		return (EOPNOTSUPP);
	}
}

static moduledata_t sdio_test_module = { "sdio_test", sdio_test_event, NULL };
DECLARE_MODULE(sdio_test, sdio_test_module, SI_SUB_DRIVERS, SI_ORDER_ANY);
MODULE_DEPEND(sdio_test, linuxkpi_sdio, 1, 1, 1);
MODULE_DEPEND(sdio_test, sdiob, 1, 1, 1);
