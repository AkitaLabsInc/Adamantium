PROG=	le_test
MAN=
WARNS?=	2
CFLAGS+= -I${SRCTOP}/usr.sbin/bluetooth/hccontrol -I${SRCTOP}/sys -ffunction-sections -fdata-sections
LDFLAGS+= -Wl,--gc-sections
LIBADD=	bluetooth

.include <bsd.prog.mk>
