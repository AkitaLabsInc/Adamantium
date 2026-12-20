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
#define HOSTUSB_TRANSFERS	(HOSTUSB_ENDPOINTS * USB_ISO_BATCH_LANES)
#define HOSTUSB_MAX_TRANSFER	(USB_MAX_XFER_BLOCKS * 0x1ffff)
#define HOSTUSB_MAX_ISO_PACKET	65536U
#define HOSTUSB_CONTROL_TIMEOUT	5000
#define HOSTUSB_CHANGE_TIMEOUT	1000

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
	uint8_t iface;
	uint32_t max_iso_packet;
	unsigned int iso_packets;
	uint64_t ready_ns;
	uint64_t iso_sequence;
	unsigned int packet_length[USB_ISO_BATCH_PACKETS];
	unsigned int packet_actual[USB_ISO_BATCH_PACKETS];
	int packet_result[USB_ISO_BATCH_PACKETS];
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
	struct hostusb_ep eps[HOSTUSB_TRANSFERS];
	struct libusb_config_descriptor *active_config;
	uint8_t alternates[32];
	uint32_t interfaces;
	uint32_t changing;
	uint64_t next_iso_sequence;
	uint8_t config;
	bool claimed;
	bool configured;
	bool started;
	bool stopping;
	bool disconnected;
};

static void hostusb_cancel_locked(struct hostusb_ep *ep);

struct hostusb_endpoint {
	uint8_t type;
	uint8_t iface;
	uint32_t max_iso_packet;
};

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
	unsigned int i;

	if (transfer->type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS) {
		pthread_mutex_lock(&ep->dev->mtx);
		for (i = 0; i < ep->iso_packets; i++) {
			ep->packet_result[i] = transfer_error(transfer->status);
			ep->packet_actual[i] = 0;
			if (transfer->status == LIBUSB_TRANSFER_COMPLETED &&
			    i < (unsigned int)transfer->num_iso_packets) {
				ep->packet_result[i] = transfer_error(transfer->iso_packet_desc[i].status);
				ep->packet_actual[i] = MIN(transfer->iso_packet_desc[i].actual_length,
				    ep->packet_length[i]);
			} else if (transfer->status == LIBUSB_TRANSFER_COMPLETED)
				ep->packet_result[i] = USB_ERR_IOERROR;
		}
		pthread_mutex_unlock(&ep->dev->mtx);
	}

	if (transfer->status == LIBUSB_TRANSFER_NO_DEVICE)
		hostusb_disconnected(ep->dev);
	hostusb_complete(ep, transfer_error(transfer->status),
	    MAX(transfer->actual_length, 0));
}

static uint32_t
hostusb_iso_packet_size(const struct libusb_endpoint_descriptor *endpoint)
{
	const uint8_t *extra = endpoint->extra;
	int remaining = endpoint->extra_length;
	uint32_t size;

	size = (endpoint->wMaxPacketSize & 0x7ff) *
	    (1U + ((endpoint->wMaxPacketSize >> 11) & 3));
	/* SuperSpeed companion describes the total bytes per service interval. */
	while (extra != NULL && remaining >= 2 && extra[0] >= 2 && extra[0] <= remaining) {
		if (extra[1] == LIBUSB_DT_SS_ENDPOINT_COMPANION && extra[0] >= 6) {
			size = le16dec(extra + 4);
			break;
		}
		remaining -= extra[0];
		extra += extra[0];
	}
	return (MIN(size, HOSTUSB_MAX_ISO_PACKET));
}

/* Validate the complete active endpoint layout before touching hardware. */
static bool
hostusb_layout(const struct libusb_config_descriptor *config, const uint8_t *alt,
    struct hostusb_endpoint *layout)
{
	const struct libusb_interface_descriptor *iface;
	const struct libusb_endpoint_descriptor *endpoint;
	unsigned int i, j, index;

