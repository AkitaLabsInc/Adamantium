/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * The kernel and EFI loader must agree on the PCI endpoint identities before
 * a saved kernel is restored. The transaction token includes a random nonce
 * and a fingerprint of the attached topology.
 */
#ifndef _MACHINE_HIBERNATE_PCI_H_
#define _MACHINE_HIBERNATE_PCI_H_

#include <sys/endian.h>
#include <crypto/sha2/sha256.h>
#ifndef _KERNEL
#include <string.h>
#endif

#define HIBERNATE_PCI_NONCE_SIZE 16
#define HIBERNATE_PCI_FINGERPRINT_SIZE 16

struct hibernate_pci_fingerprint {
	uint8_t hash[SHA256_DIGEST_LENGTH];
	uint32_t count;
};

static inline void
hibernate_pci_add(struct hibernate_pci_fingerprint *fp, uint32_t domain,
    uint8_t bus, uint8_t device, uint8_t function, uint32_t id,
    uint32_t class_code, uint32_t subsystem)
{
	uint8_t record[20] = {0}, digest[SHA256_DIGEST_LENGTH];
	SHA256_CTX ctx;

	le32enc(record, domain);
	record[4] = bus;
	record[5] = device;
	record[6] = function;
	le32enc(record + 8, id);
	le32enc(record + 12, class_code);
	le32enc(record + 16, subsystem);
	SHA256_Init(&ctx);
	SHA256_Update(&ctx, record, sizeof(record));
	SHA256_Final(digest, &ctx);
	/* PCI enumeration order may differ between firmware and the kernel. */
	for (unsigned int i = 0; i < sizeof(digest); i++)
		fp->hash[i] ^= digest[i];
	fp->count++;
}

static inline void
hibernate_pci_finish(const struct hibernate_pci_fingerprint *fp,
    const uint8_t nonce[HIBERNATE_PCI_NONCE_SIZE],
    uint8_t digest[HIBERNATE_PCI_FINGERPRINT_SIZE])
{
	uint8_t result[SHA256_DIGEST_LENGTH], count[4];
	SHA256_CTX ctx;

	le32enc(count, fp->count);
	SHA256_Init(&ctx);
	SHA256_Update(&ctx, nonce, HIBERNATE_PCI_NONCE_SIZE);
	SHA256_Update(&ctx, count, sizeof(count));
	SHA256_Update(&ctx, fp->hash, sizeof(fp->hash));
	SHA256_Final(result, &ctx);
	memcpy(digest, result, HIBERNATE_PCI_FINGERPRINT_SIZE);
}

#endif
