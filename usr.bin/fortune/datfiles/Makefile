# The base system does not ship a fortune database. Ports may still install
# databases under /usr/local/share/games/fortune.
DB=

.if !empty(DB)
BLDS=	${DB:S/$/.dat/}
FILES=	${DB} ${BLDS}
CLEANFILES+=${BLDS}
.endif

FILESDIR=	${SHAREDIR}/games/fortune

.if !empty(DB)
.for f in ${DB}
$f.dat: $f
	PATH=$$PATH:/usr/bin:${FORTUNE_OBJ}/strfile \
	    strfile -Cs ${.ALLSRC} ${.TARGET}
.endfor
.endif

.include <bsd.prog.mk>
