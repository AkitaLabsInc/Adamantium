/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Exclusive raw USB device access for the virtual xHCI controller.
 * The libusb event thread owns submitted transfers. Only the controller
 * thread touches guest memory, even during cancellation and device removal.
 */

#include <sys/param.h>
#include <sys/endian.h>
#include <sys/ioctl.h>
#include <sys/time.h>

#include <dev/usb/usb.h>
#include <dev/usb/usbdi.h>
#include <dev/usb/usb_ioctl.h>
#include <dev/usb/controller/xhcireg.h>

#include <errno.h>
#include <libusb.h>
#include <libusb20.h>
#include <pthread.h>
#include <pthread_np.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "config.h"
#include "usb_emul.h"

#define HOSTUSB_ENDPOINTS	32
#define HOSTUSB_MAX_TRANSFER	(USB_MAX_XFER_BLOCKS * 0x1ffff)
#define HOSTUSB_CONTROL_TIMEOUT	5000

enum hostusb_state {
	HOSTUSB_IDLE,
	HOSTUSB_QUEUED,
	HOSTUSB_ACTIVE,
	HOSTUSB_CANCELLING,
	HOSTUSB_DONE,
};

struct hostusb;

struct hostusb_ep {
	struct hostusb *dev;
	struct libusb_transfer *transfer;
	uint8_t *buffer;
	size_t capacity;
	unsigned length;
	unsigned actual;
	uint8_t address;
	uint8_t type;
	enum hostusb_state state;
	int result;
	bool cancelled;
	bool retry;
};

struct hostusb {
	struct usb_hci *hci;
	libusb_context *context;
	libusb_device_handle *handle;
	pthread_mutex_t mtx;
	pthread_t worker;
	struct hostusb_ep eps[HOSTUSB_ENDPOINTS];
	uint32_t interfaces;
	uint8_t config;
	bool configured;
	bool started;
	bool stopping;
	bool disconnected;
};

static void hostusb_cancel_locked(struct hostusb_ep *ep);

static unsigned
ep_index(uint8_t endpoint)
{
	return ((endpoint & 0xf) == 0 ? 1 :
	    (endpoint & 0xf) * 2 + ((endpoint & 0x80) != 0));
}

static int
transfer_error(enum libusb_transfer_status status)
{
	switch (status) {
	case LIBUSB_TRANSFER_COMPLETED:
		return (USB_ERR_NORMAL_COMPLETION);
	case LIBUSB_TRANSFER_STALL:
		return (USB_ERR_STALLED);
	case LIBUSB_TRANSFER_TIMED_OUT:
		return (USB_ERR_TIMEOUT);
	case LIBUSB_TRANSFER_CANCELLED:
		return (USB_ERR_CANCELLED);
	case LIBUSB_TRANSFER_NO_DEVICE:
		return (USB_ERR_NOT_CONFIGURED);
	default:
		return (USB_ERR_IOERROR);
	}
}

static void
hostusb_complete(struct hostusb_ep *ep, int result, unsigned actual)
{
	struct hostusb *dev = ep->dev;
	bool notify;

	pthread_mutex_lock(&dev->mtx);
	if (ep->cancelled || dev->stopping) {
		notify = ep->retry && !dev->stopping;
		ep->state = HOSTUSB_IDLE;
		ep->cancelled = ep->retry = false;
	} else {
		ep->actual = MIN(actual, ep->length);
		ep->result = result;
		ep->state = HOSTUSB_DONE;
		notify = true;
	}
	pthread_mutex_unlock(&dev->mtx);
	/* The controller lock is always acquired after releasing the backend. */
	if (notify)
		dev->hci->hci_intr(dev->hci, ep->address);
}

static void
hostusb_disconnected(struct hostusb *dev)
{
	bool notify;

	pthread_mutex_lock(&dev->mtx);
	notify = !dev->disconnected && !dev->stopping;
	dev->disconnected = true;
	pthread_mutex_unlock(&dev->mtx);
	if (notify)
		dev->hci->hci_event(dev->hci, USBDEV_REMOVE, NULL);
}

