PACKAGE=	tests

.include <src.opts.mk>

ATF_TESTS_SH+=	bhyve_test

PLAIN_TESTS_C+=	virtio_pci_test block_if_test mevent_test netmap_tx_test ivshmem_test
PLAIN_TESTS_C+=	snapshot_precopy_test
SRCS.snapshot_precopy_test=	snapshot_precopy_test.c snapshot_precopy.c
PLAIN_TESTS_C+=	xhci_transfer_test
PLAIN_TESTS_C+=	usb_tablet_test
CFLAGS.usb_tablet_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys
LIBADD.usb_tablet_test=	pthread
PLAIN_TESTS_C+=	virtio_gpu_test
PLAIN_TESTS_C+=	virtio_balloon_test
CFLAGS.virtio_balloon_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys \
	-ffunction-sections -fdata-sections
LDFLAGS.virtio_balloon_test=	-Wl,--gc-sections
SRCS.virtio_gpu_test=	virtio_gpu_test.c iov.c gpu_renderer_client.c
CFLAGS.virtio_gpu_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys \
	-I${SRCTOP}/share/examples/bhyve -ffunction-sections -fdata-sections
LDFLAGS.virtio_gpu_test=	-Wl,--gc-sections
LIBADD.virtio_gpu_test=	pthread util vmmapi
SRCS.xhci_transfer_test=	xhci_transfer_test.c usb_emul.c
CFLAGS.xhci_transfer_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys \
	-I${SRCTOP}/sys/dev/usb/controller -ffunction-sections -fdata-sections
LDFLAGS.xhci_transfer_test=	-Wl,--gc-sections
LIBADD.xhci_transfer_test=	pthread
SRCS.netmap_tx_test=	netmap_tx_test.c iov.c
LIBADD.netmap_tx_test=	pthread
CFLAGS.netmap_tx_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys
SRCS.ivshmem_test=	ivshmem_test.c display_mem.c
CFLAGS.ivshmem_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys
LIBADD.ivshmem_test=	util
.if ${MK_USB} != "no"
PLAIN_TESTS_C+=	usb_host_test
SRCS.usb_host_test=	usb_host_test.c usb_emul.c
CFLAGS.usb_host_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys
LIBADD.usb_host_test=	usb pthread nv
.endif
.if ${MACHINE_CPUARCH} == "amd64"
PLAIN_TESTS_C+=	rfb_test
CFLAGS.rfb_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys \
	-DWITHOUT_CAPSICUM
LIBADD.rfb_test=	pthread z
.endif
.PATH: ${SRCTOP}/usr.sbin/bhyve ${SRCTOP}/sys/net
SRCS.virtio_pci_test=	virtio_pci_test.c virtio.c virtio_pci.c iov.c toeplitz.c
CFLAGS.virtio_pci_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys \
	-DWITHOUT_CAPSICUM
LIBADD.virtio_pci_test=	pthread md nv
CFLAGS.block_if_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys \
	-DWITHOUT_CAPSICUM
LIBADD.block_if_test=	pthread
CFLAGS.mevent_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys \
	-DWITHOUT_CAPSICUM
LIBADD.mevent_test=	pthread
PLAIN_TESTS_C+=	uart_backend_test
CFLAGS.uart_backend_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys \
	-DWITHOUT_CAPSICUM
LIBADD.uart_backend_test=	pthread

# The test compiles the same sources and headers as bhyve.
NO_WTHREAD_SAFETY=
NO_WCAST_ALIGN=

.include <bsd.test.mk>
