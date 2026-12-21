SRCS+=	amd64_tramp.S \
	start.S \
	elf64_freebsd.c \
	hibernate_resume.c \
	hibernate_tramp.S \
	trap.c \
	multiboot2.c \
	exc.S

.PATH:	${BOOTSRC}/i386/libi386
SRCS+=	nullconsole.c \
	comconsole.c \
	spinconsole.c

CFLAGS+=	-fPIC
LDFLAGS+=	-Wl,-znocombreloc
