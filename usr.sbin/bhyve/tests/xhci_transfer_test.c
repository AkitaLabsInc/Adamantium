/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#undef NDEBUG
#include <assert.h>
#include "../pci_xhci.c"

static _Alignas(4096) uint8_t ram[65536];
static int submissions;
int raw_stdio;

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
	pthread_mutex_destroy(&xfer.mtx);
	puts("xHCI asynchronous transfer, event ring backpressure and DMA bounds passed");
	return (0);
}