	memset(layout, 0, HOSTUSB_ENDPOINTS * sizeof(*layout));
	if (config == NULL)
		return (true);
	if (config->bNumInterfaces > 32)
		return (false);
	for (i = 0; i < config->bNumInterfaces; i++) {
		if (config->interface[i].num_altsetting < 1 ||
		    alt[i] >= config->interface[i].num_altsetting ||
		    config->interface[i].altsetting[0].bAlternateSetting != 0)
			return (false);
		iface = &config->interface[i].altsetting[alt[i]];
		if (iface->bInterfaceNumber != i || iface->bInterfaceClass == LIBUSB_CLASS_HUB)
			return (false);
		for (j = 0; j < iface->bNumEndpoints; j++) {
			endpoint = &iface->endpoint[j];
			index = ep_index(endpoint->bEndpointAddress);
			if (index < 2 || (endpoint->bEndpointAddress & 0x70) != 0 ||
			    layout[index].type != 0 ||
			    (endpoint->bmAttributes & LIBUSB_TRANSFER_TYPE_MASK) == 0)
				return (false);
			layout[index].type = endpoint->bmAttributes & LIBUSB_TRANSFER_TYPE_MASK;
			layout[index].iface = i;
			if (layout[index].type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS)
				layout[index].max_iso_packet = hostusb_iso_packet_size(endpoint);
		}
	}
	return (true);
}

static void
hostusb_install_layout(struct hostusb *dev, const struct hostusb_endpoint *layout)
{
	unsigned int i, index;

	for (i = 2; i < HOSTUSB_TRANSFERS; i++) {
		index = i % HOSTUSB_ENDPOINTS;
		if (index < 2)
			continue;
		dev->eps[i].type = layout[index].type;
		dev->eps[i].iface = layout[index].iface;
		dev->eps[i].max_iso_packet = layout[index].max_iso_packet;
	}
}

static uint64_t
hostusb_now_ns(void)
{
	struct timespec now;

	clock_gettime(CLOCK_MONOTONIC, &now);
	return ((uint64_t)now.tv_sec * 1000000000 + now.tv_nsec);
}

static uint64_t
hostusb_milliseconds(void)
{
	return (hostusb_now_ns() / 1000000);
}

/*
 * The guest must stop affected endpoints before changing their layout.
 * Drain asynchronous cancellations while unrelated interfaces keep running.
 * All libusb calls here occur on the device's event worker.
 */
static int
hostusb_quiesce(struct hostusb *dev, uint32_t mask)
{
	struct hostusb_ep *ep;
	struct timeval timeout;
	uint64_t cancel;
	uint64_t deadline = hostusb_milliseconds() + HOSTUSB_CHANGE_TIMEOUT;
	bool waiting;
	unsigned int i;
	int result;

	pthread_mutex_lock(&dev->mtx);
	dev->changing = mask;
	pthread_mutex_unlock(&dev->mtx);
	for (;;) {
		waiting = false;
		cancel = 0;
		result = 0;
		pthread_mutex_lock(&dev->mtx);
		if (dev->stopping || dev->disconnected || dev->eps[1].cancelled)
			result = LIBUSB_ERROR_INTERRUPTED;
		for (i = 2; result == 0 && i < HOSTUSB_TRANSFERS; i++) {
			if ((mask & (UINT32_C(1) << (i % HOSTUSB_ENDPOINTS))) == 0)
				continue;
			ep = &dev->eps[i];
			if (ep->state == HOSTUSB_IDLE)
				continue;
			if (!ep->cancelled) {
				result = LIBUSB_ERROR_BUSY;
				break;
			}
			if (ep->state == HOSTUSB_ACTIVE) {
				ep->state = HOSTUSB_CANCELLING;
				cancel |= UINT64_C(1) << i;
			}
			waiting = true;
		}
		pthread_mutex_unlock(&dev->mtx);
		for (i = 2; i < HOSTUSB_TRANSFERS; i++) {
			if ((cancel & (UINT64_C(1) << i)) != 0)
				(void)libusb_cancel_transfer(dev->eps[i].transfer);
		}
		if (result != 0 || !waiting)
			return (result);
		if (hostusb_milliseconds() >= deadline)
			return (LIBUSB_ERROR_TIMEOUT);
		timeout = (struct timeval){ .tv_usec = 5000 };
		result = libusb_handle_events_timeout(dev->context, &timeout);
		if (result != 0 && result != LIBUSB_ERROR_INTERRUPTED)
			return (result);
	}
}

