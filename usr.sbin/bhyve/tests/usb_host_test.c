/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#undef NDEBUG
#include <assert.h>
#define libusb_set_interface_alt_setting test_set_alt
#include "../usb_host.c"

static int notifications;
static int alt_changes;

int
test_set_alt(libusb_device_handle *handle __unused, int iface, int alternate)
{
	assert(iface == 0 && alternate == 3);
	alt_changes++;
	return (0);
}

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
	struct usb_iso_batch batches[2] = {0};
	struct hostusb_ep *second_lane = &dev.eps[HOSTUSB_ENDPOINTS + 3];
	struct hostusb_endpoint layout[HOSTUSB_ENDPOINTS];
	uint8_t alt_indices[32] = {0};
	uint8_t companion[] = { 6, LIBUSB_DT_SS_ENDPOINT_COMPANION, 0, 0, 32, 0 };
	struct libusb_endpoint_descriptor endpoints[] = {
		{ .bEndpointAddress = 0x81, .bmAttributes = LIBUSB_TRANSFER_TYPE_BULK,
		  .wMaxPacketSize = 4 },
		{ .bEndpointAddress = 0x81, .bmAttributes = LIBUSB_TRANSFER_TYPE_ISOCHRONOUS,
		  .wMaxPacketSize = 4, .extra = companion, .extra_length = sizeof(companion) },
	};
	struct libusb_interface_descriptor alts[] = {
		{ .bNumEndpoints = 1, .endpoint = &endpoints[0] },
		{ .bNumEndpoints = 1, .bAlternateSetting = 3, .endpoint = &endpoints[1] },
	};
	struct libusb_interface iface = { .altsetting = alts, .num_altsetting = 2 };
	struct libusb_config_descriptor config = { .bNumInterfaces = 1, .interface = &iface,
	    .bConfigurationValue = 7 };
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

	/* Alternate numbers can differ from descriptor indexes. */
	assert(hostusb_layout(&config, alt_indices, layout));
	assert(layout[3].type == LIBUSB_TRANSFER_TYPE_BULK);
	dev.active_config = &config;
	dev.claimed = true;
	dev.interfaces = 1;
	hostusb_install_layout(&dev, layout);
	assert(hostusb_select_alt(&dev, 0, 3) == 0 && alt_changes == 1);
	assert(dev.alternates[0] == 1 && in->max_iso_packet == 32 &&
	    second_lane->type == LIBUSB_TRANSFER_TYPE_ISOCHRONOUS);
	assert(hostusb_select_alt(&dev, 0, 2) == LIBUSB_ERROR_NOT_FOUND && alt_changes == 1);

	/* Independent native lanes retain packet boundaries after a short packet. */
	second_lane->dev = &dev;
	second_lane->address = 0x81;
	memset(first, 0, sizeof(first));
	memset(second, 0, sizeof(second));
	batches[0].lane = 0;
	batches[0].count = 2;
	usb_data_xfer_append(&batches[0].packets[0], first, 2, NULL, 1);
	usb_data_xfer_append(&batches[0].packets[0], first + 2, 2, NULL, 1);
	usb_data_xfer_append(&batches[0].packets[1], second, 4, NULL, 1);
	batches[1].lane = 1;
	batches[1].count = 1;
	usb_data_xfer_append(&batches[1].packets[0], payload, 4, NULL, 1);
	assert(hostusb_iso(&dev, &batches[0], USB_XFER_IN, 1) == USB_ERR_PENDING_REQUESTS);
	assert(hostusb_iso(&dev, &batches[1], USB_XFER_IN, 1) == USB_ERR_PENDING_REQUESTS);
	assert(in->iso_packets == 2 && in->packet_length[0] == 4 && in->packet_length[1] == 4);
	assert(second_lane->iso_packets == 1 && second_lane->iso_sequence > in->iso_sequence);
	memcpy(in->buffer, "abXXwxyz", 8);
	in->packet_actual[0] = 2;
	in->packet_actual[1] = 4;
	in->packet_result[0] = in->packet_result[1] = USB_ERR_NORMAL_COMPLETION;
	in->state = HOSTUSB_DONE;
	in->result = USB_ERR_NORMAL_COMPLETION;
	assert(hostusb_iso(&dev, &batches[0], USB_XFER_IN, 1) == USB_ERR_NORMAL_COMPLETION);
	assert(batches[0].results[0] == USB_ERR_SHORT_XFER && batches[0].results[1] == 0);
	assert(memcmp(first, "ab\0\0", 4) == 0 && memcmp(second, "wxyz", 4) == 0);
	assert(second_lane->state == HOSTUSB_QUEUED);
	hostusb_cancel(&dev, 0x81);
	assert(second_lane->state == HOSTUSB_IDLE && in->state == HOSTUSB_IDLE);
	dev.active_config = NULL;

	free(in->buffer);
	free(out->buffer);
	free(control->buffer);
	free(second_lane->buffer);
	pthread_mutex_destroy(&xfer.mtx);
	pthread_mutex_destroy(&dev.mtx);
	puts("host USB cancellation, alternate layouts and independent isochronous packet lanes passed");
	return (0);
}
