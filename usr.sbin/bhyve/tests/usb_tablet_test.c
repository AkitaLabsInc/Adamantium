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
