/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Record and release a single physical USB device across a managed VM
 * session. The original USB plug generation is checked in the same open
 * handle used for driver detach/attach, including crash recovery.
 */
#include <sys/param.h>
#include <sys/ioctl.h>

#include <dev/usb/usb.h>
#include <dev/usb/usb_ioctl.h>

#include <err.h>
#include <errno.h>
#include <inttypes.h>
#include <libusb.h>
#include <libusb20.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sysexits.h>
#include <unistd.h>

static unsigned long
number(const char *str, unsigned long max)
{
	char *end;
	unsigned long value;

	errno = 0;
	value = strtoul(str, &end, 0);
	if (errno != 0 || *str == '\0' || *str == '-' || *end != '\0' ||
	    value > max)
		errx(EX_USAGE, "invalid value %s", str);
	return (value);
}

int
main(int argc, char **argv)
{
	libusb_context *ctx;
	libusb_device **devices, *physical = NULL;
	libusb_device_handle *handle;
	struct libusb_device_descriptor desc;
	struct libusb_config_descriptor *config;
	uint32_t plugtime, expected_plugtime = 0, drivers = 0, expected_drivers = 0;
	unsigned bus, addr, vendor, product, expected_config = 0;
	unsigned char serial[256];
	bool plan, detach;
	ssize_t n, i;
	int j, active, length, error, status = 0;

	if (argc < 6)
		goto usage;
	plan = strcmp(argv[1], "plan") == 0;
	detach = strcmp(argv[1], "detach") == 0;
	if ((plan && (argc < 6 || argc > 7)) ||
	    (!plan && argc != 9) ||
	    (!plan && !detach && strcmp(argv[1], "restore") != 0))
		goto usage;
	if (geteuid() != 0)
		errx(EX_NOPERM, "run as root");
	bus = number(argv[2], UINT8_MAX);
	addr = number(argv[3], 127);
	vendor = number(argv[4], UINT16_MAX);
	product = number(argv[5], UINT16_MAX);
	if (addr == 0)
		goto usage;
	if (!plan) {
		expected_plugtime = number(argv[6], UINT32_MAX);
		expected_config = number(argv[7], UINT8_MAX);
		expected_drivers = number(argv[8], UINT32_MAX);
	}
	if (libusb_init(&ctx) != 0)
		errx(EX_IOERR, "cannot initialize libusb");
	n = libusb_get_device_list(ctx, &devices);
	if (n < 0)
		errx(EX_IOERR, "cannot enumerate USB devices");
	for (i = 0; i < n; i++)
		if (libusb_get_bus_number(devices[i]) == bus &&
		    libusb_get_device_address(devices[i]) == addr) {
			physical = devices[i];
			break;
		}
	if (physical != NULL && libusb_get_device_descriptor(physical, &desc) != 0)
		errx(EX_IOERR, "cannot inspect USB device descriptor");
	if (physical == NULL || desc.idVendor != vendor || desc.idProduct != product) {
		if (!plan && !detach)
			return (EX_UNAVAILABLE);
		errx(EX_UNAVAILABLE, "USB device identity changed");
	}
	if (desc.bDeviceClass == LIBUSB_CLASS_HUB)
		errx(EX_USAGE, "a USB hub requires controller passthrough");
	if (libusb_open(physical, &handle) != 0)
		errx(EX_IOERR, "cannot exclusively open ugen%u.%u", bus, addr);
	/* FreeBSD's libusb handle is the native libusb20 device object. */
	if (ioctl(libusb20_dev_get_fd((struct libusb20_device *)(void *)handle),
	    USB_GET_PLUGTIME, &plugtime) != 0)
		err(EX_IOERR, "USB_GET_PLUGTIME");
	if (!plan && plugtime != expected_plugtime) {
		if (!detach)
			return (EX_UNAVAILABLE);
		errx(EX_UNAVAILABLE, "USB device was unplugged or replaced");
	}
	if (plan && argc == 7 && *argv[6] != '\0') {
		length = libusb_get_string_descriptor_ascii(handle,
		    desc.iSerialNumber, serial, sizeof(serial));
		if (length < 0 || (size_t)length != strlen(argv[6]) ||
		    memcmp(serial, argv[6], length) != 0)
			errx(EX_UNAVAILABLE, "USB serial does not match");
	}
	if (libusb_get_active_config_descriptor(physical, &config) != 0 ||
	    config->bConfigurationValue == 0 || config->bNumInterfaces > 32)
		errx(EX_IOERR, "cannot inspect the active USB configuration");
	if (!plan && config->bConfigurationValue != expected_config)
		errx(EX_IOERR, "USB configuration changed");
	for (j = 0; j < config->bNumInterfaces; j++) {
		if (config->interface[j].num_altsetting < 1 ||
		    config->interface[j].altsetting[0].bInterfaceNumber != j ||
		    config->interface[j].altsetting[0].bInterfaceClass == LIBUSB_CLASS_HUB)
			errx(EX_USAGE, "unsupported USB interface layout");
		active = libusb_kernel_driver_active(handle, j);
		if (active < 0)
			errx(EX_IOERR, "cannot inspect USB interface %d", j);
		if (active)
			drivers |= UINT32_C(1) << j;
	}
	if (plan) {
		printf("%u %u %u %u %" PRIu32 " %u %" PRIu32 "\n",
		    bus, addr, vendor, product, plugtime,
		    config->bConfigurationValue, drivers);
		goto done;
	}
	if (detach && (drivers & ~expected_drivers) != 0)
		errx(EX_IOERR, "USB interface ownership changed");
	for (j = 0; j < config->bNumInterfaces; j++) {
		if ((expected_drivers & (UINT32_C(1) << j)) == 0)
			continue;
		/* A composite driver can detach or attach several interfaces. */
		active = libusb_kernel_driver_active(handle, j);
		if (active < 0) {
			status = EX_IOERR;
			continue;
		}
		if (detach && active)
			error = libusb_detach_kernel_driver(handle, j);
		else if (!detach && !active)
			error = libusb_attach_kernel_driver(handle, j);
		else
			error = 0;
		if (error != 0) {
			warnx("USB interface %d: %s", j, libusb_strerror(error));
			status = EX_IOERR;
		}
	}
	for (j = 0; j < config->bNumInterfaces; j++) {
		active = libusb_kernel_driver_active(handle, j);
		if (active < 0 ||
		    (detach ? active != 0 :
		    ((expected_drivers & (UINT32_C(1) << j)) != 0 && active == 0)))
			status = EX_IOERR;
	}
done:
	libusb_free_config_descriptor(config);
	libusb_close(handle);
	libusb_free_device_list(devices, 1);
	libusb_exit(ctx);
	return (status);
usage:
	fprintf(stderr, "usage: vmusb plan bus address vendor product [serial]\n"
	    "       vmusb detach|restore bus address vendor product plugtime config drivers\n");
	return (EX_USAGE);
}
