/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/types.h>
#include <sys/ioctl.h>
#include <sys/param.h>
#include <sys/uio.h>
#include <net/if.h>
#include <netinet/in.h>
#include <netinet/if_ether.h>

#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "../../../../sys/amd64/include/vmm_snapshot.h"

#ifdef __linux__
#define	__packed		__attribute__((packed))
#define	ARPOP_REVREQUEST	ARPOP_RREQUEST
#define	ETHER_IS_MULTICAST(a)	((a)[0] & 1)
#define	ETHER_IS_ZERO(a)	(memcmp((a), (uint8_t[6]){ 0 }, 6) == 0)
#define	ETHER_HDR_LEN		ETH_HLEN
#endif

#define	MAC	0x58, 0x9c, 0xfc, 0x01, 0x52, 0x03
static const uint8_t rarp[60] = {
	0xff, 0xff, 0xff, 0xff, 0xff, 0xff, MAC, 0x80, 0x35,
	0, 1, 8, 0, 6, 4, 0, 3, MAC, 0, 0, 0, 0, MAC
};
static struct net_backend { const char *prefix; int fd; } tap = { "tap", -1 };
struct vtnet_backend { struct net_backend *be; size_t vhdrlen; };
static struct pci_vtnet_softc {
	struct { uint8_t mac[6]; } vsc_config;
	struct vtnet_backend backends[1];
	unsigned int nbackends;
	bool announce_on_resume, vsc_vs;
	bool rx_started, rx_held, rx_failed;
	pthread_mutex_t vsc_mtx;
} nic = {
	.vsc_config.mac = { MAC }, .backends = { { &tap, 0 } },
	.nbackends = 1, .vsc_mtx = PTHREAD_MUTEX_INITIALIZER,
};
static struct pci_devemu { const char *pe_emu; int pe_init; } dev =
    { "virtio-net", 1 };
static struct pci_devinst {
	const char *pi_name;
	struct pci_devemu *pi_d;
	void *pi_arg;
} pci = { "virtio-net@pci.0.4.0", &dev, &nic };

static unsigned int sent, before_ram;

static ssize_t
netbe_send(struct net_backend *be, const struct iovec *iov, int count)
{
	assert(be == &tap && count == 1 && iov->iov_len == sizeof(rarp));
	assert(memcmp(iov->iov_base, rarp, sizeof(rarp)) == 0);
	sent++;
	return (sizeof(rarp));
}

/* A one-element device array, with a record at a nonzero file offset. */
enum { UCL_ARRAY, UCL_INT, UCL_STRING };
typedef struct { int type; int64_t value; } ucl_object_t;
typedef const ucl_object_t *ucl_object_iter_t;
static ucl_object_t array = { UCL_ARRAY, 0 }, device;
static ucl_object_t start = { UCL_INT, 3 }, size = { UCL_INT, 17 };
static ucl_object_t hint = { UCL_INT, 11 };
static bool present = true, enabled, preserve;
static struct restore_state {
	const ucl_object_t *meta_root_obj;
	uint8_t kdata_map[20];
	size_t kdata_len, vmmem_len;
} state = { &array, { [14] = MAC }, 20, 4096 };

static const ucl_object_t *
ucl_object_lookup(const ucl_object_t *obj, const char *key)
{
	if (obj == &array && strcmp(key, "devices") == 0)
		return (&array);
	assert(obj == &device);
	if (strcmp(key, "device") == 0)
		return (&device);
	if (strcmp(key, "file_offset") == 0)
		return (&start);
	if (strcmp(key, "size") == 0)
		return (&size);
	assert(strcmp(key, "tap_mac_offset") == 0);
	return (present ? &hint : NULL);
}

struct vmctx;
#define	ucl_object_type(o)			((o)->type)
#define	ucl_object_iterate(a, it, exp)		(*(it) ? NULL : (*(it) = &device))
#define	ucl_object_toint_safe(o, out)		(*(out) = (o)->value, true)
#define	ucl_object_tostring_safe(o, out)	(*(out) = pci.pi_name, true)

static bool
get_config_bool_default(const char *key, bool def)
{
	assert(!def);
	if (strcmp(key, "migration.preserve_rx") == 0)
		return (preserve);
	assert(strcmp(key, "migration.early_announce") == 0);
	return (enabled);
}

/* One synthetic datagram at a time, with TAP's next-frame FIONREAD. */
static struct tap_priv queue;
static unsigned int first, queued, polls;
static bool deny_ioctl;
static uint8_t frame[65536] = { MAC };

static int
pending_frame(void)
{
	return (queued == 0 ? 0 : 60 + first);
}

static ssize_t
read_frame(void *dst, size_t len)
{
	size_t n = pending_frame();

	if (n == 0) {
		errno = EWOULDBLOCK;
		return (-1);
	}
	assert(n <= len);
	frame[n - 1] = first++;
	queued--;
	memcpy(dst, frame, n);
	return (n);
}

