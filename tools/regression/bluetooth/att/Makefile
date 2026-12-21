.PATH: ${SRCTOP}/usr.sbin/bluetooth/btgatt
PROG=	att_test
SRCS=	att_test.c smp.c gatt_server.c
MAN=
CFLAGS+= -I${SRCTOP}/usr.sbin/bluetooth/btgatt
LIBADD=	bluetooth crypto

.include <bsd.prog.mk>
