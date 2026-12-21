/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * LE Secure Connections, initiator Numeric Comparison and explicitly
 * selected Just Works. All elliptic curve and CMAC operations use libcrypto.
 */
#include <sys/types.h>

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include <openssl/core_names.h>
#include <openssl/crypto.h>
#include <openssl/evp.h>
#include <openssl/params.h>
#include <openssl/rand.h>

#include "smp.h"

static bool
cmac(const uint8_t key[16], const uint8_t *data, size_t len, uint8_t out[16])
{
	size_t produced = 0;

	return (EVP_Q_mac(NULL, "CMAC", NULL, "AES-128-CBC", NULL, key, 16,
	    data, len, out, 16, &produced) != NULL && produced == 16);
}

void
smp_reverse(uint8_t *dst, const uint8_t *src, size_t len)
{
	for (size_t i = 0; i < len; i++)
		dst[i] = src[len - 1 - i];
}

bool
smp_identity_address_valid(const uint8_t address[7])
{
	unsigned int any, all;

	if (address[0] == 0) {
		any = 0;
		for (unsigned int i = 1; i < 7; i++)
			any |= address[i];
		return (any != 0);
	}
	if (address[0] != 1 || (address[1] & 0xc0) != 0xc0)
		return (false);
	/* A random static address must contain both a zero and a one in
	 * the 46 random bits, excluding the two address-type bits. */
	any = address[1] & 0x3f;
	all = address[1] | 0xc0;
	for (unsigned int i = 2; i < 7; i++) {
		any |= address[i];
		all &= address[i];
	}
	return (any != 0 && all != 0xff);
}

/* Bluetooth ah() uses the three most significant bytes of an RPA as
 * prand. The other three bytes are the least significant bytes of AES
 * applied to the zero-extended prand with the peer's identity key. */
bool
smp_resolve_private(const uint8_t irk[16], const uint8_t address[7])
{
	const uint8_t zero[16] = {0};
	uint8_t key[16], plain[16] = {0}, result[32];
	EVP_CIPHER_CTX *ctx;
	int n = 0, final = 0;
	bool match;

	if (address[0] != 1 || (address[1] & 0xc0) != 0x40 ||
	    (address[1] == 0x40 && address[2] == 0 && address[3] == 0) ||
	    (address[1] == 0x7f && address[2] == 0xff && address[3] == 0xff) ||
	    CRYPTO_memcmp(irk, zero, sizeof(zero)) == 0)
		return (false);
	smp_reverse(key, irk, sizeof(key));
	memcpy(plain + 13, address + 1, 3);
	ctx = EVP_CIPHER_CTX_new();
	match = ctx != NULL &&
	    EVP_EncryptInit_ex(ctx, EVP_aes_128_ecb(), NULL, key, NULL) == 1 &&
	    EVP_CIPHER_CTX_set_padding(ctx, 0) == 1 &&
	    EVP_EncryptUpdate(ctx, result, &n, plain, sizeof(plain)) == 1 &&
	    n == 16 && EVP_EncryptFinal_ex(ctx, result + n, &final) == 1 &&
	    final == 0 && CRYPTO_memcmp(result + 13, address + 4, 3) == 0;
	EVP_CIPHER_CTX_free(ctx);
	OPENSSL_cleanse(key, sizeof(key));
	OPENSSL_cleanse(result, sizeof(result));
	return (match);
}

bool
smp_f4(const uint8_t u[32], const uint8_t v[32], const uint8_t x[16],
    uint8_t z, uint8_t out[16])
{
	uint8_t message[65];

	memcpy(message, u, 32);
	memcpy(message + 32, v, 32);
	message[64] = z;
	return (cmac(x, message, sizeof(message), out));
}

