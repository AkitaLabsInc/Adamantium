# SPDX-License-Identifier: BSD-2-Clause

.PATH: ${SRCTOP}/usr.sbin/bluetooth/iwmbtfw
PROG=	iwmbtfw_test
SRCS=	iwmbtfw_test.c iwmbt_fw.c iwmbt_hw.c
MAN=
CFLAGS+= -I${SRCTOP}/usr.sbin/bluetooth/iwmbtfw
LIBADD=	usb

.include <bsd.prog.mk>
