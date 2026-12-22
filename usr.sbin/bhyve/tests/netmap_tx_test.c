/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/ioctl.h>
#include <poll.h>
#include <unistd.h>
#undef NDEBUG
#include <assert.h>

static int test_ioctl(int, unsigned long, ...);
#define ioctl test_ioctl
#include "../net_backend_netmap.c"
#undef ioctl

int raw_stdio;
static struct netmap_ring *test_ring;
static int syncs;
static bool reclaim;

static int
test_ioctl(int fd __unused, unsigned long command, ...)
{
	assert(command == NIOCTXSYNC);
	syncs++;
	if (reclaim)
		test_ring->tail = (test_ring->head + test_ring->num_slots - 1) %
		    test_ring->num_slots;
	return (0);
}

struct mevent *
mevent_add_disabled(int fd __unused, enum ev_type type __unused,
    void (*cb)(int, enum ev_type, void *) __unused, void *arg __unused)
{
	return (NULL);
}

int
mevent_delete(struct mevent *evp __unused)
{
	return (0);
}

int
mevent_enable(struct mevent *evp __unused)
{
	return (0);
}

int
mevent_disable(struct mevent *evp __unused)
{
	return (0);
}

struct receiver {
	struct net_backend *be;
	pthread_mutex_t lock;
	int ack;
};

static void
receive_byte(int fd, enum ev_type type, void *arg)
{
	struct receiver *rx = arg;
	char byte;

	pthread_mutex_lock(&rx->lock);
	assert(type == EVF_READ && fd == rx->be->fd);
	assert(read(fd, &byte, 1) == 1);
	/* Park this descriptor as the frontend does on exhausted RX buffers. */
	netmap_recv_disable(rx->be);
	pthread_mutex_unlock(&rx->lock);
	assert(write(rx->ack, &byte, 1) == 1);
}

static void
test_rx_worker(void)
{
	struct net_backend *be;
	struct netmap_priv *priv;
	struct receiver rx;
	struct pollfd done;
	int input[2], ack[2];
	char byte;

	assert(pipe(input) == 0 && pipe(ack) == 0);
	be = calloc(1, sizeof(*be) + sizeof(*priv));
	assert(be != NULL);
	be->fd = input[0];
	priv = NET_BE_PRIV(be);
	priv->cb = receive_byte;
	priv->cb_param = &rx;
	rx.be = be;
	rx.ack = ack[1];
	assert(pthread_mutex_init(&rx.lock, NULL) == 0);
	assert(netmap_rx_start(be) == 0);
	done = (struct pollfd){ .fd = ack[0], .events = POLLIN };
	assert(write(input[1], "ab", 2) == 2);
	for (int i = 0; i < 2; i++) {
		assert(poll(&done, 1, 20) == 0);
		pthread_mutex_lock(&rx.lock);
		netmap_recv_enable(be);
		pthread_mutex_unlock(&rx.lock);
		assert(poll(&done, 1, 3000) == 1);
		assert(read(ack[0], &byte, 1) == 1 && byte == 'a' + i);
	}
	netmap_cleanup(be);
	pthread_mutex_destroy(&rx.lock);
	free(be);
	for (int i = 0; i < 2; i++) {
		close(input[i]);
		close(ack[i]);
	}
	puts("Netmap RX worker startup, backpressure, rearming and teardown passed");
}

int
main(void)
{
	const unsigned int slots = 8, bufsize = 2048;
	size_t ring_size = sizeof(struct netmap_ring) + slots * sizeof(struct netmap_slot);
	struct netmap_ring layout = {
		.buf_ofs = ring_size, .num_slots = slots, .nr_buf_size = bufsize,
		.tail = slots - 1,
	};
	struct net_backend *be;
	struct netmap_priv *priv;
	uint8_t packet[3000];
	uint8_t prefix[2500];
	struct iovec iov[2];
	uint32_t head;

	test_rx_worker();
	test_ring = aligned_alloc(NM_CACHE_ALIGN,
	    roundup2(ring_size + slots * bufsize, NM_CACHE_ALIGN));
	assert(test_ring != NULL);
	memcpy(test_ring, &layout, sizeof(layout));
	for (unsigned int i = 0; i < slots; i++)
		test_ring->slot[i].buf_idx = i;
	be = calloc(1, sizeof(*be) + sizeof(struct netmap_priv));
	assert(be != NULL);
	priv = NET_BE_PRIV(be);
	priv->tx = test_ring;
	reclaim = true;

	for (unsigned int i = 0; i < sizeof(packet); i++)
		packet[i] = (uint8_t)i;
	iov[0] = (struct iovec){ .iov_base = packet, .iov_len = 1000 };
	iov[1] = (struct iovec){ .iov_base = packet + 1000, .iov_len = 2000 };
	assert(netmap_send_deferred(be, iov, 2) == sizeof(packet));
	assert(syncs == 0 && test_ring->head == 2);
	assert(test_ring->slot[0].len == bufsize);
	assert(test_ring->slot[0].flags == NS_MOREFRAG);
	assert(test_ring->slot[1].len == sizeof(packet) - bufsize);
	assert(test_ring->slot[1].flags == 0);
	assert(memcmp(NETMAP_BUF(test_ring, 0), packet, bufsize) == 0);
	assert(memcmp(NETMAP_BUF(test_ring, 1), packet + bufsize,
	    sizeof(packet) - bufsize) == 0);
	/* Inspect across a fragment boundary without changing queue indexes. */
	priv->rx = test_ring;
	test_ring->head = 0;
	test_ring->tail = 2;
	assert(netmap_peek_prefix(be, prefix, sizeof(prefix)) == sizeof(prefix));
	assert(memcmp(packet, prefix, sizeof(prefix)) == 0 && test_ring->head == 0);
	test_ring->head = test_ring->cur = 2;
	test_ring->tail = slots - 1;

	assert(netmap_send_deferred(be, iov, 2) == sizeof(packet));
	assert(syncs == 0 && test_ring->head == 4);
	assert(netmap_tx_flush(be) == 0 && syncs == 1);
	assert(netmap_tx_flush(be) == 0 && syncs == 1);

	/* Reclaim slots before dropping a packet that spans several slots. */
	test_ring->tail = 5;
	assert(netmap_send_deferred(be, iov, 2) == sizeof(packet));
	assert(syncs == 2 && test_ring->head == 6);
	assert(netmap_tx_flush(be) == 0 && syncs == 3);

	/* No space even after sync: preserve the head and publish no fragment. */
	reclaim = false;
	head = test_ring->head;
	test_ring->tail = head;
	assert(netmap_send_deferred(be, iov, 2) == -1 && errno == ENOBUFS);
	assert(syncs == 4 && test_ring->head == head);

	reclaim = true;
	assert(netmap_send(be, iov, 2) == sizeof(packet));
	assert(syncs == 6 && !priv->tx_pending);
	free(be);
	free(test_ring);
	puts("Netmap deferred TX, fragment boundaries and ring exhaustion passed");
	return (0);
}