bool
smp_f5(const uint8_t w[32], const uint8_t n1[16], const uint8_t n2[16],
    const uint8_t a1[7], const uint8_t a2[7], uint8_t mackey[16], uint8_t ltk[16])
{
	static const uint8_t salt[16] = {
		0x6c,0x88,0x83,0x91,0xaa,0xf5,0xa5,0x38,
		0x60,0x37,0x0b,0xdb,0x5a,0x60,0x83,0xbe
	};
	uint8_t t[16], message[53];
	bool ok;

	if (!cmac(salt, w, 32, t))
		return (false);
	message[0] = 0;
	memcpy(message + 1, "btle", 4);
	memcpy(message + 5, n1, 16);
	memcpy(message + 21, n2, 16);
	memcpy(message + 37, a1, 7);
	memcpy(message + 44, a2, 7);
	message[51] = 1;
	message[52] = 0;
	ok = cmac(t, message, sizeof(message), mackey);
	message[0] = 1;
	ok = ok && cmac(t, message, sizeof(message), ltk);
	OPENSSL_cleanse(t, sizeof(t));
	OPENSSL_cleanse(message, sizeof(message));
	return (ok);
}

bool
smp_f6(const uint8_t w[16], const uint8_t n1[16], const uint8_t n2[16],
    const uint8_t r[16], const uint8_t io[3], const uint8_t a1[7],
    const uint8_t a2[7], uint8_t out[16])
{
	uint8_t message[65];
	bool ok;

	memcpy(message, n1, 16);
	memcpy(message + 16, n2, 16);
	memcpy(message + 32, r, 16);
	memcpy(message + 48, io, 3);
	memcpy(message + 51, a1, 7);
	memcpy(message + 58, a2, 7);
	ok = cmac(w, message, sizeof(message), out);
	OPENSSL_cleanse(message, sizeof(message));
	return (ok);
}

bool
smp_g2(const uint8_t u[32], const uint8_t v[32], const uint8_t x[16],
    const uint8_t y[16], uint32_t *value)
{
	uint8_t message[80], hash[16];

	memcpy(message, u, 32);
	memcpy(message + 32, v, 32);
	memcpy(message + 64, y, 16);
	if (!cmac(x, message, sizeof(message), hash))
		return (false);
	*value = (((uint32_t)hash[12] << 24) | ((uint32_t)hash[13] << 16) |
	    ((uint32_t)hash[14] << 8) | hash[15]) % 1000000;
	OPENSSL_cleanse(hash, sizeof(hash));
	return (true);
}

EVP_PKEY *
smp_key_generate(uint8_t public[64])
{
	EVP_PKEY *key;
	uint8_t encoded[65];
	size_t len = 0;

	key = EVP_PKEY_Q_keygen(NULL, NULL, "EC", "prime256v1");
	if (key == NULL || EVP_PKEY_get_octet_string_param(key,
	    OSSL_PKEY_PARAM_PUB_KEY, encoded, sizeof(encoded), &len) != 1 ||
	    len != sizeof(encoded) || encoded[0] != 4) {
		EVP_PKEY_free(key);
		return (NULL);
	}
	memcpy(public, encoded + 1, 64);
	return (key);
}

bool
smp_dhkey(EVP_PKEY *local, const uint8_t public[64], uint8_t secret[32])
{
	/* The standardized debug key has a publicly known private scalar. */
	static const uint8_t debug_x[32] = {
		0x20,0xb0,0x03,0xd2,0xf2,0x97,0xbe,0x2c,0x5e,0x2c,0x83,0xa7,0xe9,0xf9,0xa5,0xb9,
		0xef,0xf4,0x91,0x11,0xac,0xf4,0xfd,0xdb,0xcc,0x03,0x01,0x48,0x0e,0x35,0x9d,0xe6
	};
	char group[] = "prime256v1";
	uint8_t point[65] = {4}, own[65];
	size_t len = sizeof(own);
	EVP_PKEY *peer = NULL;
	EVP_PKEY_CTX *import = NULL, *check = NULL, *derive = NULL;
	OSSL_PARAM params[] = {
		OSSL_PARAM_construct_utf8_string(OSSL_PKEY_PARAM_GROUP_NAME, group, 0),
		OSSL_PARAM_construct_octet_string(OSSL_PKEY_PARAM_PUB_KEY, point, sizeof(point)),
		OSSL_PARAM_construct_end()
	};
	bool ok = false;

	if (local == NULL || memcmp(public, debug_x, 32) == 0 ||
	    EVP_PKEY_get_octet_string_param(local, OSSL_PKEY_PARAM_PUB_KEY,
	    own, sizeof(own), &len) != 1 || len != sizeof(own) ||
	    memcmp(own + 1, public, 32) == 0)
		return (false);
	memcpy(point + 1, public, 64);
	import = EVP_PKEY_CTX_new_from_name(NULL, "EC", NULL);
	if (import == NULL || EVP_PKEY_fromdata_init(import) <= 0 ||
	    EVP_PKEY_fromdata(import, &peer, EVP_PKEY_PUBLIC_KEY, params) <= 0)
		goto out;
	check = EVP_PKEY_CTX_new(peer, NULL);
	if (check == NULL || EVP_PKEY_public_check(check) != 1)
		goto out;
	derive = EVP_PKEY_CTX_new(local, NULL);
	len = 32;
	if (derive != NULL && EVP_PKEY_derive_init(derive) > 0 &&
	    EVP_PKEY_derive_set_peer(derive, peer) > 0 &&
	    EVP_PKEY_derive(derive, secret, &len) > 0 && len == 32)
		ok = true;
out:
	EVP_PKEY_CTX_free(derive);
	EVP_PKEY_CTX_free(check);
	EVP_PKEY_CTX_free(import);
	EVP_PKEY_free(peer);
	if (!ok)
		OPENSSL_cleanse(secret, 32);
	return (ok);
}

