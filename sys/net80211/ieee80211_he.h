/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2026, Denis Lemire
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are met:
 *
 * 1. Redistributions of source code must retain the above copyright notice,
 *    this list of conditions and the following disclaimer.
 *
 * 2. Redistributions in binary form must reproduce the above copyright notice,
 *    this list of conditions and the following disclaimer in the documentation
 *    and/or other materials provided with the distribution.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
 * AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
 * ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
 * LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
 * CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
 * SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
 * INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
 * CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
 * ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
 * POSSIBILITY OF SUCH DAMAGE.
 */

#ifndef _NET80211_IEEE80211_HE_H_
#define _NET80211_IEEE80211_HE_H_

#include <net80211/ieee80211.h>

struct net80211_he_cap;
struct ieee80211_he_operation;

/*
 * Parse one complete HE Capability IE into caller-owned storage.  Input and
 * output must not overlap.  Clear output on failure; unadvertised bandwidth
 * maps are all ones.  This does not negotiate or enable HE operation.
 */
int	ieee80211_parse_hecap(const uint8_t *, size_t,
	    struct net80211_he_cap *);

/*
 * Encode one HE Capability IE from wire-order fields.  With ie == NULL and
 * len == 0, return the required size only.  Input/output must not overlap.
 * On failure, clear written and leave the destination untouched.
 */
int	ieee80211_encode_hecap(const struct net80211_he_cap *, uint8_t *,
	    size_t, size_t *);

/* Host-order maps; pair local TX with peer RX, or peer TX with local RX. */
uint16_t ieee80211_he_mcs_intersect(uint16_t, uint16_t);
bool	ieee80211_he_mcs_supports_basic(uint16_t, uint16_t);

/* Validate optional fields; return fixed fields in wire order. */
int	ieee80211_parse_heoper(const uint8_t *, size_t,
	    struct ieee80211_he_operation *);

struct net80211_he_6ghz_operation {
	uint8_t primary, control, center0, center1, min_rate;
};
int	ieee80211_parse_he_6ghz_oper(const uint8_t *, size_t,
	    struct net80211_he_6ghz_operation *);
int	ieee80211_parse_he6cap(const uint8_t *, size_t, uint16_t *);

struct net80211_6ghz_channel {
	uint16_t width, center_freq, punctured;
	uint8_t power_type;
};

/* Mandatory OFDM rates used internally when a 6 GHz AP omits legacy rates. */
extern const uint8_t ieee80211_6ghz_rates[10];

#ifdef _KERNEL
#include <sys/lock.h>
#include <sys/mutex.h>
#endif

#define	IEEE80211_HE_CAP_IE_MAX	57
#define	IEEE80211_HE_ASSOC_IE_MAX (IEEE80211_HE_CAP_IE_MAX + 5)
#define	IEEE80211_EHT_CAP_IE_MAX	55
#define	IEEE80211_EHT_PPE_MAX	32

/* Normalized EHT capabilities, with compact MCS/NSS and PPE fields. */
struct net80211_eht_cap {
	uint8_t mac[2];
	uint8_t phy[9];
	uint8_t mcs[9];
	uint8_t ppe[IEEE80211_EHT_PPE_MAX];
	uint8_t mcs_len;
	uint8_t ppe_len;
};

struct net80211_eht_operation {
	uint8_t basic[4];
	uint8_t width, center0, center1;
	uint16_t punctured;
	bool has_info;
};

size_t ieee80211_eht_mcs_size(uint8_t, uint8_t, bool);
size_t ieee80211_eht_ppe_size(const uint8_t *);
bool ieee80211_eht_puncturing_valid(unsigned int, uint16_t);
int ieee80211_eht_oper_channel(const struct net80211_eht_operation *,
    unsigned int, unsigned int, unsigned int, bool, uint16_t *);
int ieee80211_eht_limit_width(struct net80211_eht_cap *, unsigned int, bool);
bool ieee80211_eht_match(struct net80211_eht_cap *, const struct net80211_eht_cap *,
    const struct net80211_eht_operation *);
int ieee80211_parse_ehtcap(const uint8_t *, size_t, uint8_t, bool,
    struct net80211_eht_cap *);
int ieee80211_parse_ehtoper(const uint8_t *, size_t, struct net80211_eht_operation *);
int ieee80211_encode_ehtcap(const struct net80211_eht_cap *, uint8_t *, size_t, size_t *);

/* Select the largest aligned, usable portion of a 6 GHz AP channel. */
int	ieee80211_6ghz_channel(const struct net80211_he_6ghz_operation *,
	    const struct net80211_eht_operation *, unsigned int,
	    struct net80211_6ghz_channel *);

#if defined(_KERNEL) || defined(WANT_NET80211)
struct ieee80211_he_state {
	struct net80211_he_cap local;
	struct net80211_he_cap peer;
	struct ieee80211_he_operation oper;
	struct net80211_eht_cap eht_local, eht_peer;
	uint16_t eht_punctured;
	uint16_t eht_width;
	uint16_t eht_center_freq;
	struct net80211_6ghz_channel channel6;
	bool eht_advertised, eht_negotiated;
	uint16_t freq;
	bool advertised;
	bool negotiated;
#ifdef _KERNEL
	struct mtx lock;
#endif
};
#endif /* _KERNEL || WANT_NET80211 */

#ifdef _KERNEL
struct ieee80211vap;
struct ieee80211_channel;
struct ieee80211_node;
struct ieee80211_ies;
int	ieee80211_he_6ghz_admit(struct ieee80211vap *,
	    const struct ieee80211_channel *, const struct ieee80211_ies *);

/* Hardware metadata only; a successful query does not enable HE operation. */
int	ieee80211_get_hecap(struct ieee80211vap *,
	    const struct ieee80211_channel *, struct net80211_he_cap *);
int	ieee80211_he_prepare_peer(struct ieee80211_node *,
	    struct net80211_he_cap *, struct ieee80211_he_operation *);
int	ieee80211_he_update_operation(struct ieee80211_node *,
	    const uint8_t *, size_t);
int	ieee80211_he_get_state(struct ieee80211_node *,
	    struct ieee80211_he_state *);
bool	ieee80211_he_was_advertised(struct ieee80211_node *);
void	ieee80211_he_request_advertised(struct ieee80211_node *);
void	ieee80211_he_node_free(struct ieee80211_node *);
void	ieee80211_he_node_cleanup(struct ieee80211_node *);
int	ieee80211_he_prepare_request(struct ieee80211_node *, uint8_t *,
	    size_t, size_t *);
int	ieee80211_he_accept_response(struct ieee80211_node *,
	    const uint8_t *, size_t, const uint8_t *, size_t, const uint8_t *, size_t);
int	ieee80211_eht_prepare_request(struct ieee80211_node *, uint8_t *, size_t, size_t *);
int	ieee80211_eht_accept_response(struct ieee80211_node *, const uint8_t *, size_t,
	    const uint8_t *, size_t, const uint8_t *, size_t, bool);
int	ieee80211_eht_update_operation(struct ieee80211_node *, const uint8_t *, size_t);
#endif

#endif /* _NET80211_IEEE80211_HE_H_ */
