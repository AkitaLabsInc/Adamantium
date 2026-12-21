/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Core specification Appendix D and a complete fixture peer exchange.
 */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <openssl/evp.h>
#include "smp.h"

static void
hex(const char *s, uint8_t *out, size_t len)
{
	unsigned int v;
	assert(strlen(s) == len * 2);
	for (size_t i = 0; i < len; i++) {
		assert(sscanf(s + 2 * i, "%2x", &v) == 1);
		out[i] = v;
	}
}

struct peer {
	EVP_PKEY *private;
	uint8_t public[64], initiator[64], a[7], b[7], req[7], rsp[7];
	uint8_t na[16], nb[16], dh[32], mac[16], key[16], next[65];
	size_t next_len;
	uint8_t step;
	bool downgrade, bad_confirm, bad_check, reject_number, failed;
};

static void
queue(struct peer *p, uint8_t opcode, const uint8_t *data, size_t len)
{
	p->next[0] = opcode;
	smp_reverse(p->next + 1, data, len);
	p->next_len = len + 1;
}

static int
send_peer(void *arg, const uint8_t *data, size_t len)
{
	struct peer *p = arg;
	uint8_t tag[16], io[3], zero[16] = {0};

	if (data[0] == 5) {
		assert(len == 2);
		p->failed = true;
		return (0);
	}
	switch (p->step++) {
	case 0:
		assert(data[0] == 1 && len == 7);
		memcpy(p->req, data, len);
		memcpy(p->rsp, data, len);
		p->rsp[0] = 2;
		if (p->downgrade)
			p->rsp[3] &= ~8;
		memcpy(p->next, p->rsp, 7);
		p->next_len = 7;
		break;
	case 1:
		assert(data[0] == 0x0c && len == 65);
		smp_reverse(p->initiator, data + 1, 32);
		smp_reverse(p->initiator + 32, data + 33, 32);
		assert(smp_dhkey(p->private, p->initiator, p->dh));
		p->next[0] = 0x0c;
		smp_reverse(p->next + 1, p->public, 32);
		smp_reverse(p->next + 33, p->public + 32, 32);
		p->next_len = 65;
		break;
	case 2:
		assert(data[0] == 4 && len == 17);
		smp_reverse(p->na, data + 1, 16);
		queue(p, 4, p->nb, 16);
		assert(smp_f5(p->dh, p->na, p->nb, p->a, p->b, p->mac, p->key));
		break;
	case 3:
		assert(data[0] == 0x0d && len == 17);
		smp_reverse(io, p->req + 1, 3);
		assert(smp_f6(p->mac, p->na, p->nb, zero, io, p->a, p->b, tag));
		uint8_t received[16];
		smp_reverse(received, data + 1, 16);
		assert(memcmp(tag, received, 16) == 0);
		smp_reverse(io, p->rsp + 1, 3);
		assert(smp_f6(p->mac, p->nb, p->na, zero, io, p->b, p->a, tag));
		if (p->bad_check)
			tag[0] ^= 1;
		queue(p, 0x0d, tag, 16);
		break;
	default:
		assert(0);
	}
	return (0);
}

static ssize_t
receive_peer(void *arg, uint8_t *out, size_t size)
{
	struct peer *p = arg;
	uint8_t tag[16];
	size_t len = p->next_len;

	assert(len > 0 && size >= len);
	memcpy(out, p->next, len);
	p->next_len = 0;
	if (out[0] == 0x0c) {
		assert(smp_f4(p->public, p->initiator, p->nb, 0, tag));
		if (p->bad_confirm)
			tag[0] ^= 1;
		queue(p, 3, tag, 16);
	}
	return (len);
}

static bool
confirm_peer(void *arg, uint32_t number)
{
	struct peer *p = arg;
	uint32_t expected;
	assert(smp_g2(p->initiator, p->public, p->na, p->nb, &expected));
	assert(number == expected);
	return (!p->reject_number);
}

struct identity_peer {
	uint8_t irk[16], address[7];
	unsigned int step;
	bool failed;
};

static int
identity_send(void *arg, const uint8_t *data, size_t len)
{
	struct identity_peer *peer = arg;

	assert(len == 2 && data[0] == 5);
	peer->failed = true;
	return (0);
}

static ssize_t
identity_receive(void *arg, uint8_t *out, size_t len)
{
	struct identity_peer *peer = arg;

	if (peer->step++ == 0) {
		assert(len >= 17);
		out[0] = 8;
		memcpy(out + 1, peer->irk, 16);
		return (17);
	}
	assert(len >= 8);
	out[0] = 9;
	out[1] = peer->address[0];
	smp_reverse(out + 2, peer->address + 1, 6);
	return (8);
}

