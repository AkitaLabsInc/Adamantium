/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#undef NDEBUG
#include <assert.h>
#include <limits.h>
#ifdef __amd64__
#define	BHYVE_SNAPSHOT
#endif
#include "../usb_mouse.c"

int raw_stdio;
static struct bhyvegc_image image;
static unsigned int interrupts;
static const char *test_serial;

const char *
get_config_value_node(const nvlist_t *nvl __unused, const char *name)
{
	assert(strcmp(name, "serial") == 0);
	return (test_serial);
}

static void
test_strings(struct usb_hci *hci)
{
	struct usb_device_request req = {
		.bmRequestType = UT_READ_DEVICE,
		.bRequest = UR_GET_DESCRIPTOR,
	};
	struct usb_data_xfer xfer = { .ndata = 1, .ureq = &req };
	struct umouse_softc *first, *second;
	static const uint8_t pad2[] = {
		12, UDESC_STRING, 'p', 0, 'a', 0, 'd', 0, '-', 0, '2', 0
	};
	uint8_t buf[32];
	int n;

	first = umouse_probe(hci, NULL);
	assert(first != NULL && strcmp(first->serial, "01") == 0);
	test_serial = "pad-2";
	second = umouse_probe(hci, NULL);
	assert(second != NULL && strcmp(second->serial, "pad-2") == 0);
	assert(strcmp(first->serial, "01") == 0);
	xfer.data[0].buf = buf;
	USETW(req.wValue, (UDESC_STRING << 8) | UMSTR_SERIAL);
	for (n = 0; n <= 12; n++) {
		memset(buf, 0xaa, sizeof(buf));
		xfer.data[0].blen = n;
		USETW(req.wLength, n);
		assert(umouse_request(second, &xfer) == USB_ERR_NORMAL_COMPLETION);
		assert(xfer.data[0].bdone == n && xfer.data[0].blen == 0);
		assert(buf[n] == 0xaa);
		if (n > 0)
			assert(buf[0] == 12);
	}
	assert(memcmp(buf, pad2, sizeof(pad2)) == 0);
	xfer.data[0].blen = sizeof(buf);
	USETW(req.wLength, sizeof(buf));
	USETW(req.wValue, (UDESC_STRING << 8) | UMSTR_LANG);
	assert(umouse_request(second, &xfer) == USB_ERR_SHORT_XFER);
	assert(xfer.data[0].bdone == 4 && xfer.data[0].blen == sizeof(buf) - 4);
	assert(buf[0] == 4 && buf[1] == UDESC_STRING &&
	    buf[2] == 0x09 && buf[3] == 0x04);
	free(first);
	free(second);
	test_serial = "invalid/name";
	assert(umouse_probe(hci, NULL) == NULL);
	test_serial = "0123456789abcdef0123456789abcdef";
	assert(umouse_probe(hci, NULL) == NULL);
	test_serial = NULL;
	puts("USB tablet serial and descriptor lengths passed");
}

struct bhyvegc_image *
console_get_image(void)
{
	return (&image);
}

void
console_ptr_register(ptr_event_func_t event_cb, void *arg, int pri __unused)
{
	assert(event_cb == umouse_event && arg != NULL);
}

static int
interrupt(struct usb_hci *hci __unused, int ep)
{
	assert(ep == (UE_DIR_IN | UMOUSE_INTR_ENDPT));
	interrupts++;
	return (0);
}

static struct umouse_report
receive(struct umouse_softc *sc)
{
	struct usb_data_xfer xfer = { .ndata = 1 };
	struct umouse_report report;

	xfer.data[0].buf = &report;
	xfer.data[0].blen = sizeof(report);
	assert(umouse_data_handler(sc, &xfer, USB_XFER_IN, 1) ==
	    USB_ERR_NORMAL_COMPLETION);
	assert(xfer.data[0].processed == 1);
	assert(xfer.data[0].bdone == sizeof(report));
	assert(xfer.data[0].blen == 0);
	return (report);
}

#ifdef BHYVE_SNAPSHOT
/* Exercise the tablet serializer without a VM or a snapshot file. */
void
vm_snapshot_buf_err(const char *name __unused, enum vm_snapshot_op op __unused)
{
	abort();
}

