/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#undef NDEBUG
#include <assert.h>
#include "../pci_xhci.c"

static _Alignas(4096) uint8_t ram[65536];
static int submissions;
static unsigned int iso_submissions;
static bool iso_pending[USB_ISO_BATCH_LANES];
static bool iso_ready[USB_ISO_BATCH_LANES];
int raw_stdio;

static void
reset_after_handoff(void)
{
	struct pci_devinst pi = {0};
	struct pci_xhci_softc sc = { .xsc_pi = &pi };
	struct pci_xhci_dev_emu dev = { .xsc = &sc };
	struct pci_xhci_dev_emu *slots[XHCI_MAX_SLOTS] = { &dev };
	struct usb_devemu emu = {0};
	struct xhci_dev_ctx *ctx = (void *)(ram + 0x1000);
	struct xhci_dev_ctx saved;
	struct xhci_trb event = {0};

	sc.slots = slots;
	sc.opregs.dcbaa_p = (void *)ram;
	sc.opregs.cr_p = (void *)(ram + 0x2000);
	sc.rtsregs.erst_p = (void *)(ram + 0x4000);
	sc.rtsregs.er_size = 64;
	sc.rtsregs.intrreg.iman = XHCI_IMAN_INTR_ENA;
	dev.dev_ue = &emu;
	dev.dev_ctx = ctx;
	dev.hci.hci_address = 1;
	dev.dev_slotstate = XHCI_ST_CONFIGURED;
	pci_xhci_init_ep(&dev, 1);
	assert(dev.eps[1].ep_xfer != NULL);

	/* The OS can reuse the firmware's DMA pages before resetting xHCI. */
	memset(ctx, 0xf3, sizeof(*ctx));
	memcpy(&saved, ctx, sizeof(saved));
	assert(pci_xhci_usbcmd_write(&sc, XHCI_CMD_HCRST) == 0);
	assert(memcmp(ctx, &saved, sizeof(saved)) == 0);
	assert(dev.dev_ctx == NULL && dev.eps[1].ep_xfer == NULL);
	assert(dev.hci.hci_address == 0 && dev.dev_slotstate == XHCI_ST_DISABLED);
	assert(sc.opregs.dcbaa_p == NULL && sc.opregs.cr_p == NULL);
	assert(sc.rtsregs.erst_p == NULL && sc.rtsregs.er_size == 0);
	assert(sc.rtsregs.intrreg.iman == 0 && XHCI_HALTED(&sc));
	assert(pci_xhci_insert_event(&sc, &event, 0) != XHCI_TRB_ERROR_SUCCESS);
	assert(pci_xhci_usbcmd_write(&sc, XHCI_CMD_HCRST | XHCI_CMD_RS) == 0);
	memset(ram, 0, sizeof(ram));
}

void *
paddr_guest2host(struct vmctx *ctx __unused, uintptr_t addr, size_t len)
{
	if (addr > sizeof(ram) || len > sizeof(ram) - addr)
		return (NULL);
	return (ram + addr);
}

int
pci_msi_enabled(struct pci_devinst *pi __unused)
{
	return (0);
}

void
pci_generate_msi(struct pci_devinst *pi __unused, int msgnum __unused)
{
}

void
pci_lintr_assert(struct pci_devinst *pi __unused)
{
}

void
pci_lintr_deassert(struct pci_devinst *pi __unused)
{
}

static int
receive(void *arg __unused, struct usb_data_xfer *xfer, int dir, int endpoint)
{
	struct usb_data_xfer_block *block = &xfer->data[xfer->head];

	assert(dir == USB_XFER_IN && endpoint == 1);
	if (++submissions & 1)
		return (USB_ERR_PENDING_REQUESTS);
	assert(block->blen == 4 && block->buf == ram + 0x3000);
	memset(block->buf, 0xa5, 3);
	block->bdone = 3;
	block->blen = 1;
	block->processed = 1;
	return (USB_ERR_SHORT_XFER);
}

