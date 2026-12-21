/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Protected management frame primitives using the existing Rijndael
 * and GMAC implementations. CMAC follows NIST SP 800-38B, and GMAC
 * follows SP 800-38D with the 802.11 management-frame AAD and nonce.
 */
#include <sys/param.h>
#include <sys/endian.h>
#ifdef _KERNEL
#include <sys/systm.h>
#else
#include <string.h>
#endif

#include <net80211/ieee80211.h>
#include <net80211/ieee80211_pmf.h>
#include <crypto/rijndael/rijndael.h>
#include <opencrypto/gmac.h>

#define CMAC_BLOCK 16
#define MGT_HDRLEN 24

bool
ieee80211_saq_start(struct ieee80211_saq_state *q, uint64_t now, int subtype,
    uint16_t reason)
{
	if ((subtype != IEEE80211_FC0_SUBTYPE_DEAUTH &&
	    subtype != IEEE80211_FC0_SUBTYPE_DISASSOC) ||
	    (reason != IEEE80211_REASON_NOT_AUTHED &&
	    reason != IEEE80211_REASON_NOT_ASSOCED) ||
	    q->deadline != 0 || now < q->inhibit)
		return (false);
	/* Repeated frames must neither extend the deadline nor flood the AP. */
	q->deadline = now + IEEE80211_SAQ_MAX_US;
	q->next = now;
	q->inhibit = now + 10000000;
	q->count = 0;
	q->sent = false;
	return (true);
}

bool
ieee80211_saq_request(struct ieee80211_saq_state *q, uint64_t now, uint16_t id)
{
	if (now < q->next || now >= q->deadline ||
	    q->count >= IEEE80211_SAQ_SLOTS)
		return (false);
	q->ids[q->count++] = id;
	q->next = MIN(now + IEEE80211_SAQ_RETRY_US, q->deadline);
	return (true);
}

bool
ieee80211_saq_response(struct ieee80211_saq_state *q, uint64_t now, uint16_t id)
{
	if (now >= q->deadline)
		return (false);
	/* A delayed reply to any request in this transaction is valid. */
	for (unsigned int i = 0; i < q->count; i++) {
		if (q->ids[i] == id) {
			q->deadline = 0;
			return (true);
		}
	}
	return (false);
}

bool
ieee80211_saq_expired(struct ieee80211_saq_state *q, uint64_t now)
{
	if (q->deadline == 0 || now < q->deadline)
		return (false);
	q->deadline = 0;
	/* Local allocation or transmit failure is not evidence of AP loss. */
	return (q->sent);
}

bool
ieee80211_pmf_robust(const uint8_t *frame, size_t len)
{
	uint8_t subtype;

	if (frame == NULL || len < MGT_HDRLEN ||
	    (frame[0] & (IEEE80211_FC0_TYPE_MASK | IEEE80211_FC0_VERSION_MASK)) != IEEE80211_FC0_TYPE_MGT)
		return (false);
	subtype = frame[0] & IEEE80211_FC0_SUBTYPE_MASK;
	if (subtype == IEEE80211_FC0_SUBTYPE_DEAUTH ||
	    subtype == IEEE80211_FC0_SUBTYPE_DISASSOC)
		return (true);
	if ((subtype != IEEE80211_FC0_SUBTYPE_ACTION &&
	    subtype != IEEE80211_FC0_SUBTYPE_ACTION_NOACK) || len <= MGT_HDRLEN)
		return (false);
	if ((frame[1] & IEEE80211_FC1_PROTECTED) != 0)
		return (true);
	switch (frame[MGT_HDRLEN]) {
	case IEEE80211_ACTION_CAT_PUBLIC:
	case IEEE80211_ACTION_CAT_HT:
	case IEEE80211_ACTION_CAT_UNPROTECTED_WNM:
	case IEEE80211_ACTION_CAT_SELF_PROT:
	case IEEE80211_ACTION_CAT_UNPROTECTED_DMG:
	case IEEE80211_ACTION_CAT_VHT:
	case IEEE80211_ACTION_CAT_UNPROTECTED_S1G:
	case IEEE80211_ACTION_CAT_VENDOR:
		return (false);
	default:
		return (true);
	}
}

struct cmac_state {
	rijndael_ctx aes;
	uint8_t chain[CMAC_BLOCK], block[CMAC_BLOCK];
	size_t used;
};

static void
cmac_xor(uint8_t *block, const uint8_t *other)
{
	for (unsigned int i = 0; i < CMAC_BLOCK; i++)
		block[i] ^= other[i];
}

static void
cmac_update(struct cmac_state *s, const uint8_t *p, size_t len)
{
	size_t n;

	while (len != 0) {
		if (s->used == CMAC_BLOCK) {
			cmac_xor(s->block, s->chain);
			rijndael_encrypt(&s->aes, s->block, s->chain);
			s->used = 0;
		}
		n = MIN(len, CMAC_BLOCK - s->used);
		memcpy(s->block + s->used, p, n);
		s->used += n;
		p += n;
		len -= n;
	}
}

