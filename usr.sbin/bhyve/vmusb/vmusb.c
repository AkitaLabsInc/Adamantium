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

/*
 * Resolve a cold-start selector on one bus. Never claim or detach here.
 * A subsequent plan rechecks the serial and records the plug generation.
 */
static unsigned
resolve(libusb_device **devices, ssize_t count, unsigned bus, unsigned vendor,
    unsigned product, const char *serial)
{
	struct libusb_device_descriptor desc;
	libusb_device_handle *handle;
	unsigned char value[256];
	ssize_t i;
	unsigned address;
	int length;

	if (*serial == '\0' || strlen(serial) >= sizeof(value))
		errx(EX_USAGE, "a unique USB serial is required");
	address = 0;
	for (i = 0; i < count; i++) {
		if (libusb_get_bus_number(devices[i]) != bus)
			continue;
		if (libusb_get_device_descriptor(devices[i], &desc) != 0)
			errx(EX_IOERR, "cannot inspect USB device descriptor");
		if (desc.bDeviceClass == LIBUSB_CLASS_HUB ||
		    desc.idVendor != vendor || desc.idProduct != product ||
		    desc.iSerialNumber == 0)
			continue;
		if (libusb_open(devices[i], &handle) != 0)
			errx(EX_IOERR, "cannot check all matching USB devices");
		length = libusb_get_string_descriptor_ascii(handle,
		    desc.iSerialNumber, value, sizeof(value));
		libusb_close(handle);
		if (length < 0)
			errx(EX_IOERR, "cannot read USB serial");
		if ((size_t)length != strlen(serial) ||
		    memcmp(value, serial, length) != 0)
			continue;
		if (address != 0)
			errx(EX_UNAVAILABLE, "ambiguous USB serial on bus %u", bus);
		address = libusb_get_device_address(devices[i]);
		if (address == 0 || address > 127)
			errx(EX_UNAVAILABLE, "invalid USB device address");
	}
	if (address == 0)
		errx(EX_UNAVAILABLE, "USB serial not found on bus %u", bus);
	return (address);
}

