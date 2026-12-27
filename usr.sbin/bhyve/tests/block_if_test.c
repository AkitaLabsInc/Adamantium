/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/param.h>
#include <pthread.h>

#undef NDEBUG
#include <assert.h>

/* Exercise the real scheduler without worker threads or a physical disk. */
static int
unused_broadcast(pthread_cond_t *cond __unused)
{
	return (0);
}
#define pthread_cond_broadcast unused_broadcast
#include "../block_if.c"
#undef pthread_cond_broadcast

int raw_stdio;

const char *
get_config_value_node(const nvlist_t *nvl __unused, const char *name __unused)
{
	return (NULL);
}

bool
get_config_bool_node_default(const nvlist_t *nvl __unused,
    const char *name __unused, bool def)
{
	return (def);
}

void
set_config_value_node(nvlist_t *nvl __unused, const char *key __unused,
    const char *value __unused)
{
}

int
pci_parse_legacy_config(nvlist_t *nvl __unused, const char *opts __unused)
{
	return (0);
}

int
pci_emul_add_boot_device(struct pci_devinst *const pi __unused,
    const int index __unused)
{
	return (0);
}

struct mevent *
mevent_add(int fd __unused, enum ev_type type __unused,
    void (*func)(int, enum ev_type, void *) __unused, void *arg __unused)
{
	return (NULL);
}

struct mevent *
mevent_add_flags(int fd __unused, enum ev_type type __unused, int flags __unused,
    void (*func)(int, enum ev_type, void *) __unused, void *arg __unused)
{
	return (NULL);
}

int
mevent_delete(struct mevent *evp __unused)
{
	return (0);
}

int
mevent_delete_sync(struct mevent *evp __unused)
{
	return (0);
}

static struct blockif_ctxt *
fixture(bool sequential)
{
	struct blockif_ctxt *bc;
	int i;

	bc = calloc(1, sizeof(*bc) + 8 * sizeof(bc->bc_reqs[0]));
	assert(bc != NULL);
	bc->bc_sequential = sequential;
	TAILQ_INIT(&bc->bc_freeq);
	TAILQ_INIT(&bc->bc_pendq);
	TAILQ_INIT(&bc->bc_busyq);
	for (i = 0; i < 8; i++) {
		bc->bc_reqs[i].be_status = BST_FREE;
		TAILQ_INSERT_TAIL(&bc->bc_freeq, &bc->bc_reqs[i], be_link);
	}
	return (bc);
}

static struct blockif_elem *
dequeue(struct blockif_ctxt *bc, struct blockif_req *expected)
{
	struct blockif_elem *be = NULL;

	if (expected == NULL) {
		assert(blockif_dequeue(bc, NULL, &be) == 0);
		return (NULL);
	}
	assert(blockif_dequeue(bc, NULL, &be) == 1);
	assert(be->be_req == expected);
	return (be);
}

static void
test_flush_barrier(void)
{
	struct blockif_ctxt *bc = fixture(false);
	struct blockif_req a = { .br_offset = 0, .br_resid = 512 };
	struct blockif_req b = { .br_offset = 512, .br_resid = 512 };
	struct blockif_req flush = { 0 };
	struct blockif_req c = { .br_offset = 1024, .br_resid = 512 };
	struct blockif_elem *first, *second, *barrier;

	blockif_enqueue(bc, &a, BOP_WRITE);
	blockif_enqueue(bc, &b, BOP_WRITE);
	blockif_enqueue(bc, &flush, BOP_FLUSH);
	blockif_enqueue(bc, &c, BOP_READ);
	/* Different virtqueues may submit adjacent requests concurrently. */
	first = dequeue(bc, &a);
	second = dequeue(bc, &b);
	dequeue(bc, NULL);
	blockif_complete(bc, second);
	dequeue(bc, NULL);
	blockif_complete(bc, first);
	barrier = dequeue(bc, &flush);
	dequeue(bc, NULL);
	blockif_complete(bc, barrier);
	blockif_complete(bc, dequeue(bc, &c));
	assert(blockif_empty(bc));
	free(bc);
}

