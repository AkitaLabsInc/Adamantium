/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/types.h>
#include <sys/uio.h>
#include <net/if.h>
#include <netinet/in.h>
#include <netinet/if_ether.h>

#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#ifdef __linux__
#define	__packed		__attribute__((packed))
#define	ARPOP_REVREQUEST	ARPOP_RREQUEST
#define	ETHER_IS_MULTICAST(a)	((a)[0] & 1)
#define	ETHER_IS_ZERO(a)	(memcmp((a), (uint8_t[6]){ 0 }, 6) == 0)
#endif

#define	MAC	0x58, 0x9c, 0xfc, 0x01, 0x52, 0x03
static const uint8_t rarp[60] = {
	0xff, 0xff, 0xff, 0xff, 0xff, 0xff, MAC, 0x80, 0x35,
	0, 1, 8, 0, 6, 4, 0, 3, MAC, 0, 0, 0, 0, MAC
};
static struct net_backend { const char *prefix; } tap = { "tap" };
struct vtnet_backend { struct net_backend *be; size_t vhdrlen; };
static struct pci_vtnet_softc {
	struct { uint8_t mac[6]; } vsc_config;
	struct vtnet_backend backends[1];
	unsigned int nbackends;
	bool announce_on_resume, vsc_vs;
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
static bool present = true, enabled;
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
#define	get_config_bool_default(key, def)	\
	(assert(strcmp((key), "migration.early_announce") == 0 && !(def)), enabled)
#define	lookup_memsize(rs)			4096
#define	vm_snapshot_mem(ctx, fd, len, wr)	\
	((void)(ctx), before_ram = sent, (len))
#define	pci_next(pi)				((pi) == NULL ? &pci : NULL)
#define	pci_vtnet_init				1
#define	vi_driver_ready(vs)			(*(vs))
#define	pci_vtnet_unquiesce(sc)			assert((sc) == &nic)
#define	DPRINTF(msg)				((void)0)
#define	WPRINTF(msg)				assert(false)
#include "announce.inc"

static void
restore(unsigned int expected)
{
	sent = 0;
	assert(restore_vm_mem(NULL, &state) == 0);
	assert(before_ram == expected && sent == expected);
}

static void
resume(unsigned int expected)
{
	assert(pthread_mutex_lock(&nic.vsc_mtx) == 0);
	pci_vtnet_resume(&nic);
	assert(!nic.announce_on_resume && sent == expected);
}

int
main(void)
{
	const int64_t bad[] = { -1, 0, 12, 17, INT64_MAX };
	size_t i;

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
	puts("Early TAP announcement, record bounds and normal resume passed");
	return (0);
}
