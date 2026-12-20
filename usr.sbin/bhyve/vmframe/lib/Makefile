# SPDX-License-Identifier: BSD-2-Clause

PACKAGE=	bhyve
SHLIB_NAME=	vmframe.so
SHLIBDIR=	${LIBDIR}
LIBDIR=	${LIBEXECDIR}
SRCS=	vmframe.c
CFLAGS+=	-DVMFRAME_LIBRARY
.PATH:	${SRCTOP}/share/examples/bhyve

.include <bsd.lib.mk>