static void
hostusb_callback(struct libusb_transfer *transfer)
{
	struct hostusb_ep *ep = transfer->user_data;

	if (transfer->status == LIBUSB_TRANSFER_NO_DEVICE)
		hostusb_disconnected(ep->dev);
	hostusb_complete(ep, transfer_error(transfer->status),
	    MAX(transfer->actual_length, 0));
}

/*
 * Standard configuration/address management stays virtual. The selected
 * physical configuration is already active and its interfaces exclusively
 * available through ugen. Changing it would re-probe host kernel drivers.
 */
static bool
hostusb_control(struct hostusb_ep *ep)
{
	struct hostusb *dev = ep->dev;
	struct libusb_control_setup *setup = (void *)ep->buffer;
	uint16_t value = le16toh(setup->wValue);
	uint16_t index = le16toh(setup->wIndex);
	uint16_t length = le16toh(setup->wLength);
	unsigned actual = 0;
	int result = USB_ERR_NORMAL_COMPLETION;
	bool handled = true;
	bool clear_halt = false;

	pthread_mutex_lock(&dev->mtx);
	switch ((setup->bmRequestType << 8) | setup->bRequest) {
	case (UT_WRITE_DEVICE << 8) | UR_SET_ADDRESS:
		if (length != 0 || index != 0 || value > 127)
			result = USB_ERR_STALLED;
		break;
	case (UT_WRITE_DEVICE << 8) | UR_SET_CONFIG:
		if (length != 0 || index != 0 ||
		    (value != 0 && value != dev->config))
			result = USB_ERR_STALLED;
		else if (!ep->cancelled) {
			int i;

			dev->configured = value != 0;
			for (i = 2; i < HOSTUSB_ENDPOINTS; i++)
				hostusb_cancel_locked(&dev->eps[i]);
		}
		break;
	case (UT_READ_DEVICE << 8) | UR_GET_CONFIG:
		if (length != 1 || index != 0 || value != 0)
			result = USB_ERR_STALLED;
		else {
			ep->buffer[LIBUSB_CONTROL_SETUP_SIZE] =
			    dev->configured ? dev->config : 0;
			actual = 1;
		}
		break;
	case (UT_WRITE_INTERFACE << 8) | UR_SET_INTERFACE:
	case (UT_READ_INTERFACE << 8) | UR_GET_INTERFACE:
		if (!dev->configured || index >= 32 ||
		    !(dev->interfaces & (UINT32_C(1) << index)) || value != 0 ||
		    length != ((setup->bmRequestType & UT_READ) != 0 ? 1 : 0))
			result = USB_ERR_STALLED;
		else if (length == 1) {
			ep->buffer[LIBUSB_CONTROL_SETUP_SIZE] = 0;
			actual = 1;
		}
		break;
	case (UT_WRITE_ENDPOINT << 8) | UR_CLEAR_FEATURE:
		clear_halt = value == UF_ENDPOINT_HALT && length == 0 &&
		    index <= 0xff && (index & 0x70) == 0 &&
		    dev->eps[ep_index(index)].type != 0;
		if (!clear_halt)
			result = USB_ERR_STALLED;
		break;
	default:
		handled = false;
		break;
	}
	pthread_mutex_unlock(&dev->mtx);
	if (clear_halt && libusb_clear_halt(dev->handle, index) != 0)
		result = USB_ERR_STALLED;
	if (handled)
		hostusb_complete(ep, result, actual);
	return (handled);
}

