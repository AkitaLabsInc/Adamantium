PACKAGE=	bluetooth
PROG=		btiso
MAN=		btiso.8

LC3DIR=	${SRCTOP}/contrib/liblc3
.PATH:	${LC3DIR}/src
SRCS=	btiso.c attdet.c bits.c bwdet.c energy.c lc3.c ltpf.c mdct.c \
	plc.c sns.c spec.c tables.c tns.c
CFLAGS+= -I${LC3DIR}/include -DLC3_PLUS=0 -DLC3_PLUS_HR=0
# Keep the imported sources intact and apply their upstream math policy.
.for src in ${SRCS:Nbtiso.c}
CFLAGS.${src}+= -ffast-math
.endfor
CFLAGS.bits.c+= -Wno-error=shadow
CFLAGS.lc3.c+= -Wno-error=missing-prototypes -Wno-error=cast-qual
LIBADD=	netgraph m

.include <bsd.prog.mk>
