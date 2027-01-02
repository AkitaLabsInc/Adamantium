/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#ifndef _SNAPSHOT_PRECOPY_H_
#define	_SNAPSHOT_PRECOPY_H_

#include <sys/types.h>
#include <stdbool.h>

int snapshot_precopy(int fd, const void *low, size_t lowlen, const void *high,
    size_t highlen, bool final, size_t *written);

#endif
