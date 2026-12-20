/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2017 Adrian Chadd <adrian@FreeBSD.org>
 * Copyright (c) 2026 Denis Lemire
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions
 * are met:
 * 1. Redistributions of source code must retain the above copyright
 *    notice, this list of conditions and the following disclaimer.
 * 2. Redistributions in binary form must reproduce the above copyright
 *    notice, this list of conditions and the following disclaimer in the
 *    documentation and/or other materials provided with the distribution.
 *
 * THIS SOFTWARE IS PROVIDED BY THE AUTHOR ``AS IS'' AND ANY EXPRESS OR
 * IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES
 * OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED.
 * IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY DIRECT, INDIRECT,
 * INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT
 * NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
 * DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
 * THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 * (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF
 * THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */

#include <sys/param.h>
#include <sys/errno.h>
#ifdef _KERNEL
#include <sys/systm.h>
#include <sys/malloc.h>
#include <sys/endian.h>
#include <sys/socket.h>

#include <net/if.h>
#include <net/if_var.h>
#include <net/if_media.h>
#include <net/ethernet.h>
#else
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#endif

#include <net80211/ieee80211.h>
#ifdef _KERNEL
#include <net80211/ieee80211_var.h>
#endif
#include <net80211/ieee80211_he.h>

size_t
ieee80211_eht_mcs_size(uint8_t he_widths, uint8_t eht_phy0, bool from_ap)
{
	size_t count = 0;

	if (he_widths & IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_40MHZ_IN_2G)
		return (3);
	if (he_widths & IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_40MHZ_80MHZ_IN_5G)
		count += 3;
	if (he_widths & IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_160MHZ_IN_5G)
		count += 3;
	if (eht_phy0 & 0x02)	/* 320 MHz in the 6 GHz band */
		count += 3;
	return (count != 0 ? count : from_ap ? 3 : 4);
}

size_t
ieee80211_eht_ppe_size(const uint8_t *ppe)
{
	unsigned int nss = (ppe[0] & 0xf) + 1;
	unsigned int ru = (ppe[0] >> 4) | ((ppe[1] & 1) << 4);
	unsigned int nrus = 0;

	for (unsigned int i = 0; i < 5; i++)
		nrus += (ru >> i) & 1;
	if (nrus == 0 || nss > 8)
		return (0);
	/* Nine header bits, then a pair of 3-bit thresholds per NSS/RU. */
	return ((9 + nss * nrus * 6 + 7) / 8);
}

static bool
eht_mcs_valid(const uint8_t *mcs, size_t size)
{
	for (size_t i = 0; i < size; i++)
		if ((mcs[i] & 0xf) > 8 || (mcs[i] >> 4) > 8)
			return (false);
	return (true);
}

/* Test for a single aligned block of disabled 20 MHz subchannels. */
static bool
eht_punctured_block(uint16_t bitmap, unsigned int nsub)
{
	unsigned int block = (1U << nsub) - 1;

	for (unsigned int i = 0; i < 16; i += nsub)
		if (bitmap == (block << i))
			return (true);
	return (false);
}

/* EHT operation puncturing patterns, independent of the primary channel. */
bool
ieee80211_eht_puncturing_valid(unsigned int bandwidth, uint16_t bitmap)
{
	if (bitmap == 0)
		return (true);
	switch (bandwidth) {
	case 80:
		return (bitmap <= 0xf && powerof2(bitmap));
	case 160:
		return (bitmap <= 0xff && (powerof2(bitmap) ||
		    eht_punctured_block(bitmap, 2)));
	case 320:
		/* 40 MHz, 80 MHz, or an outer 80 MHz plus a separate 40 MHz. */
		return (eht_punctured_block(bitmap, 2) ||
		    eht_punctured_block(bitmap, 4) ||
		    ((bitmap & 0xf) == 0xf && eht_punctured_block(bitmap & 0xfff0, 2)) ||
		    ((bitmap & 0xf000) == 0xf000 && eht_punctured_block(bitmap & 0xfff, 2)));
	default:
		return (false);
	}
}

int
ieee80211_parse_ehtcap(const uint8_t *ie, size_t len, uint8_t he_widths,
    bool from_ap, struct net80211_eht_cap *out)
{
	struct net80211_eht_cap cap = {0};
	const uint8_t *pos;
	size_t ie_len, mcs_len, ppe_len = 0, fixed = 3 + sizeof(cap.mac) + sizeof(cap.phy);

	if (out == NULL)
		return (EINVAL);
	memset(out, 0, sizeof(*out));
	if (ie == NULL || len < 3)
		return (EINVAL);
	if (ie[0] != IEEE80211_ELEMID_EXTFIELD || ie[2] != IEEE80211_ELEMID_EXT_EHT_CAPA)
		return (EINVAL);
	ie_len = (size_t)ie[1] + 2;
	if (ie_len > len || ie_len < fixed)
		return (EMSGSIZE);
	memcpy(cap.mac, ie + 3, sizeof(cap.mac));
	memcpy(cap.phy, ie + 3 + sizeof(cap.mac), sizeof(cap.phy));
	mcs_len = ieee80211_eht_mcs_size(he_widths, cap.phy[0], from_ap);
	if (ie_len - fixed < mcs_len)
		return (EMSGSIZE);
	pos = ie + fixed;
	if (!eht_mcs_valid(pos, mcs_len))
		return (EINVAL);
	memcpy(cap.mcs, pos, mcs_len);
	cap.mcs_len = mcs_len;
	pos += mcs_len;
	if ((cap.phy[5] & 0x08) != 0) {
		if (ie_len - fixed - mcs_len < 2)
			return (EMSGSIZE);
		ppe_len = ieee80211_eht_ppe_size(pos);
		if (ppe_len == 0 || ppe_len > sizeof(cap.ppe))
			return (EINVAL);
		if (ie_len - fixed - mcs_len < ppe_len)
			return (EMSGSIZE);
		memcpy(cap.ppe, pos, ppe_len);
		cap.ppe_len = ppe_len;
	}
	if (ie_len != fixed + mcs_len + ppe_len)
		return (EINVAL);
	*out = cap;
	return (0);
}

int
ieee80211_encode_ehtcap(const struct net80211_eht_cap *cap, uint8_t *ie,
    size_t len, size_t *written)
{
	size_t n, fixed = 3 + sizeof(cap->mac) + sizeof(cap->phy);

	if (written == NULL)
		return (EINVAL);
	*written = 0;
	if (cap == NULL || (cap->mcs_len != 3 && cap->mcs_len != 4 &&
	    cap->mcs_len != 6 && cap->mcs_len != 9) ||
	    !eht_mcs_valid(cap->mcs, cap->mcs_len) || cap->ppe_len > sizeof(cap->ppe) ||
	    ((cap->phy[5] & 0x08) != 0 ? cap->ppe_len == 0 ||
	    cap->ppe_len != ieee80211_eht_ppe_size(cap->ppe) : cap->ppe_len != 0))
		return (EINVAL);
	n = fixed + cap->mcs_len + cap->ppe_len;
	if (ie == NULL || len < n)
		return (EMSGSIZE);
	ie[0] = IEEE80211_ELEMID_EXTFIELD;
	ie[1] = n - 2;
	ie[2] = IEEE80211_ELEMID_EXT_EHT_CAPA;
	memcpy(ie + 3, cap->mac, sizeof(cap->mac));
	memcpy(ie + 3 + sizeof(cap->mac), cap->phy, sizeof(cap->phy));
	memcpy(ie + fixed, cap->mcs, cap->mcs_len);
	memcpy(ie + fixed + cap->mcs_len, cap->ppe, cap->ppe_len);
	*written = n;
	return (0);
}

int
ieee80211_parse_ehtoper(const uint8_t *ie, size_t len,
    struct net80211_eht_operation *out)
{
	struct net80211_eht_operation op = {0};
	uint8_t params;
	size_t required = 8, ie_len;

	if (out == NULL)
		return (EINVAL);
	memset(out, 0, sizeof(*out));
	if (ie == NULL || len < 3 || ie[0] != IEEE80211_ELEMID_EXTFIELD ||
	    ie[2] != IEEE80211_ELEMID_EXT_EHT_OPER)
		return (EINVAL);
	ie_len = (size_t)ie[1] + 2;
	if (ie_len > len || ie_len < required)
		return (EMSGSIZE);
	params = ie[3];
	if ((params & 2) != 0 && (params & 1) == 0)
		return (EINVAL);
	if (!eht_mcs_valid(ie + 4, sizeof(op.basic)))
		return (EINVAL);
	memcpy(op.basic, ie + 4, sizeof(op.basic));
	if ((params & 1) != 0) {
		required += 3 + ((params & 2) != 0 ? 2 : 0);
		if (ie_len < required)
			return (EMSGSIZE);
		op.has_info = true;
		op.width = ie[8] & 7;
		if (op.width > 4)
			return (EINVAL);
		op.center0 = ie[9];
		op.center1 = ie[10];
		if ((params & 2) != 0)
			op.punctured = ie[11] | (uint16_t)ie[12] << 8;
		if (!ieee80211_eht_puncturing_valid(20U << op.width, op.punctured))
			return (EINVAL);
	}
	if (ie_len != required)
		return (EINVAL);
	*out = op;
	return (0);
}

int
ieee80211_parse_hecap(const uint8_t *ie, size_t len,
    struct net80211_he_cap *out)
{
	struct net80211_he_cap cap;
	const uint8_t *pos, *end;
	size_t ie_len, mcs_len, ppe_len;
	unsigned int i, nss, nrus, ru_mask;
	uint8_t widths;

	if (out == NULL)
		return (EINVAL);
	memset(out, 0, sizeof(*out));
	if (ie == NULL)
		return (EINVAL);
	if (len < 3)
		return (EMSGSIZE);
	if (ie[0] != IEEE80211_ELEMID_EXTFIELD ||
	    ie[2] != IEEE80211_ELEMID_EXT_HE_CAPA)
		return (EINVAL);
	ie_len = (size_t)ie[1] + 2;
	if (ie_len > len || ie_len < 3 + sizeof(cap.he_cap_elem) + 4)
		return (EMSGSIZE);

	memset(&cap, 0, sizeof(cap));
	memset(&cap.he_mcs_nss_supp, 0xff, sizeof(cap.he_mcs_nss_supp));
	memcpy(&cap.he_cap_elem, ie + 3, sizeof(cap.he_cap_elem));
	widths = cap.he_cap_elem.phy_cap_info[0];
	mcs_len = 4;
	if (widths & IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_160MHZ_IN_5G)
		mcs_len += 4;
	if (widths & IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_80PLUS80_MHZ_IN_5G)
		mcs_len += 4;
	pos = ie + 3 + sizeof(cap.he_cap_elem);
	end = ie + ie_len;
	if ((size_t)(end - pos) < mcs_len)
		return (EMSGSIZE);

	/* Copy each compact wire tuple into its normalized bandwidth slot. */
	memcpy(&cap.he_mcs_nss_supp.rx_mcs_80, pos, 4);
	pos += 4;
	if (widths & IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_160MHZ_IN_5G) {
		memcpy(&cap.he_mcs_nss_supp.rx_mcs_160, pos, 4);
		pos += 4;
	}
	if (widths &
	    IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_80PLUS80_MHZ_IN_5G) {
		memcpy(&cap.he_mcs_nss_supp.rx_mcs_80p80, pos, 4);
		pos += 4;
	}

	if (cap.he_cap_elem.phy_cap_info[6] &
	    IEEE80211_HE_PHY_CAP6_PPE_THRESHOLD_PRESENT) {
		if (pos == end)
			return (EMSGSIZE);
		/* 7 header bits, then two 3-bit thresholds per NSS/RU pair. */
		nss = (pos[0] & 7) + 1;
		ru_mask = (pos[0] >> 3) & 15;
		nrus = 0;
		for (i = 0; i < 4; i++)
			nrus += (ru_mask >> i) & 1;
		if (nrus == 0)
			return (EINVAL);
		ppe_len = (7 + nss * nrus * 6 + 7) / 8;
		if (ppe_len > sizeof(cap.ppe_thres) ||
		    (size_t)(end - pos) < ppe_len)
			return (EMSGSIZE);
		memcpy(cap.ppe_thres, pos, ppe_len);
	}
	cap.has_he = true;
	*out = cap;
	return (0);
}

/* Serialize only fields whose presence is advertised by the PHY flags. */
int
ieee80211_encode_hecap(const struct net80211_he_cap *cap, uint8_t *ie,
    size_t len, size_t *written)
{
	uint8_t encoded[3 + sizeof(cap->he_cap_elem) +
	    sizeof(cap->he_mcs_nss_supp) + sizeof(cap->ppe_thres)];
	const uint8_t *maps;
	size_t n, ppe_len;
	unsigned int i, nss, nrus, ru_mask;
	uint8_t widths;

	if (written == NULL)
		return (EINVAL);
	*written = 0;
	if (cap == NULL || (ie == NULL && len != 0))
		return (EINVAL);
	if (!cap->has_he)
		return (ENOTSUP);
	/* NSS 1 must be supported in both mandatory <=80 MHz maps. */
	maps = (const uint8_t *)&cap->he_mcs_nss_supp;
	if ((maps[0] & 3) == IEEE80211_HE_MCS_NOT_SUPPORTED ||
	    (maps[2] & 3) == IEEE80211_HE_MCS_NOT_SUPPORTED)
		return (EINVAL);
	encoded[0] = IEEE80211_ELEMID_EXTFIELD;
	encoded[2] = IEEE80211_ELEMID_EXT_HE_CAPA;
	memcpy(encoded + 3, &cap->he_cap_elem, sizeof(cap->he_cap_elem));
	n = 3 + sizeof(cap->he_cap_elem);
	memcpy(encoded + n, maps, 4);
	n += 4;
	widths = cap->he_cap_elem.phy_cap_info[0];
	if (widths & IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_160MHZ_IN_5G) {
		memcpy(encoded + n, &cap->he_mcs_nss_supp.rx_mcs_160, 4);
		n += 4;
	}
	if (widths &
	    IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_80PLUS80_MHZ_IN_5G) {
		memcpy(encoded + n, &cap->he_mcs_nss_supp.rx_mcs_80p80, 4);
		n += 4;
	}
	if (cap->he_cap_elem.phy_cap_info[6] &
	    IEEE80211_HE_PHY_CAP6_PPE_THRESHOLD_PRESENT) {
		nss = (cap->ppe_thres[0] & 7) + 1;
		ru_mask = (cap->ppe_thres[0] >> 3) & 15;
		nrus = 0;
		for (i = 0; i < 4; i++)
			nrus += (ru_mask >> i) & 1;
		/* An outgoing PPE field must describe at least one RU. */
		if (nrus == 0)
			return (EINVAL);
		ppe_len = (7 + nss * nrus * 6 + 7) / 8;
		if (ppe_len > sizeof(cap->ppe_thres))
			return (EINVAL);
		memcpy(encoded + n, cap->ppe_thres, ppe_len);
		n += ppe_len;
	}
	encoded[1] = n - 2;
	if (ie == NULL) {
		*written = n;
		return (0);
	}
	if (len < n)
		return (EMSGSIZE);
	memcpy(ie, encoded, n);
	*written = n;
	return (0);
}

/*
 * Adapt the existing BSD VHT map intersection to HE's matching two-bit
 * encoding.  Inputs and result are host order.  Pair one endpoint's TX
 * map with the other endpoint's RX map, not two same-direction maps.
 */
uint16_t
ieee80211_he_mcs_intersect(uint16_t tx, uint16_t rx)
{
	uint16_t result;
	unsigned int i, a, b, value;

	result = 0;
	for (i = 0; i < 8; i++) {
		a = (tx >> (2 * i)) & 3;
		b = (rx >> (2 * i)) & 3;
		if (a == IEEE80211_HE_MCS_NOT_SUPPORTED ||
		    b == IEEE80211_HE_MCS_NOT_SUPPORTED)
			value = IEEE80211_HE_MCS_NOT_SUPPORTED;
		else
			value = MIN(a, b);
		result |= value << (2 * i);
	}
	return (result);
}

int
ieee80211_parse_heoper(const uint8_t *ie, size_t len,
    struct ieee80211_he_operation *out)
{
	size_t ie_len, needed;
	uint32_t params;

	if (out == NULL)
		return (EINVAL);
	memset(out, 0, sizeof(*out));
	if (ie == NULL)
		return (EINVAL);
	if (len < 3)
		return (EMSGSIZE);
	if (ie[0] != IEEE80211_ELEMID_EXTFIELD ||
	    ie[2] != IEEE80211_ELEMID_EXT_HE_OPER)
		return (EINVAL);
	ie_len = (size_t)ie[1] + 2;
	needed = 3 + sizeof(*out);
	if (ie_len > len || ie_len < needed)
		return (EMSGSIZE);
	params = (uint32_t)ie[3] | ((uint32_t)ie[4] << 8) |
	    ((uint32_t)ie[5] << 16);
	/* Optional field flags/lengths match the native ifconfig HE decoder. */
	if (params & (1U << 14))
		needed += 3;	/* VHT operation information */
	if (params & (1U << 15))
		needed += 1;	/* Max Co-Hosted BSSID Indicator */
	if (params & (1U << 17))
		needed += 5;	/* 6 GHz operation information */
	if (ie_len < needed)
		return (EMSGSIZE);
	memcpy(out, ie + 3, sizeof(*out));
	return (0);
}

bool
ieee80211_he_mcs_supports_basic(uint16_t supported, uint16_t basic)
{
	unsigned int i, have, need;

	for (i = 0; i < 8; i++) {
		need = (basic >> (2 * i)) & 3;
		/* In a basic set, 3 means this NSS is not required. */
		if (need == 3)
			continue;
		have = (supported >> (2 * i)) & 3;
		if (have == IEEE80211_HE_MCS_NOT_SUPPORTED || have < need)
			return (false);
	}
	return (true);
}

#ifdef _KERNEL
CTASSERT(offsetof(struct ieee80211_node, ni_spare) -
    offsetof(struct ieee80211_node, ni_he) == sizeof(uint64_t));
CTASSERT(offsetof(struct ieee80211com, ic_spare) -
    offsetof(struct ieee80211com, ic_get_hecap) == 2 * sizeof(uint64_t));

int
ieee80211_get_hecap(struct ieee80211vap *vap,
    const struct ieee80211_channel *chan, struct net80211_he_cap *out)
{
	struct ieee80211com *ic;
	int error;

	if (out == NULL)
		return (EINVAL);
	memset(out, 0, sizeof(*out));
	if (vap == NULL || vap->iv_ic == NULL || chan == NULL ||
	    chan == IEEE80211_CHAN_ANYC)
		return (EINVAL);
	ic = vap->iv_ic;
	if (ic->ic_get_hecap == NULL)
		return (ENOTSUP);
	error = ic->ic_get_hecap(vap, chan, out);
	if (error == 0 && !out->has_he)
		error = ENOTSUP;
	if (error != 0)
		memset(out, 0, sizeof(*out));
	return (error);
}

static size_t
he_ie_available(const struct ieee80211_ies *ies, const uint8_t *ie)
{
	uintptr_t offset;

	if (ie == NULL || ies->data == NULL || ies->len <= 0 ||
	    (uintptr_t)ie < (uintptr_t)ies->data)
		return (0);
	offset = (uintptr_t)ie - (uintptr_t)ies->data;
	if (offset > (size_t)ies->len)
		return (0);
	return ((size_t)ies->len - offset);
}

/*
 * Construct a 2.4 or 5 GHz station candidate, in the peer's RX/TX perspective.
 * This validates metadata and rate constraints only.  It does not establish
 * that HE was advertised or negotiated, and changes no node/driver flags.
 */
int
ieee80211_he_prepare_peer(struct ieee80211_node *ni,
    struct net80211_he_cap *peer, struct ieee80211_he_operation *oper)
{
	struct net80211_he_cap local;
	uint16_t peer_rx, peer_tx, basic;
	int error;

	if (peer == NULL || oper == NULL)
		return (EINVAL);
	memset(peer, 0, sizeof(*peer));
	memset(oper, 0, sizeof(*oper));
	if (ni == NULL || ni->ni_vap == NULL || ni->ni_chan == NULL ||
	    ni->ni_chan == IEEE80211_CHAN_ANYC)
		return (EINVAL);
	if (ni->ni_vap->iv_opmode != IEEE80211_M_STA ||
	    (!IEEE80211_IS_CHAN_5GHZ(ni->ni_chan) &&
	    !IEEE80211_IS_CHAN_2GHZ(ni->ni_chan)))
		return (ENOTSUP);
	error = ieee80211_get_hecap(ni->ni_vap, ni->ni_chan, &local);
	if (error != 0)
		return (error);
	if (ni->ni_ies.hecap_ie == NULL || ni->ni_ies.heoper_ie == NULL)
		return (ENOENT);
	error = ieee80211_parse_hecap(ni->ni_ies.hecap_ie,
	    he_ie_available(&ni->ni_ies, ni->ni_ies.hecap_ie), peer);
	if (error != 0)
		goto fail;
	error = ieee80211_parse_heoper(ni->ni_ies.heoper_ie,
	    he_ie_available(&ni->ni_ies, ni->ni_ies.heoper_ie), oper);
	if (error != 0)
		goto fail;
	peer_rx = ieee80211_he_mcs_intersect(
	    le16toh(local.he_mcs_nss_supp.tx_mcs_80),
	    le16toh(peer->he_mcs_nss_supp.rx_mcs_80));
	peer_tx = ieee80211_he_mcs_intersect(
	    le16toh(peer->he_mcs_nss_supp.tx_mcs_80),
	    le16toh(local.he_mcs_nss_supp.rx_mcs_80));
	basic = le16toh(oper->he_mcs_nss_set);
	if ((peer_rx & 3) == IEEE80211_HE_MCS_NOT_SUPPORTED ||
	    (peer_tx & 3) == IEEE80211_HE_MCS_NOT_SUPPORTED ||
	    !ieee80211_he_mcs_supports_basic(peer_rx, basic) ||
	    !ieee80211_he_mcs_supports_basic(peer_tx, basic)) {
		error = ENOTSUP;
		goto fail;
	}
	peer->he_mcs_nss_supp.rx_mcs_80 = htole16(peer_rx);
	peer->he_mcs_nss_supp.tx_mcs_80 = htole16(peer_tx);
	/* Limit the initial candidate to bandwidths at or below 80 MHz. */
	peer->he_cap_elem.phy_cap_info[0] &= local.he_cap_elem.phy_cap_info[0] &
	    (IEEE80211_IS_CHAN_2GHZ(ni->ni_chan) ?
	    IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_40MHZ_IN_2G :
	    IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_40MHZ_80MHZ_IN_5G);
	peer->he_mcs_nss_supp.rx_mcs_160 = 0xffff;
	peer->he_mcs_nss_supp.tx_mcs_160 = 0xffff;
	peer->he_mcs_nss_supp.rx_mcs_80p80 = 0xffff;
	peer->he_mcs_nss_supp.tx_mcs_80p80 = 0xffff;
	return (0);
fail:
	memset(peer, 0, sizeof(*peer));
	memset(oper, 0, sizeof(*oper));
	return (error);
}
static void
he_state_reset(struct ieee80211_he_state *state)
{

	memset(&state->local, 0, sizeof(state->local));
	memset(&state->peer, 0, sizeof(state->peer));
	memset(&state->oper, 0, sizeof(state->oper));
	state->freq = 0;
	state->advertised = state->negotiated = false;
	memset(&state->eht_local, 0, sizeof(state->eht_local));
	memset(&state->eht_peer, 0, sizeof(state->eht_peer));
	state->eht_advertised = state->eht_negotiated = false;
}

void
ieee80211_he_node_cleanup(struct ieee80211_node *ni)
{

	ni->ni_flags &= ~(IEEE80211_NODE_HE | IEEE80211_NODE_EHT);
	if (ni->ni_he != NULL) {
		mtx_lock(&ni->ni_he->lock);
		he_state_reset(ni->ni_he);
		mtx_unlock(&ni->ni_he->lock);
	}
}

/* Keep storage across association cleanup; free it on final node release. */
void
ieee80211_he_node_free(struct ieee80211_node *ni)
{

	if (ni->ni_he != NULL) {
		mtx_destroy(&ni->ni_he->lock);
		IEEE80211_FREE(ni->ni_he, M_80211_NODE);
		ni->ni_he = NULL;
	}
}

int
ieee80211_he_get_state(struct ieee80211_node *ni,
    struct ieee80211_he_state *out)
{
	struct ieee80211_he_state *state;
	int error;

	memset(out, 0, sizeof(*out));
	state = ni->ni_he;
	if (state == NULL)
		return (ENOENT);
	mtx_lock(&state->lock);
	error = ENOENT;
	if ((ni->ni_flags & IEEE80211_NODE_HE) && state->negotiated) {
		out->local = state->local;
		out->peer = state->peer;
		out->oper = state->oper;
		out->freq = state->freq;
		out->advertised = state->advertised;
		out->negotiated = state->negotiated;
		out->eht_local = state->eht_local;
		out->eht_peer = state->eht_peer;
		out->eht_advertised = state->eht_advertised;
		out->eht_negotiated = state->eht_negotiated;
		error = 0;
	}
	mtx_unlock(&state->lock);
	return (error);
}

bool
ieee80211_he_was_advertised(struct ieee80211_node *ni)
{
	bool advertised;

	if (ni->ni_he == NULL)
		return (false);
	mtx_lock(&ni->ni_he->lock);
	advertised = ni->ni_he->advertised;
	mtx_unlock(&ni->ni_he->lock);
	return (advertised);
}

void
ieee80211_he_request_advertised(struct ieee80211_node *ni)
{

	KASSERT(ni->ni_he != NULL, ("HE request without prepared state"));
	mtx_lock(&ni->ni_he->lock);
	ni->ni_he->advertised = true;
	mtx_unlock(&ni->ni_he->lock);
}

/* Initial native policy: no host HTC, TWT, BSR, OMI or OPS procedures. */
static void
he_sta_policy(struct net80211_he_cap *cap, const struct ieee80211_channel *chan)
{
	uint8_t *mac;

	mac = cap->he_cap_elem.mac_cap_info;
	mac[0] = 0;
	/* Retain the hardware's required trigger processing padding. */
	mac[1] &= IEEE80211_HE_MAC_CAP1_TF_MAC_PAD_DUR_MASK;
	mac[2] = 0;
	mac[3] = 0;
	mac[4] &= IEEE80211_HE_MAC_CAP4_AMSDU_IN_AMPDU;
	mac[5] &= IEEE80211_HE_MAC_CAP5_HT_VHT_TRIG_FRAME_RX;
	cap->he_cap_elem.phy_cap_info[0] &= IEEE80211_IS_CHAN_2GHZ(chan) ?
	    IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_40MHZ_IN_2G :
	    IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_40MHZ_80MHZ_IN_5G;
	cap->he_mcs_nss_supp.rx_mcs_160 = 0xffff;
	cap->he_mcs_nss_supp.tx_mcs_160 = 0xffff;
	cap->he_mcs_nss_supp.rx_mcs_80p80 = 0xffff;
	cap->he_mcs_nss_supp.tx_mcs_80p80 = 0xffff;
}

int
ieee80211_he_prepare_request(struct ieee80211_node *ni, uint8_t *ie,
    size_t len, size_t *written)
{
	struct net80211_he_cap local, peer;
	struct ieee80211_he_operation oper;
	struct ieee80211_he_state *state;
	uint8_t encoded[IEEE80211_HE_CAP_IE_MAX];
	size_t n;
	int error;

	if (written == NULL)
		return (EINVAL);
	*written = 0;
	if (ni == NULL || ni->ni_vap == NULL || ie == NULL || ni->ni_chan == NULL ||
	    ni->ni_chan == IEEE80211_CHAN_ANYC)
		return (EINVAL);
	ieee80211_he_node_cleanup(ni);
	if (!(ni->ni_vap->iv_flags_ext & IEEE80211_FEXT_HE) ||
	    !(ni->ni_vap->iv_flags_ht & IEEE80211_FHT_HT) ||
	    !IEEE80211_IS_CHAN_HT(ni->ni_chan) ||
	    ni->ni_ies.wme_ie == NULL || ni->ni_ies.htcap_ie == NULL ||
	    (IEEE80211_IS_CHAN_5GHZ(ni->ni_chan) &&
	    (!(ni->ni_vap->iv_vht_flags & IEEE80211_FVHT_VHT) ||
	    !IEEE80211_IS_CHAN_VHT(ni->ni_chan) ||
	    ni->ni_ies.vhtcap_ie == NULL)))
		return (ENOTSUP);
	/* Require a valid HE AP and compatible basic MCS before advertising. */
	error = ieee80211_he_prepare_peer(ni, &peer, &oper);
	if (error != 0)
		return (error);
	error = ieee80211_get_hecap(ni->ni_vap, ni->ni_chan, &local);
	if (error != 0)
		return (error);
	if (IEEE80211_IS_CHAN_VHT160(ni->ni_chan) ||
	    IEEE80211_IS_CHAN_VHT80P80(ni->ni_chan))
		return (ENOTSUP);
	he_sta_policy(&local, ni->ni_chan);
	error = ieee80211_encode_hecap(&local, encoded, sizeof(encoded), &n);
	if (error != 0)
		return (error);
	if (n > len)
		return (EMSGSIZE);
	state = ni->ni_he;
	if (state == NULL) {
		state = IEEE80211_MALLOC(sizeof(*state), M_80211_NODE,
		    IEEE80211_M_NOWAIT | IEEE80211_M_ZERO);
		if (state == NULL)
			return (ENOMEM);
		mtx_init(&state->lock, "80211 HE state", NULL, MTX_DEF);
		ni->ni_he = state;
	}
	mtx_lock(&state->lock);
	state->local = local;
	state->freq = ni->ni_chan->ic_freq;
	mtx_unlock(&state->lock);
	memcpy(ie, encoded, n);
	*written = n;
	return (0);
}

/* Find a unique, bounded extension element within an owned or received IE list. */
static const uint8_t *
eht_find_ie(const uint8_t *ies, size_t len, uint8_t id)
{
	const uint8_t *found = NULL;

	while (len >= 2) {
		size_t n = (size_t)ies[1] + 2;
		if (n > len)
			return (NULL);
		if (ies[0] == IEEE80211_ELEMID_EXTFIELD && n >= 3 && ies[2] == id) {
			if (found != NULL)
				return (NULL);
			found = ies;
		}
		ies += n;
		len -= n;
	}
	return (len == 0 ? found : NULL);
}

/* EHT station admission initially handles a single, unpunctured link <=80 MHz. */
static bool
eht_oper_supported(const struct net80211_eht_operation *op)
{
	return ((!op->has_info || op->width <= 2) && op->punctured == 0);
}

static void
eht_limit_width(struct net80211_eht_cap *cap)
{
	/* Remove all 160/320 MHz PHY fields and retain the <=80 MHz map. */
	cap->phy[0] &= ~0x02;
	cap->phy[1] &= 0x03;
	cap->phy[2] &= 0x07;
	cap->phy[3] &= ~0x01;
	cap->phy[6] &= ~0x80;
	cap->phy[7] &= ~(0x04 | 0x08 | 0x20 | 0x40);
	cap->mcs_len = 3;
	memset(cap->mcs + 3, 0, sizeof(cap->mcs) - 3);
}

/* Pair peer RX/TX NSS limits with local TX/RX and the AP basic MCS set. */
static bool
eht_match(struct net80211_eht_cap *peer, const struct net80211_eht_cap *local,
    const struct net80211_eht_operation *op)
{
	for (unsigned int i = 0; i < 3; i++) {
		uint8_t rx = MIN(peer->mcs[i] & 0xf, local->mcs[i] >> 4);
		uint8_t tx = MIN(peer->mcs[i] >> 4, local->mcs[i] & 0xf);
		uint8_t basic = op->basic[i + 1];
		if (rx < (basic & 0xf) || tx < (basic >> 4) ||
		    (i == 0 && (rx == 0 || tx == 0 || rx < (op->basic[0] & 0xf) ||
		    tx < (op->basic[0] >> 4))))
			return (false);
		peer->mcs[i] = rx | (tx << 4);
	}
	return (true);
}

int
ieee80211_eht_prepare_request(struct ieee80211_node *ni, uint8_t *ie, size_t len,
    size_t *written)
{
	struct ieee80211_he_state *state = ni->ni_he;
	struct net80211_he_cap peer_he;
	struct net80211_eht_cap local, peer;
	struct net80211_eht_operation op;
	const uint8_t *cap, *oper;
	uint8_t local_width;
	int error;

	*written = 0;
	if (state == NULL || !(ni->ni_vap->iv_flags_ext & IEEE80211_FEXT_EHT) ||
	    ni->ni_ic->ic_get_ehtcap == NULL || ni->ni_ies.hecap_ie == NULL)
		return (ENOTSUP);
	mtx_lock(&state->lock);
	local_width = state->local.he_cap_elem.phy_cap_info[0];
	mtx_unlock(&state->lock);
	if (local_width == 0)
		return (ENOTSUP);
	cap = eht_find_ie(ni->ni_ies.data, ni->ni_ies.len, IEEE80211_ELEMID_EXT_EHT_CAPA);
	oper = eht_find_ie(ni->ni_ies.data, ni->ni_ies.len, IEEE80211_ELEMID_EXT_EHT_OPER);
	if (cap == NULL || oper == NULL || ieee80211_parse_hecap(ni->ni_ies.hecap_ie,
	    he_ie_available(&ni->ni_ies, ni->ni_ies.hecap_ie), &peer_he) != 0 ||
	    ieee80211_parse_ehtcap(cap, cap[1] + 2, peer_he.he_cap_elem.phy_cap_info[0],
	    true, &peer) != 0 || ieee80211_parse_ehtoper(oper, oper[1] + 2, &op) != 0 ||
	    !eht_oper_supported(&op))
		return (ENOTSUP);
	memset(&local, 0, sizeof(local));
	error = ni->ni_ic->ic_get_ehtcap(ni->ni_vap, ni->ni_chan, &local);
	if (error != 0)
		return (error);
	if (local.mcs_len < 3 || local.mcs_len > sizeof(local.mcs) ||
	    !eht_mcs_valid(local.mcs, local.mcs_len) || local.ppe_len > sizeof(local.ppe) ||
	    /* A wider-band PPE field must be repacked before advertising it. */
	    (local.ppe_len != 0 && ((local.ppe[0] & 0x80) != 0 || (local.ppe[1] & 1) != 0)))
		return (ENOTSUP);
	local.mac[0] &= 0xc0;
	local.mac[1] &= 0x01;
	eht_limit_width(&local);
	eht_limit_width(&peer);
	if (!eht_match(&peer, &local, &op))
		return (ENOTSUP);
	error = ieee80211_encode_ehtcap(&local, ie, len, written);
	if (error != 0)
		return (error);
	mtx_lock(&state->lock);
	state->eht_local = local;
	state->eht_advertised = true;
	mtx_unlock(&state->lock);
	return (0);
}

int
ieee80211_eht_accept_response(struct ieee80211_node *ni, const uint8_t *he, size_t he_len,
    const uint8_t *cap, size_t cap_len, const uint8_t *oper, size_t oper_len, bool malformed)
{
	struct ieee80211_he_state *state = ni->ni_he;
	struct net80211_he_cap peer_he;
	struct net80211_eht_cap peer;
	struct net80211_eht_operation op;
	int error = 0;

	ni->ni_flags &= ~IEEE80211_NODE_EHT;
	if (state == NULL)
		return (0);
	mtx_lock(&state->lock);
	state->eht_negotiated = false;
	if (!state->eht_advertised || !state->negotiated)
		goto out;
	if (cap == NULL && oper == NULL && !malformed)
		goto out;
	if (malformed || ieee80211_parse_hecap(he, he_len, &peer_he) != 0 ||
	    ieee80211_parse_ehtcap(cap, cap_len, peer_he.he_cap_elem.phy_cap_info[0], true, &peer) != 0 ||
	    ieee80211_parse_ehtoper(oper, oper_len, &op) != 0 || !eht_oper_supported(&op)) {
		error = ENOTSUP;
		goto out;
	}
	eht_limit_width(&peer);
	if (!eht_match(&peer, &state->eht_local, &op)) {
		error = ENOTSUP;
		goto out;
	}
	state->eht_peer = peer;
	state->eht_negotiated = true;
	ni->ni_flags |= IEEE80211_NODE_EHT;
out:
	mtx_unlock(&state->lock);
	return (error);
}

int
ieee80211_eht_update_operation(struct ieee80211_node *ni, const uint8_t *ies, size_t len)
{
	struct ieee80211_he_state *state = ni->ni_he;
	struct net80211_eht_operation op;
	struct net80211_eht_cap peer;
	const uint8_t *oper;
	int error = 0;

	if (state == NULL || !(ni->ni_flags & IEEE80211_NODE_EHT))
		return (0);
	oper = eht_find_ie(ies, len, IEEE80211_ELEMID_EXT_EHT_OPER);
	if (oper == NULL)
		return (0);
	if (ieee80211_parse_ehtoper(oper, oper[1] + 2, &op) != 0 || !eht_oper_supported(&op))
		return (ENOTSUP);
	mtx_lock(&state->lock);
	peer = state->eht_peer;
	if (state->eht_negotiated && !eht_match(&peer, &state->eht_local, &op))
		error = ENOTSUP;
	mtx_unlock(&state->lock);
	return (error);
}

int
ieee80211_he_accept_response(struct ieee80211_node *ni,
    const uint8_t *cap_ie, size_t cap_len, const uint8_t *oper_ie,
    size_t oper_len)
{
	struct ieee80211_he_state *state;
	struct net80211_he_cap peer;
	struct ieee80211_he_operation oper;
	uint16_t rx, tx, basic;
	int error;

	ni->ni_flags &= ~(IEEE80211_NODE_HE | IEEE80211_NODE_EHT);
	state = ni->ni_he;
	if (state == NULL)
		return (0);
	mtx_lock(&state->lock);
	error = 0;
	if (!state->advertised)
		goto out;
	state->negotiated = false;
	memset(&state->peer, 0, sizeof(state->peer));
	memset(&state->oper, 0, sizeof(state->oper));
	if (cap_ie == NULL && oper_ie == NULL) {
		he_state_reset(state);
		goto out;
	}
	if (ni->ni_chan == NULL || ni->ni_chan == IEEE80211_CHAN_ANYC ||
	    ni->ni_chan->ic_freq != state->freq ||
	    !(ni->ni_flags & IEEE80211_NODE_QOS) ||
	    !(ni->ni_flags & IEEE80211_NODE_HT) ||
	    (IEEE80211_IS_CHAN_5GHZ(ni->ni_chan) &&
	    !(ni->ni_flags & IEEE80211_NODE_VHT))) {
		error = EINVAL;
		goto out;
	}
	error = ieee80211_parse_hecap(cap_ie, cap_len, &peer);
	if (error != 0)
		goto out;
	error = ieee80211_parse_heoper(oper_ie, oper_len, &oper);
	if (error != 0)
		goto out;
	rx = ieee80211_he_mcs_intersect(
	    le16toh(state->local.he_mcs_nss_supp.tx_mcs_80),
	    le16toh(peer.he_mcs_nss_supp.rx_mcs_80));
	tx = ieee80211_he_mcs_intersect(
	    le16toh(peer.he_mcs_nss_supp.tx_mcs_80),
	    le16toh(state->local.he_mcs_nss_supp.rx_mcs_80));
	basic = le16toh(oper.he_mcs_nss_set);
	if ((rx & 3) == IEEE80211_HE_MCS_NOT_SUPPORTED ||
	    (tx & 3) == IEEE80211_HE_MCS_NOT_SUPPORTED ||
	    !ieee80211_he_mcs_supports_basic(rx, basic) ||
	    !ieee80211_he_mcs_supports_basic(tx, basic)) {
		error = ENOTSUP;
		goto out;
	}
	peer.he_mcs_nss_supp.rx_mcs_80 = htole16(rx);
	peer.he_mcs_nss_supp.tx_mcs_80 = htole16(tx);
	peer.he_cap_elem.phy_cap_info[0] &= state->local.he_cap_elem.phy_cap_info[0];
	peer.he_mcs_nss_supp.rx_mcs_160 = 0xffff;
	peer.he_mcs_nss_supp.tx_mcs_160 = 0xffff;
	peer.he_mcs_nss_supp.rx_mcs_80p80 = 0xffff;
	peer.he_mcs_nss_supp.tx_mcs_80p80 = 0xffff;
	state->peer = peer;
	state->oper = oper;
	state->negotiated = true;
	ni->ni_flags |= IEEE80211_NODE_HE;
	error = 0;
out:
	mtx_unlock(&state->lock);
	return (error);
}
int
ieee80211_he_update_operation(struct ieee80211_node *ni,
    const uint8_t *ie, size_t len)
{
	struct ieee80211_he_operation oper;
	struct ieee80211_he_state *state;
	uint16_t basic;
	int error;

	state = ni->ni_he;
	if (state == NULL)
		return (0);
	mtx_lock(&state->lock);
	error = 0;
	if (!state->negotiated)
		goto out;
	error = ieee80211_parse_heoper(ie, len, &oper);
	if (error != 0)
		goto out;
	basic = le16toh(oper.he_mcs_nss_set);
	if (!ieee80211_he_mcs_supports_basic(
	    le16toh(state->peer.he_mcs_nss_supp.rx_mcs_80), basic) ||
	    !ieee80211_he_mcs_supports_basic(
	    le16toh(state->peer.he_mcs_nss_supp.tx_mcs_80), basic)) {
		error = ENOTSUP;
		goto out;
	}
	state->oper = oper;
	error = 0;
out:
	mtx_unlock(&state->lock);
	return (error);
}
#endif
