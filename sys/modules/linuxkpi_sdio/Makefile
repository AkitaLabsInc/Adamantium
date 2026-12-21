.PATH:	${SRCTOP}/sys/compat/linuxkpi/common/src

KMOD=	linuxkpi_sdio
SRCS=	linux_sdio.c ${LINUXKPI_GENSRCS}
CFLAGS+= ${LINUXKPI_INCLUDES}
EXPORT_SYMS=	YES

.include <bsd.kmod.mk>