static void
cmac_double(uint8_t *block)
{
	uint8_t carry = 0, next;

	for (int i = CMAC_BLOCK - 1; i >= 0; i--) {
		next = block[i] >> 7;
		block[i] = (block[i] << 1) | carry;
		carry = next;
	}
	block[CMAC_BLOCK - 1] ^= (uint8_t)(0x87 & -(int)carry);
}

static void
bip_aad(const uint8_t *frame, uint8_t aad[20])
{
	aad[0] = frame[0];
	aad[1] = frame[1] & ~(IEEE80211_FC1_RETRY | IEEE80211_FC1_PWR_MGT |
	    IEEE80211_FC1_MORE_DATA);
	memcpy(aad + 2, frame + 4, 18);
}

static void
bip_cmac_mic(const uint8_t *key, size_t keylen, const uint8_t *frame,
    size_t len, uint8_t *mic)
{
	struct cmac_state s = {0};
	uint8_t aad[20], subkey[CMAC_BLOCK] = {0}, zero[CMAC_BLOCK] = {0};
	size_t miclen = keylen == 16 ? 8 : 16;

	rijndael_set_key(&s.aes, key, keylen * 8);
	bip_aad(frame, aad);
	cmac_update(&s, aad, sizeof(aad));
	cmac_update(&s, frame + MGT_HDRLEN, len - MGT_HDRLEN - miclen);
	cmac_update(&s, zero, miclen);

	rijndael_encrypt(&s.aes, zero, subkey);
	cmac_double(subkey);
	if (s.used != CMAC_BLOCK) {
		cmac_double(subkey);
		s.block[s.used++] = 0x80;
		memset(s.block + s.used, 0, CMAC_BLOCK - s.used);
	}
	cmac_xor(s.block, subkey);
	cmac_xor(s.block, s.chain);
	rijndael_encrypt(&s.aes, s.block, mic);
	explicit_bzero(&s, sizeof(s));
	explicit_bzero(subkey, sizeof(subkey));
}

static void
bip_gmac_mic(const uint8_t *key, size_t keylen, const uint8_t *frame,
    size_t len, uint8_t *mic)
{
	struct aes_gmac_ctx ctx;
	uint8_t aad[20], nonce[12], block[GMAC_BLOCK_LEN];
	const uint8_t zero[GMAC_BLOCK_LEN] = {0};
	const uint8_t *body = frame + MGT_HDRLEN;
	const uint8_t *ipn = frame + len - GMAC_DIGEST_LEN - 6;
	size_t remaining = len - MGT_HDRLEN - GMAC_DIGEST_LEN;
	size_t whole;

	memcpy(nonce, frame + 10, 6);
	for (unsigned int i = 0; i < 6; i++)
		nonce[6 + i] = ipn[5 - i];
	AES_GMAC_Init(&ctx);
	AES_GMAC_Setkey(&ctx, key, keylen);
	AES_GMAC_Reinit(&ctx, nonce, sizeof(nonce));
	bip_aad(frame, aad);
	/*
	 * GHASH pads partial updates, so keep the AAD and body contiguous
	 * across the first two blocks. Every accepted robust frame has at
	 * least two body bytes and the ten-byte MMIE prefix before the MIC.
	 */
	AES_GMAC_Update(&ctx, aad, GMAC_BLOCK_LEN);
	memcpy(block, aad + GMAC_BLOCK_LEN, 4);
	memcpy(block + 4, body, 12);
	AES_GMAC_Update(&ctx, block, sizeof(block));
	body += 12;
	remaining -= 12;
	whole = rounddown(remaining, GMAC_BLOCK_LEN);
	AES_GMAC_Update(&ctx, body, whole);
	remaining -= whole;
	if (remaining != 0) {
		memset(block, 0, sizeof(block));
		memcpy(block, body + whole, remaining);
		AES_GMAC_Update(&ctx, block, sizeof(block));
	}
	/* The entire 16-byte MIC is zeroed in the authenticated data. */
	AES_GMAC_Update(&ctx, zero, sizeof(zero));
	memset(block, 0, sizeof(block));
	be64enc(block, (uint64_t)(sizeof(aad) + len - MGT_HDRLEN) * 8);
	AES_GMAC_Update(&ctx, block, sizeof(block));
	AES_GMAC_Final(mic, &ctx);
	explicit_bzero(&ctx, sizeof(ctx));
}

static void
bip_mic(uint8_t cipher, const uint8_t *key, size_t keylen,
    const uint8_t *frame, size_t len, uint8_t *mic)
{
	if (cipher == RSN_CSE_BIP_GMAC_128 || cipher == RSN_CSE_BIP_GMAC_256)
		bip_gmac_mic(key, keylen, frame, len, mic);
	else
		bip_cmac_mic(key, keylen, frame, len, mic);
}