int
vm_snapshot_buf(void *data, size_t size, struct vm_snapshot_meta *meta)
{
	struct vm_snapshot_buffer *b = &meta->buffer;

	assert(size <= b->buf_rem);
	if (meta->op == VM_SNAPSHOT_SAVE)
		memcpy(b->buf, data, size);
	else
		memcpy(data, b->buf, size);
	b->buf += size;
	b->buf_rem -= size;
	return (0);
}

static void
test_restore(struct umouse_softc *sc)
{
	uint8_t buf[128];
	struct vm_snapshot_meta meta = {
		.buffer = { .buf = buf, .buf_rem = sizeof(buf) },
		.op = VM_SNAPSHOT_SAVE
	};
	struct umouse_report r;

	umouse_event(1, 128, 192, sc);
	umouse_event(0, 512, 384, sc);
	assert(sc->count == 1);
	assert(umouse_snapshot(sc, &meta) == 0);
	umouse_event(2, 512, 384, sc);
	meta.op = VM_SNAPSHOT_RESTORE;
	meta.buffer.buf_rem = meta.buffer.buf - buf;
	meta.buffer.buf = buf;
	assert(umouse_snapshot(sc, &meta) == 0);
	assert(meta.buffer.buf_rem == 0 && sc->count == 0);
	umouse_event(0, 0, 0, sc);
	r = receive(sc);
	assert(r.buttons == 0 && r.x == 16384 && r.y == 16384);
	assert(receive(sc).x == 0 && !sc->newdata);
}
#endif

int
main(void)
{
	struct usb_hci hci = { .hci_intr = interrupt };
	struct umouse_softc sc = { .hci = &hci };
	struct umouse_report r;
	struct usb_data_xfer xfer = { .ndata = 1 };
	unsigned int i;

	test_strings(&hci);
	assert(umouse_init(&sc) == 0);
	assert(umouse_confd.endpd.bInterval == 4);
	assert(UGETW(umouse_confd.sscompd.wBytesPerInterval) == sizeof(r));
	umouse_event(1, 0, 0, &sc);
	assert(interrupts == 0);
	image.width = 1024;
	image.height = 768;
	umouse_event(0, INT_MAX, -1, &sc);
	r = receive(&sc);
	assert(r.x == INT16_MAX && r.y == 0);

	/* Withhold the guest poll through a drag and two scroll events. */
	umouse_event(1, 512, 384, &sc);
	for (i = 0; i < 1000; i++)
		umouse_event(1, i, 300, &sc);
	assert(sc.count == 1);
	umouse_event(0, 768, 576, &sc);
	umouse_event(8, 768, 576, &sc);
	umouse_event(0, 768, 576, &sc);
	umouse_event(16, 768, 576, &sc);
	umouse_event(0, 768, 576, &sc);
	r = receive(&sc);
	assert(r.buttons == 1 && r.x == 16384 && r.y == 16384);
	r = receive(&sc);
	assert(r.buttons == 0 && r.x == 24576 && r.y == 24576);
	assert(receive(&sc).z == 1);
	assert(receive(&sc).z == -1);
	assert(receive(&sc).z == 0);
	assert(!sc.newdata);

	/* Overflow still delivers the final release and never replays it. */
	for (i = 0; i < 100; i++)
		umouse_event(i % 2 == 0, i, i, &sc);
	assert(sc.count == UMOUSE_HISTORY);
	for (i = 0; i <= UMOUSE_HISTORY; i++) {
		r = receive(&sc);
		assert(r.buttons == (i % 2 == 0));
	}
	assert(!sc.newdata);
	umouse_event(2, 100, 100, &sc);
	umouse_event(4, 100, 100, &sc);
	assert(umouse_reset(&sc) == 0);
	assert(sc.count == 0 && !sc.newdata && sc.um_report.buttons == 0);
	xfer.data[0].buf = &r;
	xfer.data[0].blen = sizeof(r);
	assert(umouse_data_handler(&sc, &xfer, USB_XFER_IN, 1) ==
	    USB_ERR_CANCELLED);
#ifdef BHYVE_SNAPSHOT
	test_restore(&sc);
#endif
	pthread_mutex_destroy(&sc.mtx);
	pthread_mutex_destroy(&sc.ev_mtx);
	puts("Tablet motion, button and wheel ordering, overflow and reset passed");
	return (0);
}
