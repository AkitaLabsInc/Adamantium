/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/param.h>
#include <sys/stat.h>

#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <stdio.h>
#include <unistd.h>
#include <vmmapi.h>

#include "display_mem.h"

int
display_mem_viewer_access(struct vmctx *ctx, const char *segment)
{
	char path[MAXPATHLEN];
	struct group *group;
	struct stat st;
	int fd, error;

	/*
	 * An administrator can explicitly expose this region to a local
	 * desktop viewer. Grant wheel read access only to this device;
	 * other VM memory and guest-agent endpoints retain their modes.
	 */
	if (geteuid() != 0) {
		errno = EPERM;
		return (-1);
	}
	group = getgrnam("wheel");
	if (group == NULL) {
		errno = ENOENT;
		return (-1);
	}
	if (snprintf(path, sizeof(path), "/dev/vmm.io/%s.%s",
	    vm_get_name(ctx), segment) >= (int)sizeof(path)) {
		errno = ENAMETOOLONG;
		return (-1);
	}
	fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd == -1)
		return (-1);
	error = fstat(fd, &st);
	if (error == 0 && (!S_ISCHR(st.st_mode) || st.st_uid != 0)) {
		errno = EPERM;
		error = -1;
	}
	if (error == 0)
		error = fchown(fd, 0, group->gr_gid);
	if (error == 0)
		error = fchmod(fd, 0640);
	if (error != 0) {
		int saved = errno;

		(void)close(fd);
		errno = saved;
	} else
		error = close(fd);
	return (error);
}