static void
test_sequential_dependencies(void)
{
	struct blockif_ctxt *bc = fixture(true);
	struct blockif_req a = { .br_offset = 0, .br_resid = 512 };
	struct blockif_req b = { .br_offset = 0, .br_resid = 512 };
	struct blockif_req c = { .br_offset = 512, .br_resid = 512 };
	struct blockif_req later = { .br_offset = 0, .br_resid = 512 };
	struct blockif_elem *first, *second, *last;

	/* Exercise sequence wraparound and multiple predecessor dependencies. */
	bc->bc_sequence = UINT64_MAX - 1;
	blockif_enqueue(bc, &a, BOP_READ);
	blockif_enqueue(bc, &b, BOP_READ);
	blockif_enqueue(bc, &c, BOP_READ);
	blockif_enqueue(bc, &later, BOP_READ);
	first = dequeue(bc, &a);
	second = dequeue(bc, &b);
	last = dequeue(bc, &later);
	/* A later request may complete first without unblocking the earlier one. */
	blockif_complete(bc, last);
	dequeue(bc, NULL);
	blockif_complete(bc, first);
	dequeue(bc, NULL);
	blockif_complete(bc, second);
	blockif_complete(bc, dequeue(bc, &c));
	assert(blockif_empty(bc));
	free(bc);
}

static void
test_cancel_pending_flush(void)
{
	struct blockif_ctxt *bc = fixture(false);
	struct blockif_req a = { .br_resid = 512 };
	struct blockif_req flush = { 0 };
	struct blockif_req b = { .br_offset = 512, .br_resid = 512 };
	struct blockif_elem *first;

	blockif_enqueue(bc, &a, BOP_WRITE);
	blockif_enqueue(bc, &flush, BOP_FLUSH);
	blockif_enqueue(bc, &b, BOP_WRITE);
	first = dequeue(bc, &a);
	dequeue(bc, NULL);
	blockif_complete(bc, TAILQ_FIRST(&bc->bc_pendq));
	blockif_complete(bc, dequeue(bc, &b));
	blockif_complete(bc, first);
	assert(blockif_empty(bc));
	free(bc);
}

static void
test_read_profile(void)
{
	struct blockif_ctxt *bc = fixture(false);
	struct blockif_req read = {
		.br_offset = (1 << BLOCK_CACHE_SHIFT) - 512,
		.br_resid = 1024,
	};
	struct blockif_elem *be;
	struct block_cache_entry *entry;
	uint64_t first, second;

	bc->bc_size = 4 << BLOCK_CACHE_SHIFT;
	bc->bc_cache = calloc(1, sizeof(*bc->bc_cache));
	assert(bc->bc_cache != NULL);
	blockif_enqueue(bc, &read, BOP_READ);
	be = dequeue(bc, &read);
	be->be_read_size = 1024;
	blockif_complete(bc, be);
	first = second = 0;
	for (unsigned int i = 0; i < BLOCK_CACHE_ENTRIES; i++) {
		entry = &bc->bc_cache->entries[i];
		if (le64toh(entry->hits) == 0)
			continue;
		assert(le64toh(entry->hits) == 1);
		if (le64toh(entry->chunk) == 0)
			first++;
		else if (le64toh(entry->chunk) == 1)
			second++;
		else
			assert(false);
	}
	assert(first == 1 && second == 1);
	blockif_cache_record(bc, bc->bc_size, 512);
	blockif_cache_record(bc, -1, 512);
	assert(le64toh(bc->bc_cache->entries[0].hits) == 1);
	free(bc->bc_cache);
	free(bc);
}

int
main(void)
{
	test_flush_barrier();
	test_sequential_dependencies();
	test_cancel_pending_flush();
	test_read_profile();
	puts("Block I/O scheduler and read profile tests passed");
	return (0);
}