static bool
group_frame(const uint8_t *frame, size_t len)
{
	return (len >= MGT_HDRLEN + 2 && (frame[4] & 1) != 0 &&
	    (frame[1] & (IEEE80211_FC1_DIR_MASK | IEEE80211_FC1_PROTECTED |
	    IEEE80211_FC1_MORE_FRAG)) == 0 && (frame[22] & IEEE80211_SEQ_FRAG_MASK) == 0 &&
	    ieee80211_pmf_robust(frame, len));
}

size_t
ieee80211_bip_mmie_len(uint8_t cipher)
{
	if (cipher == RSN_CSE_BIP_CMAC_128)
		return (IEEE80211_BIP_MMIE_128);
	return (ieee80211_bip_keylen(cipher) != 0 ? IEEE80211_BIP_MMIE_256 : 0);
}

bool
ieee80211_bip_sign_cipher(uint8_t cipher, const uint8_t *key, size_t keylen,
    uint16_t id, uint64_t ipn, uint8_t *frame, size_t *len, size_t capacity)
{
	size_t mmie = ieee80211_bip_mmie_len(cipher);
	uint8_t mic[CMAC_BLOCK], *p;

	if (key == NULL || frame == NULL || len == NULL || mmie == 0 ||
	    keylen != ieee80211_bip_keylen(cipher) ||
	    id < IEEE80211_IGTK_FIRST || id >= IEEE80211_IGTK_FIRST + IEEE80211_IGTK_COUNT ||
	    ipn == 0 || ipn > IEEE80211_BIP_IPN_MAX || *len > capacity ||
	    mmie > capacity - *len || !group_frame(frame, *len))
		return (false);
	p = frame + *len;
	p[0] = IEEE80211_BIP_MMIE_ID;
	p[1] = mmie - 2;
	le16enc(p + 2, id);
	for (unsigned int i = 0; i < 6; i++)
		p[4 + i] = ipn >> (8 * i);
	*len += mmie;
	bip_mic(cipher, key, keylen, frame, *len, mic);
	memcpy(p + 10, mic, mmie - 10);
	explicit_bzero(mic, sizeof(mic));
	return (true);
}

bool
ieee80211_bip_sign(const uint8_t *key, size_t keylen, uint16_t id, uint64_t ipn,
    uint8_t *frame, size_t *len, size_t capacity)
{
	return (ieee80211_bip_sign_cipher(keylen == 16 ? RSN_CSE_BIP_CMAC_128 :
	    RSN_CSE_BIP_CMAC_256, key, keylen, id, ipn, frame, len, capacity));
}

bool
ieee80211_bip_install_cipher(struct ieee80211_bip_key *key, uint8_t cipher,
    const uint8_t *data, size_t len, uint64_t ipn)
{
	if (key == NULL || data == NULL || len == 0 ||
	    len != ieee80211_bip_keylen(cipher) ||
	    ipn > IEEE80211_BIP_IPN_MAX)
		return (false);
	if (key->cipher == cipher && key->keylen == len &&
	    timingsafe_bcmp(key->key, data, len) == 0) {
		/* A retransmitted key install must never lower the replay floor. */
		key->rx_ipn = MAX(key->rx_ipn, ipn);
		return (true);
	}
	explicit_bzero(key, sizeof(*key));
	key->cipher = cipher;
	memcpy(key->key, data, len);
	key->keylen = len;
	key->rx_ipn = ipn;
	return (true);
}

bool
ieee80211_bip_install(struct ieee80211_bip_key *key, const uint8_t *data,
    size_t len, uint64_t ipn)
{
	return (ieee80211_bip_install_cipher(key, len == 16 ?
	    RSN_CSE_BIP_CMAC_128 : RSN_CSE_BIP_CMAC_256, data, len, ipn));
}

bool
ieee80211_bip_verify(struct ieee80211_bip_key *key, uint16_t id,
    const uint8_t *frame, size_t len)
{
	size_t mmie;
	uint64_t ipn = 0;
	uint8_t mic[CMAC_BLOCK];
	const uint8_t *p;
	bool valid;

	if (key == NULL || frame == NULL ||
	    (mmie = ieee80211_bip_mmie_len(key->cipher)) == 0 ||
	    key->keylen != ieee80211_bip_keylen(key->cipher) ||
	    id < IEEE80211_IGTK_FIRST || id >= IEEE80211_IGTK_FIRST + IEEE80211_IGTK_COUNT ||
	    len < MGT_HDRLEN + 2 + mmie || !group_frame(frame, len))
		return (false);
	p = frame + len - mmie;
	if (p[0] != IEEE80211_BIP_MMIE_ID || p[1] != mmie - 2 || le16dec(p + 2) != id)
		return (false);
	for (unsigned int i = 0; i < 6; i++)
		ipn |= (uint64_t)p[4 + i] << (8 * i);
	if (ipn <= key->rx_ipn)
		return (false);
	bip_mic(key->cipher, key->key, key->keylen, frame, len, mic);
	valid = timingsafe_bcmp(mic, p + 10, mmie - 10) == 0;
	explicit_bzero(mic, sizeof(mic));
	if (valid)
		key->rx_ipn = ipn;
	return (valid);
}