static void
hostusb_end_change(struct hostusb *dev)
{
	pthread_mutex_lock(&dev->mtx);
	dev->changing = 0;
	pthread_mutex_unlock(&dev->mtx);
}

static int
hostusb_select_alt(struct hostusb *dev, unsigned int iface, unsigned int value)
{
	struct hostusb_endpoint layout[HOSTUSB_ENDPOINTS];
	struct libusb_config_descriptor *config = dev->active_config;
	uint8_t alternates[32];
	uint32_t mask = 0;
	uint64_t deadline;
	struct timeval timeout;
	unsigned int i, index;
	int error;

	if (config == NULL || iface >= config->bNumInterfaces || value > UINT8_MAX)
		return (LIBUSB_ERROR_INVALID_PARAM);
	for (index = 0; index < (unsigned int)config->interface[iface].num_altsetting; index++) {
		if (config->interface[iface].altsetting[index].bAlternateSetting == value)
			break;
	}
	if (index == (unsigned int)config->interface[iface].num_altsetting)
		return (LIBUSB_ERROR_NOT_FOUND);
	if (index == dev->alternates[iface])
		return (0);
	memcpy(alternates, dev->alternates, sizeof(alternates));
	alternates[iface] = index;
	if (!hostusb_layout(config, alternates, layout))
		return (LIBUSB_ERROR_INVALID_PARAM);
	for (i = 2; i < HOSTUSB_ENDPOINTS; i++) {
		if ((dev->eps[i].type != 0 && dev->eps[i].iface == iface) ||
		    (layout[i].type != 0 && layout[i].iface == iface))
			mask |= UINT32_C(1) << i;
	}
	error = hostusb_quiesce(dev, mask);
	if (error != 0)
		goto done;
	/* The native cancellation can finish just after its user callback. */
	deadline = hostusb_milliseconds() + HOSTUSB_CHANGE_TIMEOUT;
	do {
		error = libusb_set_interface_alt_setting(dev->handle, iface, value);
		if (error != LIBUSB_ERROR_BUSY)
			break;
		timeout = (struct timeval){ .tv_usec = 5000 };
		(void)libusb_handle_events_timeout(dev->context, &timeout);
	} while (hostusb_milliseconds() < deadline);
	if (error == 0) {
		pthread_mutex_lock(&dev->mtx);
		memcpy(dev->alternates, alternates, sizeof(alternates));
		hostusb_install_layout(dev, layout);
		pthread_mutex_unlock(&dev->mtx);
	}
done:
	hostusb_end_change(dev);
	return (error);
}

