/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#undef NDEBUG
#include <assert.h>
#include "../usb_host.c"

static int notifications;

static int
interrupt(struct usb_hci *hci __unused, int endpoint)
{
	assert(endpoint == 0x81 || endpoint == 0x01 || endpoint == 0x80);
	notifications++;
	return (0);
}

const char *
get_config_value_node(const nvlist_t *nvl __unused, const char *key __unused)
{
	return (NULL);
}

int
main(void)
{
	struct usb_hci hci = { .hci_intr = interrupt };
	struct hostusb dev = { .hci = &hci, .configured = true, .config = 7 };
	struct hostusb_ep *in = &dev.eps[3], *out = &dev.eps[2];
	struct hostusb_ep *control = &dev.eps[1];
	struct usb_device_request request = {0};
	struct usb_data_xfer xfer;
	uint8_t first[4] = {0}, second[4] = {0};
	uint8_t payload[4] = {1, 2, 3, 4};

	pthread_mutex_init(&dev.mtx, NULL);
	USB_DATA_XFER_INIT(&xfer);
	in->dev = out->dev = control->dev = &dev;
	in->address = 0x81;
	in->type = LIBUSB_TRANSFER_TYPE_INTERRUPT;
	out->address = 0x01;
	out->type = LIBUSB_TRANSFER_TYPE_BULK;
	control->address = 0x80;

	usb_data_xfer_append(&xfer, first, sizeof(first), NULL, 1);
	assert(hostusb_data(&dev, &xfer, USB_XFER_IN, 1) == USB_ERR_PENDING_REQUESTS);
	assert(in->state == HOSTUSB_QUEUED && memcmp(first, "\0\0\0\0", 4) == 0);
	in->state = HOSTUSB_ACTIVE;
	hostusb_cancel(&dev, 0x81);
	USB_DATA_XFER_RESET(&xfer);
	usb_data_xfer_append(&xfer, second, sizeof(second), NULL, 1);
	assert(hostusb_data(&dev, &xfer, USB_XFER_IN, 1) == USB_ERR_PENDING_REQUESTS);
	assert(in->retry && in->cancelled);
	memcpy(in->buffer, payload, sizeof(payload));
	hostusb_complete(in, USB_ERR_NORMAL_COMPLETION, sizeof(payload));
	assert(in->state == HOSTUSB_IDLE && notifications == 1);
	assert(memcmp(second, "\0\0\0\0", 4) == 0);
	assert(hostusb_data(&dev, &xfer, USB_XFER_IN, 1) == USB_ERR_PENDING_REQUESTS);
	in->state = HOSTUSB_ACTIVE;
	memcpy(in->buffer, payload, 3);
	hostusb_complete(in, USB_ERR_NORMAL_COMPLETION, 3);
	assert(hostusb_data(&dev, &xfer, USB_XFER_IN, 1) == USB_ERR_SHORT_XFER);
	assert(memcmp(second, payload, 3) == 0 && second[3] == 0);
	assert(xfer.data[0].bdone == 3 && xfer.data[0].blen == 1);

	USB_DATA_XFER_RESET(&xfer);
	usb_data_xfer_append(&xfer, payload, sizeof(payload), NULL, 1);
	assert(hostusb_data(&dev, &xfer, USB_XFER_OUT, 1) == USB_ERR_PENDING_REQUESTS);
	payload[0] = 99;
	assert(out->buffer[0] == 1);
	hostusb_cancel(&dev, 1);
	assert(out->state == HOSTUSB_IDLE);

	USB_DATA_XFER_RESET(&xfer);
	request.bmRequestType = UT_READ_DEVICE;
	request.bRequest = UR_GET_CONFIG;
	USETW(request.wLength, 1);
	xfer.ureq = &request;
	usb_data_xfer_append(&xfer, first, 1, NULL, 1);
	assert(hostusb_request(&dev, &xfer) == USB_ERR_PENDING_REQUESTS);
	control->state = HOSTUSB_ACTIVE;
	assert(hostusb_control(control));
	assert(hostusb_request(&dev, &xfer) == USB_ERR_NORMAL_COMPLETION);
	assert(first[0] == 7 && xfer.data[0].blen == 0);

	free(in->buffer);
	free(out->buffer);
	free(control->buffer);
	pthread_mutex_destroy(&xfer.mtx);
	pthread_mutex_destroy(&dev.mtx);
	puts("host USB pending, cancellation, short transfer and virtual control passed");
	return (0);
}
