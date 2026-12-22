/* SPDX-License-Identifier: BSD-2-Clause */
/* Synthetic FreeBSD gamepad used only by the disposable bhyve fixture. */
#include <sys/ioctl.h>
#include <sys/stat.h>

#include <dev/evdev/input.h>
#include <dev/evdev/uinput.h>

#include <err.h>
#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>

int
main(void)
{
	struct uinput_setup pad = {
		.name = "bhyve-input-test",
		.id = { .bustype = BUS_VIRTUAL, .vendor = 0xfb5d,
		    .product = 0x0102, .version = 1 }
	};
	struct input_event events[] = {
		{ .type = EV_KEY, .code = BTN_SOUTH },
		{ .type = EV_SYN, .code = SYN_REPORT }
	};
	struct stat st;
	char name[64];
	int fd;

	if (stat("/root/workstation-iso-test", &st) != 0 || !S_ISREG(st.st_mode))
		errx(1, "expected disposable workstation");
	fd = open("/dev/uinput", O_RDWR | O_CLOEXEC);
	if (fd < 0)
		err(1, "uinput");
	if (ioctl(fd, UI_DEV_SETUP, &pad) == -1 ||
	    ioctl(fd, UI_SET_BSDUNIQ, "pad:01") == -1 ||
	    ioctl(fd, UI_SET_EVBIT, EV_KEY) == -1 ||
	    ioctl(fd, UI_SET_KEYBIT, BTN_SOUTH) == -1 ||
	    ioctl(fd, UI_DEV_CREATE) == -1 ||
	    ioctl(fd, UI_GET_SYSNAME(sizeof(name)), name) == -1)
		err(1, "create gamepad");
	printf("/dev/input/%s\n", name);
	fflush(stdout);
	for (;;) {
		events[0].value ^= 1;
		if (write(fd, events, sizeof(events)) != sizeof(events))
			err(1, "emit input");
		usleep(16000);
	}
}
