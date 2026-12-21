# SPDX-License-Identifier: BSD-2-Clause

PROG= bhyve-virgl-renderer
PACKAGE= bhyve
BINDIR= /usr/libexec
MAN=

.PATH: ${SRCTOP}/share/examples/bhyve
SRCS= renderer.c scanout_egl.c vmframe.c
CFLAGS+= -I${.CURDIR}/.. -I${SRCTOP}/sys -I${SRCTOP}/share/examples/bhyve
CFLAGS.vmframe.c+= -DVMFRAME_LIBRARY

.include <bsd.prog.mk>
