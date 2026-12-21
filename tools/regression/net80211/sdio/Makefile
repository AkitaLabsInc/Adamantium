.PATH:	${SRCTOP}/sys/dev/sdio

KMOD=	sdio_test
SRCS=	sdio_test.c sdio_if.h ${LINUXKPI_GENSRCS}
CFLAGS+= ${LINUXKPI_INCLUDES}

.include <bsd.kmod.mk>