static void
hostusb_submit(struct hostusb_ep *ep)
{
	struct hostusb *dev = ep->dev;
	int error;

	if (ep->address == 0x80) {
		if (hostusb_control(ep))
			return;
		libusb_fill_control_transfer(ep->transfer, dev->handle, ep->buffer,
		    hostusb_callback, ep, HOSTUSB_CONTROL_TIMEOUT);
	} else if (ep->type == LIBUSB_TRANSFER_TYPE_INTERRUPT) {
		libusb_fill_interrupt_transfer(ep->transfer, dev->handle,
		    ep->address, ep->buffer, ep->length, hostusb_callback, ep, 0);
	} else {
		libusb_fill_bulk_transfer(ep->transfer, dev->handle,
		    ep->address, ep->buffer, ep->length, hostusb_callback, ep, 0);
	}
	error = libusb_submit_transfer(ep->transfer);
	if (error != 0) {
		if (error == LIBUSB_ERROR_NO_DEVICE)
			hostusb_disconnected(dev);
		hostusb_complete(ep, error == LIBUSB_ERROR_PIPE ?
		    USB_ERR_STALLED : USB_ERR_IOERROR, 0);
	}
}

static void *
hostusb_worker(void *arg)
{
	struct hostusb *dev = arg;
	struct hostusb_ep *ep;
	struct timeval timeout;
	enum hostusb_state state;
	bool stopping, busy, disconnected;
	struct timespec now;
	time_t check_at = 0;
	int i, error;

	for (;;) {
		busy = false;
		for (i = 1; i < HOSTUSB_ENDPOINTS; i++) {
			ep = &dev->eps[i];
			pthread_mutex_lock(&dev->mtx);
			state = ep->state;
			if (state == HOSTUSB_QUEUED) {
				ep->state = HOSTUSB_ACTIVE;
				pthread_mutex_unlock(&dev->mtx);
				hostusb_submit(ep);
				busy = true;
			} else if (state == HOSTUSB_ACTIVE && ep->cancelled) {
				ep->state = HOSTUSB_CANCELLING;
				pthread_mutex_unlock(&dev->mtx);
				/* libusb owns the transfer until its done callback. */
				(void)libusb_cancel_transfer(ep->transfer);
				busy = true;
			} else {
				busy |= state == HOSTUSB_ACTIVE ||
				    state == HOSTUSB_CANCELLING;
				pthread_mutex_unlock(&dev->mtx);
			}
		}
		pthread_mutex_lock(&dev->mtx);
		stopping = dev->stopping;
		disconnected = dev->disconnected;
		pthread_mutex_unlock(&dev->mtx);
		if ((stopping || disconnected) && !busy)
			break;
		timeout = (struct timeval){ .tv_usec = 250000 };
		error = libusb_handle_events_timeout(dev->context, &timeout);
		if (error != 0 && error != LIBUSB_ERROR_INTERRUPTED)
			hostusb_disconnected(dev);
		if (!stopping && !disconnected &&
		    clock_gettime(CLOCK_MONOTONIC, &now) == 0 &&
		    now.tv_sec >= check_at) {
			check_at = now.tv_sec + 1;
			if (libusb_check_connected(dev->handle) != 0)
				hostusb_disconnected(dev);
		}
	}
	return (NULL);
}

static void
hostusb_cancel_locked(struct hostusb_ep *ep)
{
	if (ep->state == HOSTUSB_ACTIVE || ep->state == HOSTUSB_CANCELLING) {
		ep->cancelled = true;
		ep->retry = false;
	} else {
		ep->state = HOSTUSB_IDLE;
		ep->cancelled = ep->retry = false;
	}
}

static void
hostusb_cancel(void *arg, int endpoint)
{
	struct hostusb *dev = arg;

	pthread_mutex_lock(&dev->mtx);
	hostusb_cancel_locked(&dev->eps[ep_index(endpoint)]);
	pthread_mutex_unlock(&dev->mtx);
	libusb_interrupt_event_handler(dev->context);
}

static int
hostusb_reset(void *arg)
{
	struct hostusb *dev = arg;
	int i;

	pthread_mutex_lock(&dev->mtx);
	dev->configured = false;
	for (i = 1; i < HOSTUSB_ENDPOINTS; i++)
		hostusb_cancel_locked(&dev->eps[i]);
	pthread_mutex_unlock(&dev->mtx);
	libusb_interrupt_event_handler(dev->context);
	return (0);
}