typedef int (*vm_snapshot_dev_cb)(struct vm_snapshot_meta *);
typedef void xo_handle_t;
static int
pci_snapshot(struct vm_snapshot_meta *m)
{
	assert(m->dev_data == &pci);
	return (0);
}

static bool pci_vtnet_rx(struct vtnet_backend *);
#define	BHYVE_SNAPSHOT		1
#define	NET_BE_PRIV(be)		(assert((be) == &tap), &queue)
#define	ioctl(fd, op, arg)	(assert((op) == FIONREAD), \
	deny_ioctl ? -1 : (*(arg) = pending_frame(), 0))
#define	read(fd, dst, len)	read_frame(dst, len)
#define	readv(fd, iov, cnt)	(errno = EWOULDBLOCK, -1)
#define	pci_vtnet_saved_mac_offset(pi)	1
#define	vm_snapshot_dev_write_data(fd, xop, key, m, off, mac)	\
	((void)(fd), (void)(xop), (void)(off), 0)
#define	pci_vtnet_disable_rx(sc)	assert(false)
#define	vi_needs_reset(vs)		assert(false)
#define	FPRINTLN(...)			((void)0)
#define	EPRINTLN(...)			assert(false)
#define	lookup_memsize(rs)			4096
struct restore_bulk;
#define	vm_snapshot_mem(ctx, fd, len, wr, bulk)	\
	((void)(ctx), (void)(bulk), before_ram = sent, (len))
#define	pci_next(pi)				((pi) == NULL ? &pci : NULL)
#define	pci_vtnet_init				1
#define	vi_driver_ready(vs)			(*(vs))
#define	pci_vtnet_unquiesce(sc)			assert((sc) == &nic)
#define	DPRINTF(msg)				((void)0)
#define	WPRINTF(msg)				assert(false)
#include "announce.inc"

/* Model a guest with room in its ring for the complete held batch. */
static unsigned int expected;

static bool
pci_vtnet_rx(struct vtnet_backend *backend)
{
	uint8_t buf[128];
	struct iovec iov[] = { { buf, 9 }, { buf + 9, sizeof(buf) - 9 } };

	assert(backend->be == &tap && nic.rx_held);
	polls++;
	for (unsigned int i = 0; i < expected; i++) {
		assert(tap_recv(&tap, iov, 2) == 60 + i);
		assert(buf[59 + i] == i);
	}
	assert(queue.bbuflen == 0 && queue.ntail == 0);
	assert(tap_recv(&tap, iov, 2) == 0);
	nic.rx_held = false;
	return (true);
}

static void
restore(unsigned int expected)
{
	sent = 0;
	assert(restore_vm_mem(NULL, &state, NULL) == 0);
	assert(before_ram == expected && sent == expected);
}

static void
resume(unsigned int expected)
{
	assert(pthread_mutex_lock(&nic.vsc_mtx) == 0);
	pci_vtnet_resume(&nic);
	assert(!nic.announce_on_resume && sent == expected);
}

static uint8_t record[sizeof(queue.bbuf) + NETBE_TAP_FRAMES * 8];
static uint8_t mac[] = { MAC };

static size_t
save_frames(bool migrating, size_t limit)
{
	struct vm_snapshot_meta meta = {
		.buffer = { record, limit, record, limit }, .op = VM_SNAPSHOT_SAVE
	};

	if (vm_snapshot_device(pci_snapshot, pci.pi_name, &pci, -1, NULL,
	    &meta, NULL, migrating) != 0)
		return (SIZE_MAX);
	return (vm_get_snapshot_size(&meta));
}

static int
load_frames(size_t len)
{
	struct vm_snapshot_meta meta = {
		.buffer = { record, len, record, len }, .op = VM_SNAPSHOT_RESTORE
	};
	int error;

	error = pci_vtnet_restore_rx(&nic, &meta, mac);
	if (!error)
		assert(meta.buffer.buf_rem == 0 && nic.rx_held);
	else
		assert(!nic.rx_held);
	return (error);
}

static void
drain(unsigned int count)
{
	expected = count;
	polls = 0;
	resume(sent);
	resume(sent);
	assert(polls == 1 && !nic.rx_held);
}