static uint8_t
receive(const struct smp_transport *io, uint8_t opcode, uint8_t *pdu,
    size_t size, bool *peer_failed)
{
	uint8_t packet[65];
	ssize_t n;

	n = io->receive(io->arg, packet, sizeof(packet));
	/* A peripheral can request security just before Pairing Response. */
	if (opcode == 2 && n == 2 && packet[0] == 0x0b)
		n = io->receive(io->arg, packet, sizeof(packet));
	if (n == 2 && packet[0] == 0x05) {
		*peer_failed = true;
		return (packet[1] != 0 ? packet[1] : 0x08);
	}
	if (n < 0)
		return (0x08);
	if ((size_t)n != size || packet[0] != opcode)
		return (0x0a);
	memcpy(pdu, packet, size);
	return (0);
}

uint8_t
smp_pair_initiator(const struct smp_transport *io, const uint8_t local[7],
    const uint8_t remote[7], bool authenticated, uint8_t ltk[16], bool *peer_id)
{
	uint8_t req[7] = {1, 1, 0, 0x0d, 16, 0, 2}, rsp[7];
	uint8_t pub_a[64], pub_b[64], packet[65], confirm[16];
	uint8_t nonce_a[16], nonce_b[16], dh[32], mackey[16], key[16], check[16];
	uint8_t zero[16] = {0}, io_a[3], io_b[3], error = 0x08;
	uint32_t number;
	EVP_PKEY *private = NULL;
	bool peer_failed = false;

	memset(ltk, 0, 16);
	*peer_id = false;
	if (!authenticated) {
		req[1] = 3; /* NoInputNoOutput */
		req[3] = 0x09; /* Secure Connections, bonding */
	}
	if (io->send(io->arg, req, sizeof(req)) != 0)
		goto out;
	error = receive(io, 2, rsp, sizeof(rsp), &peer_failed);
	if (error != 0)
		goto out;
	if (rsp[1] > 4 || rsp[2] != 0 || (rsp[3] & 0x0b) != 0x09 ||
	    rsp[4] != 16 || rsp[5] != 0 || (rsp[6] & ~req[6]) != 0 ||
	    (authenticated && (rsp[1] != 1 && rsp[1] != 4))) {
		error = 0x03; /* Authentication Requirements */
		goto out;
	}
	private = smp_key_generate(pub_a);
	error = 0x08;
	if (private == NULL || RAND_bytes(nonce_a, sizeof(nonce_a)) != 1)
		goto out;
	packet[0] = 0x0c;
	smp_reverse(packet + 1, pub_a, 32);
	smp_reverse(packet + 33, pub_a + 32, 32);
	if (io->send(io->arg, packet, 65) != 0)
		goto out;
	error = receive(io, 0x0c, packet, 65, &peer_failed);
	if (error != 0)
		goto out;
	smp_reverse(pub_b, packet + 1, 32);
	smp_reverse(pub_b + 32, packet + 33, 32);
	if (!smp_dhkey(private, pub_b, dh)) {
		error = 0x0a;
		goto out;
	}
	error = receive(io, 0x03, packet, 17, &peer_failed);
	if (error != 0)
		goto out;
	smp_reverse(confirm, packet + 1, 16);
	packet[0] = 0x04;
	smp_reverse(packet + 1, nonce_a, 16);
	error = 0x08;
	if (io->send(io->arg, packet, 17) != 0)
		goto out;
	error = receive(io, 0x04, packet, 17, &peer_failed);
	if (error != 0)
		goto out;
	smp_reverse(nonce_b, packet + 1, 16);
	if (!smp_f4(pub_b, pub_a, nonce_b, 0, check) ||
	    CRYPTO_memcmp(check, confirm, 16) != 0) {
		error = 0x04;
		goto out;
	}
	if (authenticated && (!smp_g2(pub_a, pub_b, nonce_a, nonce_b, &number) ||
	    io->confirm == NULL || !io->confirm(io->arg, number))) {
		error = 0x0c; /* Numeric Comparison Failed */
		goto out;
	}
	smp_reverse(io_a, req + 1, 3);
	smp_reverse(io_b, rsp + 1, 3);
	error = 0x08;
	if (!smp_f5(dh, nonce_a, nonce_b, local, remote, mackey, key) ||
	    !smp_f6(mackey, nonce_a, nonce_b, zero, io_a, local, remote, check))
		goto out;
	packet[0] = 0x0d;
	smp_reverse(packet + 1, check, 16);
	if (io->send(io->arg, packet, 17) != 0)
		goto out;
	error = receive(io, 0x0d, packet, 17, &peer_failed);
	if (error != 0)
		goto out;
	smp_reverse(confirm, packet + 1, 16);
	if (!smp_f6(mackey, nonce_b, nonce_a, zero, io_b, remote, local, check) ||
	    CRYPTO_memcmp(check, confirm, 16) != 0) {
		error = 0x0b;
		goto out;
	}
	smp_reverse(ltk, key, 16);
	*peer_id = (rsp[6] & 2) != 0;
out:
	if (error != 0 && !peer_failed) {
		packet[0] = 0x05;
		packet[1] = error;
		(void)io->send(io->arg, packet, 2);
	}
	EVP_PKEY_free(private);
	OPENSSL_cleanse(nonce_a, sizeof(nonce_a));
	OPENSSL_cleanse(nonce_b, sizeof(nonce_b));
	OPENSSL_cleanse(dh, sizeof(dh));
	OPENSSL_cleanse(mackey, sizeof(mackey));
	OPENSSL_cleanse(key, sizeof(key));
	OPENSSL_cleanse(check, sizeof(check));
	return (error);
}