static int
hostusb_remove(void *arg)
{
	struct hostusb *dev = arg;
	int i;

	if (dev->started) {
		pthread_mutex_lock(&dev->mtx);
		dev->stopping = true;
		for (i = 1; i < HOSTUSB_ENDPOINTS; i++)
			hostusb_cancel_locked(&dev->eps[i]);
		pthread_mutex_unlock(&dev->mtx);
		libusb_interrupt_event_handler(dev->context);
		pthread_join(dev->worker, NULL);
	}
	for (i = 1; i < HOSTUSB_ENDPOINTS; i++) {
		if (dev->eps[i].transfer != NULL)
			libusb_free_transfer(dev->eps[i].transfer);
		free(dev->eps[i].buffer);
	}
	if (dev->handle != NULL) {
		for (i = 0; i < 32; i++)
			if (dev->interfaces & (UINT32_C(1) << i))
				libusb_release_interface(dev->handle, i);
		libusb_close(dev->handle);
	}
	if (dev->context != NULL)
		libusb_exit(dev->context);
	pthread_mutex_destroy(&dev->mtx);
	return (0);
}

static int
hostusb_xfer(struct hostusb *dev, struct usb_data_xfer *xfer,
    unsigned endpoint, bool inbound)
{
	struct hostusb_ep *ep = &dev->eps[ep_index(endpoint)];
	struct usb_data_xfer_block *block;
	size_t length = 0, offset, count, available, header;
	uint8_t *buf;
	int i, index, result;

	header = endpoint == 0x80 ? LIBUSB_CONTROL_SETUP_SIZE : 0;
	pthread_mutex_lock(&dev->mtx);
	if (dev->disconnected || (header == 0 && !dev->configured)) {
		result = USB_ERR_NOT_CONFIGURED;
		goto out;
	}
	if (header == 0 && ep->type != LIBUSB_TRANSFER_TYPE_BULK &&
	    ep->type != LIBUSB_TRANSFER_TYPE_INTERRUPT) {
		result = USB_ERR_STALLED;
		goto out;
	}
	if (ep->state == HOSTUSB_DONE) {
		available = ep->actual;
		offset = header;
		for (i = 0, index = xfer->head; i < xfer->ndata; i++) {
			block = &xfer->data[index];
			count = MIN((size_t)block->blen, available);
			if (inbound && count != 0)
				memcpy(block->buf, ep->buffer + offset, count);
			block->blen -= count;
			block->bdone = count;
			block->processed = 1;
			offset += count;
			available -= count;
			index = (index + 1) % USB_MAX_XFER_BLOCKS;
		}
		result = ep->result;
		if (result == USB_ERR_NORMAL_COMPLETION && ep->actual < ep->length)
			result = USB_ERR_SHORT_XFER;
		ep->state = HOSTUSB_IDLE;
		goto out;
	}
	if (ep->state != HOSTUSB_IDLE) {
		if (ep->cancelled)
			ep->retry = true;
		result = USB_ERR_PENDING_REQUESTS;
		goto out;
	}
	for (i = 0, index = xfer->head; i < xfer->ndata; i++) {
		block = &xfer->data[index];
		if (block->blen < 0 || (block->blen != 0 && block->buf == NULL) ||
		    (size_t)block->blen > (size_t)HOSTUSB_MAX_TRANSFER - length) {
			result = USB_ERR_BAD_BUFSIZE;
			goto out;
		}
		length += block->blen;
		index = (index + 1) % USB_MAX_XFER_BLOCKS;
	}
	if (header != 0 && (xfer->ureq == NULL ||
	    length != (size_t)UGETW(xfer->ureq->wLength))) {
		result = USB_ERR_INVAL;
		goto out;
	}
	if (ep->capacity < MAX(length + header, 1)) {
		buf = realloc(ep->buffer, MAX(length + header, 1));
		if (buf == NULL) {
			result = USB_ERR_NOMEM;
			goto out;
		}
		ep->buffer = buf;
		ep->capacity = MAX(length + header, 1);
	}
	if (header != 0)
		memcpy(ep->buffer, xfer->ureq, header);
	if (!inbound) {
		offset = header;
		for (i = 0, index = xfer->head; i < xfer->ndata; i++) {
			block = &xfer->data[index];
			if (block->blen != 0)
				memcpy(ep->buffer + offset, block->buf, block->blen);
			offset += block->blen;
			index = (index + 1) % USB_MAX_XFER_BLOCKS;
		}
	}
	ep->length = length;
	ep->state = HOSTUSB_QUEUED;
	result = USB_ERR_PENDING_REQUESTS;
	libusb_interrupt_event_handler(dev->context);
out:
	pthread_mutex_unlock(&dev->mtx);
	return (result);
}