static void
test_identity(void)
{
	const uint8_t rpa1[] = {1, 0x70, 0x81, 0x94, 0x0d, 0xfb, 0xaa};
	const uint8_t rpa2[] = {1, 0x41, 0x23, 0x45, 0xc4, 0xd0, 0xdf};
	struct identity_peer peer = { .address = {0, 1, 2, 3, 4, 5, 6} };
	struct smp_identity identity;
	struct smp_transport transport = { &peer, identity_send, identity_receive, NULL };
	uint8_t changed[7];

	hex("9b7d390aa610103405adc857a33402ec", peer.irk, 16);
	assert(smp_resolve_private(peer.irk, rpa1));
	assert(smp_resolve_private(peer.irk, rpa2));
	memcpy(changed, rpa1, sizeof(changed));
	changed[6] ^= 1;
	assert(!smp_resolve_private(peer.irk, changed));
	assert(smp_receive_identity(&transport, rpa1, &identity) == 0);
	assert(memcmp(identity.irk, peer.irk, 16) == 0 &&
	    memcmp(identity.address, peer.address, 7) == 0);
	peer.step = 0;
	assert(smp_receive_identity(&transport, changed, &identity) != 0 && peer.failed);
	assert(smp_identity_address_valid(peer.address));
	assert(smp_identity_address_valid((uint8_t[]){1, 0xc0, 0, 0, 0, 0, 1}));
	assert(!smp_identity_address_valid((uint8_t[]){1, 0xc0, 0, 0, 0, 0, 0}));
	assert(!smp_identity_address_valid((uint8_t[]){1, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff}));
	assert(!smp_resolve_private(peer.irk,
	    (uint8_t[]){1, 0x40, 0, 0, 0, 0, 0}));

	puts("LE peer identity distribution, rotating private addresses passed");
}

int
main(void)
{
	uint8_t u[32], v[32], w[32], n1[16], n2[16], a1[7], a2[7], r[16], io[3];
	uint8_t mac[16], ltk[16], out[16], expected[16], wire[16];
	uint32_t number;
	hex("20b003d2f297be2c5e2c83a7e9f9a5b9eff49111acf4fddbcc0301480e359de6", u, 32);
	hex("55188b3d32f6bb9a900afcfbeed4e72a59cb9ac2f19d7cfb6b4fdd49f47fc5fd", v, 32);
	hex("d5cb8454d177733effffb2ec712baeab", n1, 16);
	hex("a6e8e7cc25a75f6e216583f7ff3dc4cf", n2, 16);
	hex("ec0234a357c8ad05341010a60a397d9b99796b13b4f866f1868d34f373bfa698", w, 32);
	hex("0056123737bfce", a1, 7);
	hex("00a713702dcfc1", a2, 7);
	hex("12a3343bb453bb5408da42d20c2d0fc8", r, 16);
	hex("010102", io, 3);
	assert(smp_f4(u, v, n1, 0, out));
	hex("f2c916f107a9bd1cf1eda1bea974872d", expected, 16);
	assert(memcmp(out, expected, 16) == 0);
	assert(smp_f5(w, n1, n2, a1, a2, mac, ltk));
	hex("2965f176a1084a02fd3f6a20ce636e20", expected, 16);
	assert(memcmp(mac, expected, 16) == 0);
	hex("6986791169d7cd23980522b594750a38", expected, 16);
	assert(memcmp(ltk, expected, 16) == 0);
	assert(smp_f6(mac, n1, n2, r, io, a1, a2, out));
	hex("e3c473989cd0e8c5d26c0b09da958f61", expected, 16);
	assert(memcmp(out, expected, 16) == 0);
	assert(smp_g2(u, v, n1, n2, &number));
	assert(number == UINT32_C(0x2f9ed5ba) % 1000000);
	for (int i = 0; i < 6; i++) {
		struct peer p = { .downgrade = i == 1, .bad_confirm = i == 2,
		    .bad_check = i == 3, .reject_number = i == 4 };
		struct smp_transport transport = { &p, send_peer, receive_peer, confirm_peer };
		memcpy(p.a, a1, 7);
		memcpy(p.b, a2, 7);
		memcpy(p.nb, n2, 16);
		p.private = smp_key_generate(p.public);
		assert(p.private != NULL);
		bool peer_id;
		uint8_t result = smp_pair_initiator(&transport, a1, a2, i != 5, wire, &peer_id);
		if (i == 0 || i == 5) {
			assert(result == 0 && p.step == 4 && !p.failed && peer_id);
			smp_reverse(expected, p.key, 16);
			assert(memcmp(wire, expected, 16) == 0);
		} else {
			const uint8_t failure[] = {0, 3, 4, 11, 12};
			assert(result == failure[i] && p.failed);
			uint8_t zero[16] = {0};
			assert(memcmp(wire, zero, 16) == 0);
		}
		EVP_PKEY_free(p.private);
	}
	test_identity();
	puts("LE Secure Connections f4/f5/f6/g2 vectors, pairing and rejection paths passed");
}
