/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _NET80211_IEEE80211_PMF_H_
#define _NET80211_IEEE80211_PMF_H_

#include <sys/types.h>
#ifndef _KERNEL
#include <stdbool.h>
#include <stdint.h>
#endif

#define IEEE80211_IGTK_FIRST	4
#define IEEE80211_IGTK_COUNT	2
#define IEEE80211_BIP_IPN_MAX	UINT64_C(0xffffffffffff)
#define IEEE80211_BIP_MMIE_ID	76
#define IEEE80211_BIP_MMIE_128	18
#define IEEE80211_BIP_MMIE_256	26

/* Station SA Query. Times are absolute monotonic microseconds. */
#define IEEE80211_SAQ_RETRY_US	(201 * 1024)
#define IEEE80211_SAQ_MAX_US	(1000 * 1024)
#define IEEE80211_SAQ_SLOTS	5
struct ieee80211_saq_state {
	uint64_t deadline;
	uint64_t next;
	uint64_t inhibit;
	uint16_t ids[IEEE80211_SAQ_SLOTS];
	uint8_t count;
	bool sent;
};

bool ieee80211_saq_start(struct ieee80211_saq_state *, uint64_t, int, uint16_t);
bool ieee80211_saq_request(struct ieee80211_saq_state *, uint64_t, uint16_t);
bool ieee80211_saq_response(struct ieee80211_saq_state *, uint64_t, uint16_t);
bool ieee80211_saq_expired(struct ieee80211_saq_state *, uint64_t);

struct ieee80211_pmf_rsn {
	uint16_t caps;
	uint16_t pmkid_count;
	uint32_t akm_mask, pairwise_mask;
	uint8_t group_cipher;
	uint8_t group_management_cipher;
	bool secure_6ghz;
	bool secure_pairwise;
};

struct ieee80211_bip_key {
	uint8_t key[32];
	uint8_t cipher;
	size_t keylen;
	union {
		uint64_t rx_ipn;	/* station */
		uint64_t tx_ipn;	/* access point */
	};
};

/* Strict RSN IE parsing, including the optional group management cipher. */
bool ieee80211_pmf_parse_rsn(const uint8_t *, size_t, struct ieee80211_pmf_rsn *);
bool ieee80211_pmf_6ghz_match(const struct ieee80211_pmf_rsn *,
    const struct ieee80211_pmf_rsn *);
bool ieee80211_pmf_negotiate(const struct ieee80211_pmf_rsn *,
    const struct ieee80211_pmf_rsn *, bool, bool *);
#define IEEE80211_OWE_MAX_IES	(2 * 257)
bool ieee80211_owe_ies(const uint8_t *, size_t);
bool ieee80211_pmf_robust(const uint8_t *, size_t);
/* Sign or verify a complete, unencrypted group-addressed robust frame. */
bool ieee80211_bip_sign(const uint8_t *, size_t, uint16_t, uint64_t,
    uint8_t *, size_t *, size_t);
bool ieee80211_bip_verify(struct ieee80211_bip_key *, uint16_t,
    const uint8_t *, size_t);
bool ieee80211_bip_install(struct ieee80211_bip_key *, const uint8_t *, size_t, uint64_t);
size_t ieee80211_bip_keylen(uint8_t);
size_t ieee80211_bip_mmie_len(uint8_t);
bool ieee80211_bip_sign_cipher(uint8_t, const uint8_t *, size_t, uint16_t,
    uint64_t, uint8_t *, size_t *, size_t);
bool ieee80211_bip_install_cipher(struct ieee80211_bip_key *, uint8_t,
    const uint8_t *, size_t, uint64_t);

#ifdef _KERNEL
#include <sys/_mutex.h>
struct ieee80211_node;
struct ieee80211vap;
struct ieee80211req_key;
struct mbuf;

struct ieee80211_pmf_state {
	struct mtx lock;
	struct ieee80211_bip_key igtk[IEEE80211_IGTK_COUNT];
	union {
		uint8_t peer[6];	/* station BSSID */
		struct {
			uint8_t cipher;
			uint8_t tx_keyid;
		} ap;
	};
	bool negotiated;
};

void ieee80211_pmf_vattach(struct ieee80211vap *);
void ieee80211_pmf_vdetach(struct ieee80211vap *);
void ieee80211_pmf_reset(struct ieee80211vap *);
bool ieee80211_pmf_associate(struct ieee80211_node *);
void ieee80211_pmf_ap_config(struct ieee80211vap *);
bool ieee80211_pmf_ap_accept(struct ieee80211_node *, const uint8_t *, bool *,
    bool *);
int ieee80211_pmf_sa_query_send(struct ieee80211_node *, bool, uint16_t);
int ieee80211_pmf_group_tx(struct ieee80211vap *, struct mbuf *);
bool ieee80211_pmf_active(struct ieee80211_node *);
bool ieee80211_pmf_robust_mbuf(struct mbuf *);
int ieee80211_pmf_setkey(struct ieee80211vap *, const struct ieee80211req_key *);
int ieee80211_pmf_getkey(struct ieee80211vap *, struct ieee80211req_key *, bool);
int ieee80211_pmf_delkey(struct ieee80211vap *, uint16_t);
bool ieee80211_pmf_group_rx(struct ieee80211_node *, struct mbuf *);
#endif
#endif