static int
hostusb_select_config(struct hostusb *dev, unsigned int value)
{
	struct libusb_config_descriptor *config = NULL, *old;
	struct hostusb_endpoint layout[HOSTUSB_ENDPOINTS];
	uint8_t alternates[32] = {0};
	unsigned int i;
	int error, actual;

	if (value > UINT8_MAX)
		return (LIBUSB_ERROR_INVALID_PARAM);
	if (value != 0 && libusb_get_config_descriptor_by_value(
	    libusb_get_device(dev->handle), value, &config) != 0)
		return (LIBUSB_ERROR_NOT_FOUND);
	if (!hostusb_layout(config, alternates, layout)) {
		error = LIBUSB_ERROR_INVALID_PARAM;
		goto done;
	}
	error = hostusb_quiesce(dev, UINT32_MAX & ~3U);
	if (error != 0)
		goto done;
	for (i = 0; i < 32; i++) {
		if ((dev->interfaces & (UINT32_C(1) << i)) == 0)
			continue;
		error = libusb_release_interface(dev->handle, i);
		if (error != 0)
			goto lost;
		dev->interfaces &= ~(UINT32_C(1) << i);
	}
	/* The native kernel optimizes away selecting the same configuration.
	 * Unconfigure first to reset alternate settings and endpoint toggles. */
	if (value != 0 && value == dev->config &&
	    libusb_set_configuration(dev->handle, 0) != 0)
		goto lost;
	if (libusb_set_configuration(dev->handle, value) != 0 ||
	    libusb_get_configuration(dev->handle, &actual) != 0 || actual != (int)value)
		goto lost;
	if (config != NULL) {
		for (i = 0; i < config->bNumInterfaces; i++) {
			if (libusb_kernel_driver_active(dev->handle, i) != 0 ||
			    libusb_claim_interface(dev->handle, i) != 0)
				goto lost;
			dev->interfaces |= UINT32_C(1) << i;
		}
	}
	pthread_mutex_lock(&dev->mtx);
	old = dev->active_config;
	dev->active_config = config;
	config = NULL;
	dev->config = value;
	dev->configured = value != 0 && !dev->eps[1].cancelled && !dev->stopping;
	memcpy(dev->alternates, alternates, sizeof(alternates));
	hostusb_install_layout(dev, layout);
	pthread_mutex_unlock(&dev->mtx);
	if (old != NULL)
		libusb_free_config_descriptor(old);
	error = 0;
	goto done;
lost:
	/* Device state after a failed physical configuration is uncertain. */
	hostusb_disconnected(dev);
	error = LIBUSB_ERROR_NO_DEVICE;
done:
	hostusb_end_change(dev);
	if (config != NULL)
		libusb_free_config_descriptor(config);
	return (error);
}

