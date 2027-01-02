/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#ifndef _SNAPSHOT_PRECOPY_H_
#define	_SNAPSHOT_PRECOPY_H_

#include <sys/types.h>
#include <stdbool.h>
#include <stdint.h>

/* One byte per full chunk, or NULL for normal reads. Caller frees the map. */
uint8_t *snapshot_holes(int fd, size_t offset, size_t len, size_t chunk);

/* True only if the entire guest range will read back as zero. */
typedef bool (*snapshot_reclaim_t)(void *arg, uint64_t gpa, size_t len);
/* On failure the caller overwrites the entire range via the mapping. */
typedef bool (*snapshot_store_t)(void *arg, uint64_t gpa, const void *src,
    size_t len);
void snapshot_restore_chunk(void *dst, const void *src, size_t len, uint64_t gpa,
    snapshot_reclaim_t reclaim, snapshot_store_t store, void *arg);

int snapshot_precopy(int fd, const void *low, size_t lowlen, const void *high,
    size_t highlen, bool final, size_t *written);

/*
 * Query at most 16 MiB per call. Set one bit per 4 KiB page, low bit first,
 * in a zeroed bitmap. Return an errno on failure. Refresh reports the
 * bytes marked as candidates and the bytes actually written to the seed.
 * Hints are advisory only.
 * The paused snapshot_precopy(..., true, ...) pass is still mandatory.
 */
typedef int (*snapshot_precopy_query_t)(void *arg, uint64_t gpa, size_t len,
    uint8_t *bits);
int snapshot_precopy_refresh(int fd, const void *low, size_t lowlen,
    const void *high, size_t highlen, uint64_t highbase,
    snapshot_precopy_query_t query, void *arg, size_t *candidates,
    size_t *written);

#endif
