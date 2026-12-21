.PATH: ${.CURDIR}/../../dev/sdio

KMOD=	sdio
SRCS=	sdiob.c sdio_subr.c sdio_morse.c
SRCS+=	sdio_if.c
SRCS+=	device_if.h bus_if.h sdio_if.h opt_cam.h
EXPORT_SYMS=	YES

.include <bsd.kmod.mk>
