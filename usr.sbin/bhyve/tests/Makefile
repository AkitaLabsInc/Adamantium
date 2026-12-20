PACKAGE=	tests

ATF_TESTS_SH+=	bhyve_test

PLAIN_TESTS_C+=	virtio_pci_test block_if_test
.PATH: ${SRCTOP}/usr.sbin/bhyve
SRCS.virtio_pci_test=	virtio_pci_test.c virtio.c virtio_pci.c iov.c
CFLAGS.virtio_pci_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys \
	-DWITHOUT_CAPSICUM
LIBADD.virtio_pci_test=	pthread md
CFLAGS.block_if_test=	-I${SRCTOP}/usr.sbin/bhyve -I${SRCTOP}/sys \
	-DWITHOUT_CAPSICUM
LIBADD.block_if_test=	pthread

# The test compiles the same sources and headers as bhyve.
NO_WTHREAD_SAFETY=
NO_WCAST_ALIGN=

.include <bsd.test.mk>
