/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Short-lived Linux executable for the AppImage launch timings.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/utsname.h>

int
main(void)
{
	struct utsname u;

	if (uname(&u) || strcmp(u.sysname, "Linux"))
		return (2);
	if (!getenv("APPIMAGE") || !getenv("APPDIR") || !getenv("OWD"))
		return (3);
	puts("ADAMANTIUM_LINUX_ABI_APPIMAGE_OK");
	return (0);
}