int
main(int argc, char **argv)
{
	libusb_context *ctx;
	libusb_device **devices, *physical = NULL;
	libusb_device_handle *handle;
	struct libusb_device_descriptor desc;
	struct libusb_config_descriptor *config;
	struct usb_alt_interface alt;
	uint32_t plugtime, expected_plugtime = 0, drivers = 0, expected_drivers = 0;
	unsigned bus, addr, vendor, product, expected_config = 0;
	unsigned char serial[256];
	uint8_t alt_indices[32], expected_alt[32];
	char hex[3];
	const char *expected_serial;
	bool plan, detach, verify, lookup;
	bool supports_claim;
	ssize_t n, i;
	int j, active, length, error, status = 0, fd, claimed = 0, current_config;

	if (argc < 6)
		goto usage;
	plan = strcmp(argv[1], "plan") == 0;
	detach = strcmp(argv[1], "detach") == 0;
	verify = strcmp(argv[1], "verify") == 0;
	lookup = strcmp(argv[1], "resolve") == 0;
	if (lookup && argc != 6)
		goto usage;
	if (!lookup && ((plan && (argc < 6 || argc > 7)) ||
	    (verify && (argc < 7 || argc > 8)) ||
	    (!plan && !verify && argc != 9 && argc != 10) ||
	    (!plan && !verify && !detach && strcmp(argv[1], "restore") != 0)))
		goto usage;
	if (geteuid() != 0)
		errx(EX_NOPERM, "run as root");
	bus = number(argv[2], UINT8_MAX);
	addr = lookup ? 0 : number(argv[3], 127);
	vendor = number(argv[lookup ? 3 : 4], UINT16_MAX);
	product = number(argv[lookup ? 4 : 5], UINT16_MAX);
	if (!lookup && addr == 0)
		goto usage;
	if (!plan && !lookup) {
		expected_plugtime = number(argv[6], UINT32_MAX);
		if (!verify) {
			expected_config = number(argv[7], UINT8_MAX);
			expected_drivers = number(argv[8], UINT32_MAX);
		}
	}
	if (libusb_init(&ctx) != 0)
		errx(EX_IOERR, "cannot initialize libusb");
	n = libusb_get_device_list(ctx, &devices);
	if (n < 0)
		errx(EX_IOERR, "cannot enumerate USB devices");
	if (lookup) {
		printf("%u\n", resolve(devices, n, bus, vendor, product, argv[5]));
		goto cleanup;
	}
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
	fd = libusb20_dev_get_fd((struct libusb20_device *)(void *)handle);
	if (ioctl(fd, USB_GET_PLUGTIME, &plugtime) != 0)
		err(EX_IOERR, "USB_GET_PLUGTIME");
	if (!plan && plugtime != expected_plugtime) {
		if (!detach)
			return (EX_UNAVAILABLE);
		errx(EX_UNAVAILABLE, "USB device was unplugged or replaced");
	}
	expected_serial = plan && argc == 7 ? argv[6] :
	    verify && argc == 8 ? argv[7] : NULL;
	if (expected_serial != NULL && *expected_serial != '\0') {
		length = libusb_get_string_descriptor_ascii(handle,
		    desc.iSerialNumber, serial, sizeof(serial));
		if (length < 0 || (size_t)length != strlen(expected_serial) ||
		    memcmp(serial, expected_serial, length) != 0)
			errx(EX_UNAVAILABLE, "USB serial does not match");
	}
	supports_claim = ioctl(fd, USB_GET_PASSTHROUGH, &claimed) == 0;
	if (!supports_claim && errno != ENOTTY)
		err(EX_IOERR, "USB_GET_PASSTHROUGH");
	if (plan && claimed)
		errx(EX_UNAVAILABLE, "USB device already has a passthrough owner");
	if (verify) {
		if (!supports_claim || !claimed)
			errx(EX_UNAVAILABLE, "USB device has lost its passthrough claim");
		goto close_handle;
	}
	/* Only the journalled claim permits a different physical configuration. */
	if (!plan && !detach && claimed) {
		if (libusb_get_configuration(handle, &current_config) != 0)
			errx(EX_IOERR, "cannot read USB configuration");
		if (current_config != (int)expected_config &&
		    (libusb_set_configuration(handle, expected_config) != 0 ||
		    libusb_get_configuration(handle, &current_config) != 0 ||
		    current_config != (int)expected_config))
			errx(EX_IOERR, "cannot restore original USB configuration");
	}
	if (libusb_get_active_config_descriptor(physical, &config) != 0 ||
	    config->bConfigurationValue == 0 || config->bNumInterfaces > 32)
		errx(EX_IOERR, "cannot inspect the active USB configuration");
	if (!plan && config->bConfigurationValue != expected_config)
		errx(EX_IOERR, "USB configuration changed");
	if (!plan && argc == 10) {
		if (strlen(argv[9]) != 2UL * config->bNumInterfaces ||
		    strspn(argv[9], "0123456789abcdefABCDEF") != strlen(argv[9]))
			errx(EX_USAGE, "invalid recorded USB alternate settings");
		for (j = 0; j < config->bNumInterfaces; j++) {
			memcpy(hex, argv[9] + j * 2, 2);
			hex[2] = '\0';
			expected_alt[j] = strtoul(hex, NULL, 16);
			if (expected_alt[j] >= config->interface[j].num_altsetting)
				errx(EX_IOERR, "USB alternate setting no longer exists");
		}
	} else
		memset(expected_alt, 0, sizeof(expected_alt));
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
		alt.uai_interface_index = j;
		if (ioctl(fd, USB_GET_ALTINTERFACE, &alt) != 0 ||
		    alt.uai_alt_index >= config->interface[j].num_altsetting)
			errx(EX_IOERR, "cannot inspect alternate setting for interface %d", j);
		alt_indices[j] = alt.uai_alt_index;
	}
	if (plan) {
		printf("%u %u %u %u %" PRIu32 " %u %" PRIu32 " ",
		    bus, addr, vendor, product, plugtime,
		    config->bConfigurationValue, drivers);
		for (j = 0; j < config->bNumInterfaces; j++)
			printf("%02x", alt_indices[j]);
		putchar('\n');
		goto done;
	}
	if (detach && (drivers & ~expected_drivers) != 0)
		errx(EX_IOERR, "USB interface ownership changed");
	if (!detach && claimed) {
		for (j = 0; j < config->bNumInterfaces; j++) {
			/* Kernel drivers select their own operational alternate mode. */
			active = (expected_drivers & (UINT32_C(1) << j)) != 0 ? 0 : expected_alt[j];
			if (alt_indices[j] == active)
				continue;
			if (libusb_claim_interface(handle, j) != 0 ||
			    libusb_set_interface_alt_setting(handle, j,
			    config->interface[j].altsetting[active].bAlternateSetting) != 0 ||
			    libusb_release_interface(handle, j) != 0)
				errx(EX_IOERR, "cannot restore alternate setting for interface %d", j);
		}
		claimed = 0;
		if (ioctl(fd, USB_SET_PASSTHROUGH, &claimed) != 0)
			err(EX_IOERR, "cannot release USB passthrough ownership");
	}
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
	if (detach && status == 0 && supports_claim) {
		claimed = 1;
		if (ioctl(fd, USB_SET_PASSTHROUGH, &claimed) != 0)
			err(EX_IOERR, "cannot reserve USB device for passthrough");
	}
done:
	libusb_free_config_descriptor(config);
close_handle:
	libusb_close(handle);
cleanup:
	libusb_free_device_list(devices, 1);
	libusb_exit(ctx);
	return (status);
usage:
	fprintf(stderr, "usage: vmusb resolve bus vendor product serial\n"
	    "       vmusb plan bus address vendor product [serial]\n"
	    "       vmusb verify bus address vendor product plugtime [serial]\n"
	    "       vmusb detach|restore bus address vendor product plugtime config drivers [alternate-settings]\n");
	return (EX_USAGE);
}
