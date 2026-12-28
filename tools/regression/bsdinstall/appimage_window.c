/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Linux/X11 client for two launches from the Plasma Quick Launch picker.
 */
#include <X11/Xlib.h>
#include <X11/keysym.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/utsname.h>
#include <unistd.h>

int
main(void)
{
	struct utsname u;
	Display *display;
	Window window;
	XEvent event;
	int screen, mapped = 0;

	if (getuid() == 0 || uname(&u) || strcmp(u.sysname, "Linux") ||
	    !getenv("APPIMAGE") || !getenv("APPDIR"))
		return (1);
	display = XOpenDisplay(NULL);
	if (!display) {
		fprintf(stderr, "Could not open Linux X11 display\n");
		return (1);
	}
	screen = DefaultScreen(display);
	window = XCreateSimpleWindow(display, RootWindow(display, screen),
	    0, 0, 480, 256, 0, 0, 0x176b83);
	XStoreName(display, window, "Adamantium Linux app test");
	XSelectInput(display, window, ExposureMask | KeyPressMask);
	XMapWindow(display, window);
	alarm(45);
	for (;;) {
		XNextEvent(display, &event);
		if (event.type == Expose && !mapped) {
			mapped = 1;
			puts("APPIMAGE_WINDOW_SHOWN");
			fflush(stdout);
		}
		if (event.type == KeyPress && mapped &&
		    XLookupKeysym(&event.xkey, 0) == XK_b)
			break;
	}
	XDestroyWindow(display, window);
	XCloseDisplay(display);
	puts("APPIMAGE_WINDOW_INPUT");
	return (0);
}