/* Called only after the new LTK has enabled encryption on the ACL link. */
uint8_t
smp_receive_identity(const struct smp_transport *io, const uint8_t connected[7],
    struct smp_identity *identity)
{
	uint8_t packet[17], error;
	bool peer_failed = false;

	memset(identity, 0, sizeof(*identity));
	error = receive(io, 0x08, packet, sizeof(packet), &peer_failed);
	if (error != 0)
		goto out;
	memcpy(identity->irk, packet + 1, sizeof(identity->irk));
	error = receive(io, 0x09, packet, 8, &peer_failed);
	if (error != 0)
		goto out;
	identity->address[0] = packet[1];
	smp_reverse(identity->address + 1, packet + 2, 6);
	if (!smp_identity_address_valid(identity->address) ||
	    (smp_identity_address_valid(connected) ?
	    CRYPTO_memcmp(identity->address, connected, 7) != 0 :
	    !smp_resolve_private(identity->irk, connected)))
		error = 0x0a;
out:
	OPENSSL_cleanse(packet, sizeof(packet));
	if (error != 0) {
		OPENSSL_cleanse(identity, sizeof(*identity));
		if (!peer_failed) {
			const uint8_t failure[] = {5, error};
			(void)io->send(io->arg, failure, sizeof(failure));
		}
	}
	return (error);
}
