/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _BTGATT_SMP_H_
#define _BTGATT_SMP_H_

#include <sys/types.h>
#include <stdbool.h>
#include <stdint.h>
#include <openssl/evp.h>

/* Crypto arguments use the most-significant-octet-first representation
 * of the Bluetooth Security Manager specification. SMP PDUs and the
 * controller LTK use the little-endian wire representation. */
bool smp_f4(const uint8_t [32], const uint8_t [32], const uint8_t [16], uint8_t,
    uint8_t [16]);
bool smp_f5(const uint8_t [32], const uint8_t [16], const uint8_t [16],
    const uint8_t [7], const uint8_t [7], uint8_t [16], uint8_t [16]);
bool smp_f6(const uint8_t [16], const uint8_t [16], const uint8_t [16],
    const uint8_t [16], const uint8_t [3], const uint8_t [7], const uint8_t [7],
    uint8_t [16]);
bool smp_g2(const uint8_t [32], const uint8_t [32], const uint8_t [16],
    const uint8_t [16], uint32_t *);
EVP_PKEY *smp_key_generate(uint8_t [64]);
bool smp_dhkey(EVP_PKEY *, const uint8_t [64], uint8_t [32]);
void smp_reverse(uint8_t *, const uint8_t *, size_t);

struct smp_transport {
	void *arg;
	int (*send)(void *, const uint8_t *, size_t);
	ssize_t (*receive)(void *, uint8_t *, size_t);
	bool (*confirm)(void *, uint32_t);
};

struct smp_identity {
	/* Address type followed by the most-significant octet first. */
	uint8_t address[7];
	uint8_t irk[16];	/* SMP wire byte order. */
};

bool smp_identity_address_valid(const uint8_t [7]);
bool smp_resolve_private(const uint8_t [16], const uint8_t [7]);
uint8_t smp_receive_identity(const struct smp_transport *, const uint8_t [7],
    struct smp_identity *);

/* Returns a Bluetooth SMP failure reason, or zero and a verified LTK. */
uint8_t smp_pair_initiator(const struct smp_transport *, const uint8_t [7],
    const uint8_t [7], bool, uint8_t [16], bool *);

#endif
