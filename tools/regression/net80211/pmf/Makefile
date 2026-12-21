.PATH: ${SRCTOP}/sys/net80211 ${SRCTOP}/sys/crypto/rijndael ${SRCTOP}/sys/opencrypto

PROG= pmf_test
SRCS= pmf_test.c ieee80211_pmf.c ieee80211_pmf_rsn.c rijndael-alg-fst.c rijndael-api.c gmac.c gfmult.c
CFLAGS+= -DWANT_NET80211 -I${SRCTOP}/sys
MAN=

.include <bsd.prog.mk>