/*
 * Address management stays virtual. A journalled raw-device claim prevents
 * host driver probes while physical configurations and alternate modes change.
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
	bool select_config = false, select_alt = false;
	int error;

	pthread_mutex_lock(&dev->mtx);
	switch ((setup->bmRequestType << 8) | setup->bRequest) {
	case (UT_WRITE_DEVICE << 8) | UR_SET_ADDRESS:
		if (length != 0 || index != 0 || value > 127)
			result = USB_ERR_STALLED;
		break;
	case (UT_WRITE_DEVICE << 8) | UR_SET_CONFIG:
		if (length != 0 || index != 0 || value > UINT8_MAX ||
		    (!dev->claimed && value != 0 && value != dev->config))
			result = USB_ERR_STALLED;
		else if (dev->claimed && !ep->cancelled)
			select_config = true;
		else if (!ep->cancelled) {
			int i;

			dev->configured = value != 0;
			for (i = 2; i < HOSTUSB_TRANSFERS; i++)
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
		    !(dev->interfaces & (UINT32_C(1) << index)) || value > UINT8_MAX ||
		    length != ((setup->bmRequestType & UT_READ) != 0 ? 1 : 0))
			result = USB_ERR_STALLED;
		else if (length == 1) {
			if (value != 0)
				result = USB_ERR_STALLED;
			else {
				ep->buffer[LIBUSB_CONTROL_SETUP_SIZE] = dev->active_config != NULL ?
				    dev->active_config->interface[index].altsetting[dev->alternates[index]].bAlternateSetting : 0;
				actual = 1;
			}
		} else if (dev->claimed && !ep->cancelled)
			select_alt = true;
		else if (value != 0)
			result = USB_ERR_STALLED;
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
	if (select_config || select_alt) {
		error = select_config ? hostusb_select_config(dev, value) :
		    hostusb_select_alt(dev, index, value);
		if (error == LIBUSB_ERROR_NO_DEVICE) {
			hostusb_disconnected(dev);
			result = USB_ERR_NOT_CONFIGURED;
		} else if (error != 0)
			result = USB_ERR_STALLED;
	}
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
	unsigned int i;
	int error;

	if (ep->address == 0x80) {
		if (hostusb_control(ep))
			return;
		libusb_fill_control_transfer(ep->transfer, dev->handle, ep->buffer,
		    hostusb_callback, ep, HOSTUSB_CONTROL_TIMEOUT);
	} else if (ep->type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS) {
		libusb_fill_iso_transfer(ep->transfer, dev->handle, ep->address,
		    ep->buffer, ep->length, ep->iso_packets, hostusb_callback, ep, 0);
		for (i = 0; i < ep->iso_packets; i++) {
			ep->transfer->iso_packet_desc[i].length = ep->packet_length[i];
			ep->transfer->iso_packet_desc[i].actual_length = 0;
			ep->packet_result[i] = USB_ERR_IOERROR;
			ep->packet_actual[i] = 0;
		}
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
	struct hostusb_ep *ep, *other;
	struct timeval timeout;
	enum hostusb_state state;
	bool stopping, busy, disconnected;
	struct timespec now;
	uint64_t earliest, current;
	time_t check_at = 0;
	int i, error;

	for (;;) {
		busy = false;
		earliest = UINT64_MAX;
		current = hostusb_now_ns();
		for (i = 1; i < HOSTUSB_TRANSFERS; i++) {
			ep = &dev->eps[i];
			pthread_mutex_lock(&dev->mtx);
			state = ep->state;
			if (state == HOSTUSB_QUEUED) {
				if (ep->iso_packets != 0) {
					other = &dev->eps[i ^ HOSTUSB_ENDPOINTS];
					if (other->state == HOSTUSB_QUEUED &&
					    other->iso_sequence < ep->iso_sequence) {
						earliest = MIN(earliest, other->ready_ns);
						busy = true;
						pthread_mutex_unlock(&dev->mtx);
						continue;
					}
				}
				if (ep->ready_ns > current) {
					earliest = MIN(earliest, ep->ready_ns);
					busy = true;
					pthread_mutex_unlock(&dev->mtx);
					continue;
				}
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
		if (earliest != UINT64_MAX) {
			current = hostusb_now_ns();
			timeout.tv_usec = earliest <= current ? 0 :
			    MIN(UINT64_C(250000), (earliest - current + 999) / 1000);
		}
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
	if (ep_index(endpoint) >= 2)
		hostusb_cancel_locked(&dev->eps[HOSTUSB_ENDPOINTS + ep_index(endpoint)]);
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
	for (i = 1; i < HOSTUSB_TRANSFERS; i++)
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
		for (i = 1; i < HOSTUSB_TRANSFERS; i++)
			hostusb_cancel_locked(&dev->eps[i]);
		pthread_mutex_unlock(&dev->mtx);
		libusb_interrupt_event_handler(dev->context);
		pthread_join(dev->worker, NULL);
	}
	for (i = 1; i < HOSTUSB_TRANSFERS; i++) {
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
	if (dev->active_config != NULL)
		libusb_free_config_descriptor(dev->active_config);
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
	if (header == 0 && ep->state == HOSTUSB_IDLE &&
	    (dev->changing & (UINT32_C(1) << ep_index(endpoint))) != 0) {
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
	ep->iso_packets = 0;
	ep->ready_ns = 0;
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

/* Each lane owns its bounce buffer until all physical packets complete. */
static int
hostusb_iso(void *arg, struct usb_iso_batch *batch, int dir, int epctx)
{
	struct hostusb *dev = arg;
	struct hostusb_ep *ep;
	struct usb_data_xfer *packet;
	struct usb_data_xfer_block *block;
	unsigned int endpoint, i, j;
	size_t total = 0, length, available, count, offset;
	int index, result;
	uint8_t *buf;

	if (epctx < 1 || epctx > 15 || batch->lane >= USB_ISO_BATCH_LANES ||
	    batch->count == 0 || batch->count > USB_ISO_BATCH_PACKETS)
		return (USB_ERR_INVAL);
	endpoint = ep_index(epctx | (dir ? 0x80 : 0));
	ep = &dev->eps[batch->lane * HOSTUSB_ENDPOINTS + endpoint];
	pthread_mutex_lock(&dev->mtx);
	if (dev->disconnected || !dev->configured ||
	    (ep->state == HOSTUSB_IDLE && (dev->changing & (UINT32_C(1) << endpoint)) != 0)) {
		result = USB_ERR_NOT_CONFIGURED;
		goto out;
	}
	if (ep->type != LIBUSB_TRANSFER_TYPE_ISOCHRONOUS || ep->max_iso_packet == 0) {
		result = USB_ERR_STALLED;
		goto out;
	}
	if (ep->state == HOSTUSB_DONE) {
		if (ep->iso_packets != batch->count) {
			ep->state = HOSTUSB_IDLE;
			result = USB_ERR_IOERROR;
			goto out;
		}
		for (i = 0; i < batch->count; i++) {
			packet = &batch->packets[i];
			available = ep->packet_actual[i];
			offset = total;
			for (j = 0, index = packet->head; j < (unsigned int)packet->ndata; j++) {
				block = &packet->data[index];
				count = MIN((size_t)block->blen, available);
				if (dir == USB_XFER_IN && count != 0)
					memcpy(block->buf, ep->buffer + offset, count);
				block->blen -= count;
				block->bdone = count;
				block->processed = 1;
				offset += count;
				available -= count;
				index = (index + 1) % USB_MAX_XFER_BLOCKS;
			}
			result = ep->result == USB_ERR_NORMAL_COMPLETION ? ep->packet_result[i] : ep->result;
			if (result == USB_ERR_NORMAL_COMPLETION && ep->packet_actual[i] < ep->packet_length[i])
				result = USB_ERR_SHORT_XFER;
			batch->results[i] = result;
			/* The next packet starts after the requested length, even for
			 * a short packet or a missed service interval. */
			total += ep->packet_length[i];
		}
		ep->state = HOSTUSB_IDLE;
		result = USB_ERR_NORMAL_COMPLETION;
		goto out;
	}
	if (ep->state != HOSTUSB_IDLE) {
		if (ep->cancelled)
			ep->retry = true;
		result = USB_ERR_PENDING_REQUESTS;
		goto out;
	}
	for (i = 0; i < batch->count; i++) {
		packet = &batch->packets[i];
		length = 0;
		for (j = 0, index = packet->head; j < (unsigned int)packet->ndata; j++) {
			block = &packet->data[index];
			if (block->blen < 0 || (block->blen != 0 && block->buf == NULL) ||
			    (size_t)block->blen > ep->max_iso_packet - length) {
				result = USB_ERR_BAD_BUFSIZE;
				goto out;
			}
			length += block->blen;
			index = (index + 1) % USB_MAX_XFER_BLOCKS;
		}
		ep->packet_length[i] = length;
		total += length;
	}
	if (ep->capacity < MAX(total, 1)) {
		buf = realloc(ep->buffer, MAX(total, 1));
		if (buf == NULL) {
			result = USB_ERR_NOMEM;
			goto out;
		}
		ep->buffer = buf;
		ep->capacity = MAX(total, 1);
	}
	if (dir == USB_XFER_OUT) {
		offset = 0;
		for (i = 0; i < batch->count; i++) {
			packet = &batch->packets[i];
			for (j = 0, index = packet->head; j < (unsigned int)packet->ndata; j++) {
				block = &packet->data[index];
				if (block->blen != 0)
					memcpy(ep->buffer + offset, block->buf, block->blen);
				offset += block->blen;
				index = (index + 1) % USB_MAX_XFER_BLOCKS;
			}
		}
	}
	ep->length = total;
	ep->iso_packets = batch->count;
	ep->iso_sequence = ++dev->next_iso_sequence;
	/* Leave the native host controller one millisecond of scheduling lead. */
	ep->ready_ns = batch->start_ns > 1000000 ? batch->start_ns - 1000000 : 0;
	ep->state = HOSTUSB_QUEUED;
	result = USB_ERR_PENDING_REQUESTS;
	libusb_interrupt_event_handler(dev->context);
out:
	pthread_mutex_unlock(&dev->mtx);
	return (result);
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
	struct hostusb_endpoint layout[HOSTUSB_ENDPOINTS];
	struct usb_alt_interface alt;
	struct usb_device_info device_info;
	const char *serial;
	unsigned char string[256];
	unsigned bus, address, vendor, product, expected_plugtime;
	uint32_t plugtime;
	ssize_t n, i;
	int j, speed, length, fd, claimed = 0, actual;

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
	fd = libusb20_dev_get_fd((struct libusb20_device *)(void *)dev->handle);
	if (get_config_value_node(nvl, "plugtime") != NULL &&
	    (!parse_id(nvl, "plugtime", UINT32_MAX, &expected_plugtime) ||
	    ioctl(fd, USB_GET_PLUGTIME, &plugtime) != 0 ||
	    plugtime != expected_plugtime))
		goto fail;
	if (ioctl(fd, USB_GET_PASSTHROUGH, &claimed) != 0 && errno != ENOTTY)
		goto fail;
	dev->claimed = claimed != 0;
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
	case LIBUSB_SPEED_SUPER_PLUS:
		if (ioctl(fd, USB_GET_DEVICEINFO, &device_info) != 0)
			goto fail;
		switch (device_info.udi_speed) {
		case USB_SPEED_SUPER_PLUS:
			hci->hci_speed = XHCI_PS_SPEED_SS_PLUS_GEN2;
			break;
		case USB_SPEED_SUPER_PLUS_X2:
			hci->hci_speed = XHCI_PS_SPEED_SS_PLUS_GEN1_x2;
			break;
		case USB_SPEED_SUPER_PLUS_GEN2_X2:
			hci->hci_speed = XHCI_PS_SPEED_SS_PLUS_GEN2_x2;
			break;
		default:
			goto fail;
		}
		break;
	default:
		goto fail;
	}
	hci->hci_usbver = speed >= LIBUSB_SPEED_SUPER ? 3 : 2;
	if (libusb_get_configuration(dev->handle, &actual) != 0 ||
	    (actual == 0 && !dev->claimed))
		goto fail;
	if (actual != 0) {
		if (libusb_get_active_config_descriptor(physical, &config) != 0 ||
		    config->bConfigurationValue != actual ||
		    !hostusb_layout(config, dev->alternates, layout))
			goto fail;
		for (j = 0; j < config->bNumInterfaces; j++) {
			if (libusb_kernel_driver_active(dev->handle, j) != 0 ||
			    libusb_claim_interface(dev->handle, j) != 0)
				goto fail;
			dev->interfaces |= UINT32_C(1) << j;
			alt.uai_interface_index = j;
			if (ioctl(fd, USB_GET_ALTINTERFACE, &alt) != 0 ||
			    (alt.uai_alt_index != 0 && (!dev->claimed ||
			    libusb_set_interface_alt_setting(dev->handle, j, 0) != 0)))
				goto fail;
		}
		hostusb_install_layout(dev, layout);
	}
	dev->config = actual;
	dev->active_config = config;
	config = NULL;
	for (i = 1; i < HOSTUSB_TRANSFERS; i++) {
		j = i % HOSTUSB_ENDPOINTS;
		if (i >= HOSTUSB_ENDPOINTS && j < 2)
			continue;
		dev->eps[i].address = (j / 2) | ((j & 1) ? 0x80 : 0);
		dev->eps[i].dev = dev;
		dev->eps[i].transfer = libusb_alloc_transfer(i == 1 ? 0 : USB_ISO_BATCH_PACKETS);
		if (dev->eps[i].transfer == NULL)
			goto fail;
	}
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
	.ue_iso = hostusb_iso,
	.ue_reset = hostusb_reset,
	.ue_remove = hostusb_remove,
	.ue_stop = hostusb_reset,
	.ue_cancel = hostusb_cancel,
};
USB_EMUL_SET(usb_host);