static int
hostusb_request(void *arg, struct usb_data_xfer *xfer)
{
	if (xfer->ureq == NULL)
		return (USB_ERR_INVAL);
	return (hostusb_xfer(arg, xfer, 0x80,
	    (xfer->ureq->bmRequestType & UT_READ) != 0));
}

static int
hostusb_data(void *arg, struct usb_data_xfer *xfer, int dir, int epctx)
{
	return (hostusb_xfer(arg, xfer, epctx | (dir ? 0x80 : 0), dir != 0));
}

static bool
parse_id(const nvlist_t *nvl, const char *key, unsigned max, unsigned *result)
{
	const char *str = get_config_value_node(nvl, key);
	char *end;
	unsigned long value;

	if (str == NULL || *str == '\0' || *str == '-')
		return (false);
	errno = 0;
	value = strtoul(str, &end, 0);
	if (errno != 0 || *end != '\0' || value > max)
		return (false);
	*result = value;
	return (true);
}

static int
hostusb_init(void *arg)
{
	struct hostusb *dev = arg;

	if (pthread_create(&dev->worker, NULL, hostusb_worker, dev) != 0)
		return (-1);
	pthread_set_name_np(dev->worker, "bhyve-usb-host");
	dev->started = true;
	return (0);
}

static void *
hostusb_probe(struct usb_hci *hci, const nvlist_t *nvl)
{
	struct hostusb *dev;
	libusb_device **devices = NULL, *physical = NULL;
	struct libusb_device_descriptor desc;
	struct libusb_config_descriptor *config = NULL;
	const struct libusb_interface_descriptor *iface;
	const struct libusb_endpoint_descriptor *endpoint;
	const char *serial;
	unsigned char string[256];
	unsigned bus, address, vendor, product, ep, expected_plugtime;
	uint32_t plugtime;
	ssize_t n, i;
	int j, k, speed, length;

	if (!parse_id(nvl, "bus", 255, &bus) ||
	    !parse_id(nvl, "address", 127, &address) || address == 0 ||
	    !parse_id(nvl, "vendor", UINT16_MAX, &vendor) ||
	    !parse_id(nvl, "product", UINT16_MAX, &product)) {
		fprintf(stderr, "hostusb: bus, address, vendor and product are required\n");
		return (NULL);
	}
	dev = calloc(1, sizeof(*dev));
	if (dev == NULL)
		return (NULL);
	dev->hci = hci;
	pthread_mutex_init(&dev->mtx, NULL);
	if (libusb_init(&dev->context) != 0)
		goto fail;
	n = libusb_get_device_list(dev->context, &devices);
	for (i = 0; i < n; i++)
		if (libusb_get_bus_number(devices[i]) == bus &&
		    libusb_get_device_address(devices[i]) == address) {
			physical = devices[i];
			break;
		}
	if (physical == NULL || libusb_get_device_descriptor(physical, &desc) != 0 ||
	    desc.idVendor != vendor || desc.idProduct != product ||
	    desc.bDeviceClass == LIBUSB_CLASS_HUB ||
	    libusb_open(physical, &dev->handle) != 0)
		goto fail;
	/* FreeBSD's libusb handle is the native libusb20 device object. */
	if (get_config_value_node(nvl, "plugtime") != NULL &&
	    (!parse_id(nvl, "plugtime", UINT32_MAX, &expected_plugtime) ||
	    ioctl(libusb20_dev_get_fd((struct libusb20_device *)(void *)dev->handle),
	    USB_GET_PLUGTIME, &plugtime) != 0 ||
	    plugtime != expected_plugtime))
		goto fail;
	serial = get_config_value_node(nvl, "serial");
	if (serial != NULL) {
		length = libusb_get_string_descriptor_ascii(dev->handle,
		    desc.iSerialNumber, string, sizeof(string));
		if (length < 0 || (size_t)length != strlen(serial) ||
		    memcmp(string, serial, length) != 0)
			goto fail;
	}
	speed = libusb_get_device_speed(physical);
	switch (speed) {
	case LIBUSB_SPEED_LOW:
		hci->hci_speed = XHCI_PS_SPEED_LOW;
		break;
	case LIBUSB_SPEED_FULL:
		hci->hci_speed = XHCI_PS_SPEED_FULL;
		break;
	case LIBUSB_SPEED_HIGH:
		hci->hci_speed = XHCI_PS_SPEED_HIGH;
		break;
	case LIBUSB_SPEED_SUPER:
		hci->hci_speed = XHCI_PS_SPEED_SS;
		break;
	default:
		goto fail;
	}
	hci->hci_usbver = speed == LIBUSB_SPEED_SUPER ? 3 : 2;
	if (libusb_get_active_config_descriptor(physical, &config) != 0 ||
	    config->bConfigurationValue == 0 || config->bNumInterfaces > 32)
		goto fail;
	dev->config = config->bConfigurationValue;
	for (j = 0; j < config->bNumInterfaces; j++) {
		iface = config->interface[j].altsetting;
		if (config->interface[j].num_altsetting < 1 ||
		    iface->bInterfaceNumber != j || iface->bAlternateSetting != 0 ||
		    iface->bInterfaceClass == LIBUSB_CLASS_HUB ||
		    libusb_kernel_driver_active(dev->handle, j) != 0 ||
		    libusb_claim_interface(dev->handle, j) != 0)
			goto fail;
		dev->interfaces |= UINT32_C(1) << j;
		if (config->interface[j].num_altsetting > 1 &&
		    (libusb_control_transfer(dev->handle, UT_READ_INTERFACE,
		    UR_GET_INTERFACE, 0, j, string, 1, HOSTUSB_CONTROL_TIMEOUT) != 1 ||
		    string[0] != 0))
			goto fail;
		for (k = 0; k < iface->bNumEndpoints; k++) {
			endpoint = &iface->endpoint[k];
			ep = ep_index(endpoint->bEndpointAddress);
			if (ep < 2 || dev->eps[ep].address != 0)
				goto fail;
			dev->eps[ep].address = endpoint->bEndpointAddress;
			dev->eps[ep].type = endpoint->bmAttributes & LIBUSB_TRANSFER_TYPE_MASK;
		}
	}
	dev->eps[1].address = 0x80;
	for (i = 1; i < HOSTUSB_ENDPOINTS; i++) {
		if (dev->eps[i].address == 0)
			continue;
		dev->eps[i].dev = dev;
		dev->eps[i].transfer = libusb_alloc_transfer(0);
		if (dev->eps[i].transfer == NULL)
			goto fail;
	}
	libusb_free_config_descriptor(config);
	libusb_free_device_list(devices, 1);
	return (dev);
fail:
	fprintf(stderr, "hostusb: cannot exclusively open ugen%u.%u (%04x:%04x); "
	    "verify identity, active configuration and host driver detachment\n",
	    bus, address, vendor, product);
	if (config != NULL)
		libusb_free_config_descriptor(config);
	if (devices != NULL)
		libusb_free_device_list(devices, 1);
	hostusb_remove(dev);
	free(dev);
	return (NULL);
}

static struct usb_devemu usb_host = {
	.ue_emu = "hostusb",
	.ue_probe = hostusb_probe,
	.ue_init = hostusb_init,
	.ue_request = hostusb_request,
	.ue_data = hostusb_data,
	.ue_reset = hostusb_reset,
	.ue_remove = hostusb_remove,
	.ue_stop = hostusb_reset,
	.ue_cancel = hostusb_cancel,
};
USB_EMUL_SET(usb_host);