static void
test_frames(void)
{
	size_t len;
	void *p;

	nic.rx_started = nic.vsc_vs = true;
	queued = NETBE_TAP_FRAMES + 1;
	assert(save_frames(true, sizeof(record)) == 0);
	preserve = true;
	assert(save_frames(false, sizeof(record)) == 0);
	tap.prefix = "netmap";
	assert(save_frames(true, sizeof(record)) == 0);
	tap.prefix = "tap";
	assert(first == 0 && !nic.rx_held);

	/* A failed snapshot must leave the original frame ready to deliver. */
	assert(save_frames(true, 8) == SIZE_MAX);
	assert(first == 1 && nic.rx_held);
	drain(1);
	first = 0;
	queued = NETBE_TAP_FRAMES + 1;
	deny_ioctl = true;
	assert(save_frames(true, sizeof(record)) == 68 && first == 1);
	deny_ioctl = false;
	len = save_frames(true, sizeof(record));
	assert(queued == 1 && first == NETBE_TAP_FRAMES);
	assert(save_frames(true, sizeof(record)) == len && queued == 1);
	drain(NETBE_TAP_FRAMES);

	preserve = false;
	assert(load_frames(len) == ENOTSUP);
	preserve = true;
	nic.nbackends = 2;
	assert(load_frames(len) == ENOTSUP);
	nic.nbackends = 1;
	nic.backends[0].vhdrlen = 12;
	assert(load_frames(len) == ENOTSUP);
	nic.backends[0].vhdrlen = 0;
	tap.prefix = "netmap";
	assert(load_frames(len) != 0);
	tap.prefix = "tap";
	mac[5]++;
	assert(load_frames(len) == EINVAL);
	mac[5]--;
	record[8]++;
	assert(load_frames(len) == EINVAL);
	record[8]--;
	record[0]++;
	assert(load_frames(len) == EINVAL);
	record[0]--;
	assert(load_frames(7) == EINVAL);
	assert(load_frames(67) == EINVAL);
	assert(queue.bbuflen == 0);

	/* Invalid suffixes abort the restore. Discard that device instance. */
	assert(load_frames(len - 1) == EINVAL);
	memset(&queue, 0, sizeof(queue));
	memcpy(record + len, record, 68);
	assert(load_frames(len + 68) == EINVAL);
	memset(&queue, 0, sizeof(queue));
	assert(load_frames(len) == 0);
	drain(NETBE_TAP_FRAMES);

	/* A frame for another MAC stops the scan but survives local resume. */
	first = 0;
	queued = 2;
	frame[5]++;
	assert(save_frames(true, sizeof(record)) == 0 && queued == 1);
	frame[5]--;
	drain(1);

	/* Staging must neither overwrite nor skip entries, even on retry. */
	assert(netbe_tap_stage(&tap, 1, frame, 60) != 0);
	assert(netbe_tap_stage(&tap, 0, frame, 0) != 0);
	assert(netbe_tap_stage(&tap, 0, frame, sizeof(queue.bbuf) + 1) != 0);
	assert(netbe_tap_stage(&tap, 0, frame, sizeof(queue.bbuf) - 60) == 0);
	assert(load_frames(len) != 0);
	first = 1;
	assert(netbe_tap_hold(&tap, 1, &p) == 0 && queued == 1);
	assert(netbe_tap_stage(&tap, 1, frame, 61) == EINVAL);
	assert(netbe_tap_stage(&tap, 1, frame, 60) == 0);
	assert(netbe_tap_stage(&tap, 2, frame, 1) == EINVAL);
	assert(queue.ntail == 1 && queue.tail_len[0] == 60);
	memset(&queue, 0, sizeof(queue));
	queued = 0;
	preserve = false;
	assert(save_frames(true, sizeof(record)) == 0 && !nic.rx_held);
}

int
main(void)
{
	const int64_t bad[] = { -1, 0, 12, 17, INT64_MAX };
	size_t i;

	test_frames();
	restore(0);
	enabled = true;
	restore(1);
	nic.vsc_vs = nic.announce_on_resume = true;
	resume(2);
	resume(2);

	state.vmmem_len--;
	restore(0);
	state.vmmem_len++;
	present = false;
	restore(0);
	present = true;
	hint.type = UCL_STRING;
	restore(0);
	hint.type = UCL_INT;
	for (i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
		hint.value = bad[i];
		restore(0);
	}
	hint.value = 11;
	size.value = 16;	/* The last MAC byte lies outside the record. */
	restore(0);
	size.value = 18;	/* The record extends past the file. */
	restore(0);
	size.value = 17;
	start.value = -1;
	restore(0);
	start.value = 3;

	tap.prefix = "netmap";
	restore(0);
	tap.prefix = "tap";
	nic.backends[0].vhdrlen = 12;
	restore(0);
	nic.backends[0].vhdrlen = 0;
	nic.nbackends = 0;
	restore(0);
	nic.nbackends = 1;

	/* A mismatched local address must wait for the real device restore. */
	nic.vsc_config.mac[5]++;
	restore(0);
	memcpy(nic.vsc_config.mac, state.kdata_map + 14, 6);
	nic.announce_on_resume = true;
	resume(1);
	nic.vsc_vs = false;
	nic.announce_on_resume = true;
	resume(1);

	nic.vsc_config.mac[0] = state.kdata_map[14] = 1;
	restore(0);
	memset(nic.vsc_config.mac, 0, 6);
	memset(state.kdata_map + 14, 0, 6);
	restore(0);
	puts("TAP announcement, pending RX frames, record bounds and resume passed");
	return (0);
}