static int
receive_iso(void *arg __unused, struct usb_iso_batch *batch, int dir, int endpoint)
{
	unsigned int i, lane = batch->lane;
	struct usb_data_xfer_block *block;

	assert(dir == USB_XFER_IN && endpoint == 1 && lane < USB_ISO_BATCH_LANES);
	if (!iso_pending[lane]) {
		iso_pending[lane] = true;
		iso_submissions++;
		return (USB_ERR_PENDING_REQUESTS);
	}
	if (!iso_ready[lane])
		return (USB_ERR_PENDING_REQUESTS);
	for (i = 0; i < batch->count; i++) {
		block = &batch->packets[i].data[0];
		assert(block->blen == 4);
		memset(block->buf, lane == 0 ? 0x11 : 0x22, 4);
		block->bdone = 4;
		block->blen = 0;
		block->processed = 1;
		batch->results[i] = USB_ERR_NORMAL_COMPLETION;
	}
	iso_pending[lane] = iso_ready[lane] = false;
	return (USB_ERR_NORMAL_COMPLETION);
}

int
main(void)
{
	struct pci_devinst pi = {0};
	struct pci_xhci_softc sc = { .xsc_pi = &pi };
	struct pci_xhci_dev_emu dev = { .xsc = &sc };
	struct pci_xhci_dev_emu *slots[XHCI_MAX_SLOTS] = {0};
	struct usb_devemu emu = { .ue_data = receive };
	struct usb_data_xfer xfer;
	struct xhci_trb *ring = (void *)(ram + 0x2000);
	struct xhci_trb *events = (void *)(ram + 0x4000);
	struct xhci_dev_ctx *ctx = (void *)(ram + 0x1000);
	struct xhci_dcbaa *dcbaa = (void *)ram;
	struct pci_xhci_dev_ep *ep = &dev.eps[3];
	unsigned int i, packets = USB_ISO_BATCH_PACKETS + 1;
	uint32_t frame, before;

	reset_after_handoff();
	USB_DATA_XFER_INIT(&xfer);
	sc.slots = slots;
	slots[0] = &dev;
	dev.dev_ue = &emu;
	dev.dev_ctx = ctx;
	dev.hci.hci_address = 1;
	sc.opregs.dcbaa_p = dcbaa;
	dcbaa->dcba[1] = 0x1000;
	sc.rtsregs.erst_p = events;
	sc.rtsregs.er_size = 1;
	sc.rtsregs.event_pcs = 1;
	ep->ep_xfer = &xfer;
	ep->ep_tr = ring;
	ep->ep_ringaddr = 0x2000;
	ep->ep_ccs = 1;
	ctx->ctx_ep[3].qwEpCtx2 = 0x2001;
	ctx->ctx_ep[3].dwEpCtx0 = XHCI_ST_EPCTX_RUNNING;
	ring[0].qwTrb0 = 0x3000;
	ring[0].dwTrb2 = 4;
	ring[0].dwTrb3 = XHCI_TRB_3_TYPE_SET(XHCI_TRB_TYPE_NORMAL) |
	    XHCI_TRB_3_CYCLE_BIT | XHCI_TRB_3_IOC_BIT;

	pci_xhci_device_doorbell(&sc, 1, 3, 0);
	assert(submissions == 1 && xfer.ndata == 1 && !xfer.completed);
	assert(sc.rtsregs.er_events_cnt == 0);
	/* A full event ring delays completion, without resubmitting USB I/O. */
	sc.rtsregs.er_events_cnt = 1;
	pci_xhci_device_doorbell(&sc, 1, 3, 0);
	assert(submissions == 2 && xfer.ndata == 1 && xfer.completed);
	assert(ram[0x3000] == 0xa5 && ram[0x3003] == 0);
	sc.rtsregs.er_events_cnt = 0;
	pci_xhci_device_doorbell(&sc, 1, 3, 0);
	assert(submissions == 2 && xfer.ndata == 0);
	assert(XHCI_TRB_2_ERROR_GET(events[0].dwTrb2) == XHCI_TRB_ERROR_SHORT_PKT);
	assert(ep->ep_ringaddr == 0x2010);

	/* A guest buffer spanning beyond guest RAM must never reach the backend. */
	sc.rtsregs.er_events_cnt = 0;
	ring[1] = ring[0];
	ring[1].qwTrb0 = sizeof(ram) - 2;
	pci_xhci_device_doorbell(&sc, 1, 3, 0);
	assert(submissions == 2);
	assert(XHCI_TRB_2_ERROR_GET(events[0].dwTrb2) == XHCI_TRB_ERROR_TRB);
	assert(XHCI_EPCTX_0_EPSTATE_GET(ctx->ctx_ep[3].dwEpCtx0) ==
	    XHCI_ST_EPCTX_HALTED);

	/* Two native batches may complete out of order. The guest ring may not. */
	emu.ue_iso = receive_iso;
	ctx->ctx_ep[3].dwEpCtx1 = XHCI_EPCTX_1_EPTYPE_SET(5);
	ctx->ctx_ep[3].dwEpCtx0 = XHCI_ST_EPCTX_RUNNING;
	ctx->ctx_ep[3].qwEpCtx2 = 0x2001;
	ep->ep_ringaddr = 0x2000;
	ep->ep_ccs = 1;
	ep->ep_tr = ring;
	sc.rtsregs.er_events_cnt = sc.rtsregs.er_enq_idx = 0;
	sc.rtsregs.event_pcs = 1;
	sc.rtsregs.er_size = 64;
	for (i = 0; i < packets; i++) {
		ring[i].qwTrb0 = 0x5000 + i * 4;
		ring[i].dwTrb2 = 4;
		ring[i].dwTrb3 = XHCI_TRB_3_TYPE_SET(XHCI_TRB_TYPE_ISOCH) |
		    XHCI_TRB_3_CYCLE_BIT | XHCI_TRB_3_IOC_BIT | XHCI_TRB_3_ISO_SIA_BIT;
	}
	pci_xhci_device_doorbell(&sc, 1, 3, 0);
	assert(iso_submissions == 2 && ep->ep_iso->count == 2 && ep->ep_ringaddr == 0x2000);
	iso_ready[1] = true;
	pci_xhci_device_doorbell(&sc, 1, 3, 0);
	assert(sc.rtsregs.er_events_cnt == 0 && iso_submissions == 2);
	iso_ready[0] = true;
	sc.rtsregs.er_events_cnt = sc.rtsregs.er_size;
	pci_xhci_device_doorbell(&sc, 1, 3, 0);
	assert(ep->ep_iso->batches[0].completed && iso_submissions == 2);
	sc.rtsregs.er_events_cnt = 0;
	pci_xhci_device_doorbell(&sc, 1, 3, 0);
	assert(iso_submissions == 2 && ep->ep_iso->count == 0 &&
	    sc.rtsregs.er_events_cnt == packets && ep->ep_ringaddr == 0x2000 + packets * 16);
	for (i = 0; i < packets; i++) {
		assert(events[i].qwTrb0 == 0x2000 + i * 16);
		assert(XHCI_TRB_2_ERROR_GET(events[i].dwTrb2) == XHCI_TRB_ERROR_SUCCESS);
		assert(ram[0x5000 + i * 4] == (i < USB_ISO_BATCH_PACKETS ? 0x11 : 0x22));
	}

	/* A missed interval is reported without halting the stream. */
	sc.opregs.usbcmd = XHCI_CMD_RS;
	sc.rtsregs.mfindex_start = pci_xhci_now_ns() - 2000000;
	sc.rtsregs.mfindex = 0;
	before = pci_xhci_mfindex(&sc);
	assert(before >= 16);
	frame = ((before >> 3) - 1) & 0x7ff;
	ring[packets] = ring[0];
	ring[packets].dwTrb3 &= ~XHCI_TRB_3_ISO_SIA_BIT;
	ring[packets].dwTrb3 |= XHCI_TRB_3_FRID_SET(frame);
	pci_xhci_device_doorbell(&sc, 1, 3, 0);
	assert(iso_submissions == 2 && sc.rtsregs.er_events_cnt == packets + 1);
	assert(XHCI_TRB_2_ERROR_GET(events[packets].dwTrb2) == XHCI_TRB_ERROR_MISSED_SERVICE);
	assert(XHCI_EPCTX_0_EPSTATE_GET(ctx->ctx_ep[3].dwEpCtx0) == XHCI_ST_EPCTX_RUNNING);
	pci_xhci_usbcmd_write(&sc, 0);
	assert(pci_xhci_mfindex(&sc) == sc.rtsregs.mfindex);
	free(ep->ep_iso);
	pthread_mutex_destroy(&xfer.mtx);
	puts("xHCI asynchronous TDs, ordered isochronous lanes, frame clock and event backpressure passed");
	return (0);
}
