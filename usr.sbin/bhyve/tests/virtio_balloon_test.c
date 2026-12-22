/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#undef NDEBUG
#include <assert.h>
#include "../pci_virtio_balloon.c"

static _Alignas(BALLOON_PAGESIZE) uint8_t guest[8 * BALLOON_PAGESIZE];
static unsigned int discard_calls;
static size_t discarded;
static uint64_t reported_actual;

int
vm_balloon_ctl(struct vmctx *ctx __unused, struct vm_balloon_state *state)
{
	assert(state->operation == VM_BALLOON_SET_ACTUAL);
	reported_actual = state->actual;
	return (0);
}

void *
vm_map_gpa(struct vmctx *ctx __unused, vm_paddr_t gpa, size_t len)
{
	if (gpa >= sizeof(guest) || len > sizeof(guest) - gpa)
		return (NULL);
	return (guest + gpa);
}

vm_paddr_t
vm_rev_map_gpa(struct vmctx *ctx __unused, void *address)
{
	uintptr_t gpa = (uintptr_t)address - (uintptr_t)guest;

	return (gpa < sizeof(guest) ? gpa : (vm_paddr_t)-1);
}

int
vm_reclaim_memory(struct vmctx *ctx __unused, vm_paddr_t gpa, size_t len,
    size_t *bytes __unused, size_t *resident __unused)
{
	void *ram = vm_map_gpa(NULL, gpa, len);

	if (ram == NULL)
		return (-1);
	assert((gpa & (BALLOON_PAGESIZE - 1)) == 0);
	assert((len & (BALLOON_PAGESIZE - 1)) == 0);
	memset(ram, 0, len);
	discard_calls++;
	discarded += len;
	return (0);
}

static void
test_stats(void)
{
	struct vm_balloon_stats stats;
	struct vi_req req = { .readable = 2 };
	uint8_t fields[7 * BALLOON_STAT_SIZE];
	const uint16_t tags[] = { 6, 5, 4, 1, 10, 11, 65535 };
	struct iovec iov[2];

	for (unsigned int i = 0; i < nitems(tags); i++) {
		le16enc(fields + i * BALLOON_STAT_SIZE, tags[i]);
		le64enc(fields + i * BALLOON_STAT_SIZE + 2, (1ULL << 36) + i);
	}
	for (unsigned int split = 1; split < sizeof(fields); split++) {
		iov[0] = (struct iovec){ .iov_base = fields, .iov_len = split };
		iov[1] = (struct iovec){ .iov_base = fields + split,
		    .iov_len = sizeof(fields) - split };
		assert(balloon_parse_stats(iov, &req, &stats));
		assert(stats.available == (1ULL << 36) && stats.total == stats.available + 1 &&
		    stats.free_bytes == stats.available + 2 && stats.swap_out == stats.available + 3 &&
		    stats.oom_kills == stats.available + 4 && stats.alloc_stalls == stats.available + 5);
	}
	le16enc(fields + 6 * BALLOON_STAT_SIZE, 6);
	assert(!balloon_parse_stats(iov, &req, &stats));
	req.readable = 1;
	assert(!balloon_parse_stats(iov, &req, &stats));
	iov[0].iov_len = BALLOON_STAT_SIZE;
	assert(balloon_parse_stats(iov, &req, &stats) && stats.oom_kills == UINT64_MAX);
	req.writable = 1;
	assert(!balloon_parse_stats(iov, &req, &stats));
	req.writable = 0;
	iov[0].iov_len = SIZE_MAX;
	assert(!balloon_parse_stats(iov, &req, &stats));
	puts("VirtIO balloon split statistics, bounds, absent and duplicate tags passed");
}

int
main(void)
{
	struct pci_devinst pi = {0};
	struct pci_balloon_softc sc = { .vs.vs_pi = &pi };
	struct vi_req req = { .readable = 2 };
	struct iovec iov[2];
	uint32_t pfns[3] = { htole32(0), htole32(1), htole32(4) };
	uint32_t value;

	test_stats();
	/* The first inflated page contains the request itself. The complete
	 * fragmented PFN list must be captured before any page is discarded. */
	memset(guest, 0x5a, sizeof(guest));
	memcpy(guest, pfns, sizeof(pfns));
	iov[0] = (struct iovec){ .iov_base = guest, .iov_len = 3 };
	iov[1] = (struct iovec){ .iov_base = guest + 3, .iov_len = sizeof(pfns) - 3 };
	assert(balloon_pfns(&sc, iov, &req, true));
	assert(discard_calls == 2 && discarded == 3 * BALLOON_PAGESIZE);
	assert(guest[0] == 0 && guest[BALLOON_PAGESIZE] == 0 &&
	    guest[4 * BALLOON_PAGESIZE] == 0 && guest[2 * BALLOON_PAGESIZE] == 0x5a);
	memcpy(guest, pfns, sizeof(pfns));
	assert(balloon_pfns(&sc, iov, &req, false) && discard_calls == 2);
	iov[1].iov_len--;
	assert(!balloon_pfns(&sc, iov, &req, true) && discard_calls == 2);

	req.readable = 0;
	req.writable = 2;
	sc.vs.vs_negotiated_caps = BALLOON_F_REPORTING | BALLOON_F_PAGE_POISON;
	iov[0] = (struct iovec){ .iov_base = guest + 2 * BALLOON_PAGESIZE,
	    .iov_len = BALLOON_PAGESIZE };
	iov[1] = (struct iovec){ .iov_base = guest + 5 * BALLOON_PAGESIZE,
	    .iov_len = 2 * BALLOON_PAGESIZE };
	/* Do not discard valid pages in a partially malformed report. */
	iov[1].iov_len--;
	assert(!balloon_report(&sc, iov, &req) && discard_calls == 2);
	iov[1].iov_len++;
	assert(balloon_cfgwrite(&sc, 12, 4, 0xaaaaaaaa) == 0);
	assert(balloon_report(&sc, iov, &req) && discard_calls == 2);
	assert(balloon_cfgwrite(&sc, 12, 4, 0) == 0);
	assert(balloon_report(&sc, iov, &req) && discard_calls == 4);
	assert(discarded == 6 * BALLOON_PAGESIZE && guest[2 * BALLOON_PAGESIZE] == 0);
	assert(balloon_cfgwrite(&sc, 0, 4, 1) != 0);
	assert(balloon_cfgwrite(&sc, 4, 4, htole32(8)) == 0);
	assert(reported_actual == 8 * BALLOON_PAGESIZE);
	assert(balloon_cfgread(&sc, 4, 4, &value) == 0 && le32toh(value) == 8);
	puts("VirtIO balloon PFN coalescing, report bounds, poison and configuration passed");
	return (0);
}
