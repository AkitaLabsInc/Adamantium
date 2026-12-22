/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * RSN element policy shared by the station and wireless diagnostics.
 */
#include <sys/param.h>
#include <sys/endian.h>
#include <net80211/ieee80211.h>
#include "ieee80211_pmf.h"

static bool
rsn_suite(const uint8_t *p)
{
	return (p[0] == 0 && p[1] == 0x0f && p[2] == 0xac);
}

size_t
ieee80211_bip_keylen(uint8_t cipher)
{
	switch (cipher) {
	case RSN_CSE_BIP_CMAC_128:
	case RSN_CSE_BIP_GMAC_128:
		return (16);
	case RSN_CSE_BIP_CMAC_256:
	case RSN_CSE_BIP_GMAC_256:
		return (32);
	default:
		return (0);
	}
}

static bool
secure_cipher(const uint8_t *p)
{
	return (rsn_suite(p) && (p[3] == RSN_CSE_CCMP ||
	    p[3] == RSN_CSE_GCMP_128 || p[3] == RSN_CSE_GCMP_256 ||
	    p[3] == RSN_CSE_CCMP_256));
}

static bool
secure_akm(const uint8_t *p)
{
	if (!rsn_suite(p))
		return (false);
	switch (p[3]) {
	case RSN_ASE_8021X_UNSPEC_SHA256:
	case RSN_ASE_SAE_UNSPEC:
	case RSN_ASE_FT_SAE:
	case RSN_ASE_8021X_SUITE_B_SHA256:
	case RSN_ASE_8021X_SUITE_B_SHA384:
	case RSN_ASE_FT_8021X_SHA384:
	case RSN_ASE_OWE:
		return (true);
	default:
		return (false);
	}
}

bool
ieee80211_pmf_parse_rsn(const uint8_t *ie, size_t len,
    struct ieee80211_pmf_rsn *result)
{
	struct ieee80211_pmf_rsn rsn = {0};
	const uint8_t *p;
	size_t remain, count;
	bool secure;

	if (ie == NULL || result == NULL || len < 4 || ie[0] != IEEE80211_ELEMID_RSN ||
	    (size_t)ie[1] + 2 != len)
		return (false);
	p = ie + 2;
	remain = len - 2;
	if (le16dec(p) != 1)
		return (false);
	p += 2;
	remain -= 2;
	/* Omitted trailing RSN elements use the standard defaults.  None
	 * of these short legacy forms can negotiate management protection. */
	if (remain == 0)
		goto legacy;
	if (remain < 4)
		return (false);
	secure = secure_cipher(p);
	if (rsn_suite(p))
		rsn.group_cipher = p[3];
	p += 4;
	remain -= 4;
	for (unsigned int suite = 0; suite < 2; suite++) {
		if (remain == 0)
			goto legacy;
		if (remain < 2)
			return (false);
		count = le16dec(p);
		p += 2;
		remain -= 2;
		if (count == 0 || count > remain / 4)
			return (false);
		bool valid = true;
		while (count-- != 0) {
			valid &= suite == 0 ? secure_cipher(p) : secure_akm(p);
			if (rsn_suite(p) && p[3] > 0 && p[3] < 32) {
				if (suite == 0)
					rsn.pairwise_mask |= 1U << p[3];
				else
					rsn.akm_mask |= 1U << (p[3] - 1);
			}
			p += 4;
			remain -= 4;
		}
		if (suite == 0)
			rsn.secure_pairwise = valid;
		secure &= valid;
	}
	if (remain != 0) {
		if (remain < 2)
			return (false);
		rsn.caps = le16dec(p);
		p += 2;
		remain -= 2;
	}
	if ((rsn.caps & RSN_CAP_MFP_REQUIRED) != 0 &&
	    (rsn.caps & RSN_CAP_MFP_CAPABLE) == 0)
		return (false);
	if ((rsn.caps & RSN_CAP_MFP_CAPABLE) != 0)
		rsn.group_management_cipher = RSN_CSE_BIP_CMAC_128;
	if (remain != 0) {
		if (remain < 2)
			return (false);
		count = le16dec(p);
		p += 2;
		remain -= 2;
		if (count > remain / 16)
			return (false);
		rsn.pmkid_count = count;
		p += count * 16;
		remain -= count * 16;
		if (remain != 0) {
			if (remain != 4 || !rsn_suite(p) ||
			    (rsn.caps & RSN_CAP_MFP_CAPABLE) == 0)
				return (false);
			rsn.group_management_cipher = p[3];
		}
	}
	rsn.secure_6ghz = secure &&
	    (rsn.caps & (RSN_CAP_MFP_REQUIRED | RSN_CAP_MFP_CAPABLE)) ==
	    (RSN_CAP_MFP_REQUIRED | RSN_CAP_MFP_CAPABLE) &&
	    ieee80211_bip_keylen(rsn.group_management_cipher) != 0;
	*result = rsn;
	return (true);
legacy:
	*result = rsn;
	return (true);
}

/* A managed 6 GHz join selects one protected AKM and pairwise cipher.
 * The peer must advertise those same suites and the supported BIP cipher. */
bool
ieee80211_pmf_6ghz_match(const struct ieee80211_pmf_rsn *local,
    const struct ieee80211_pmf_rsn *peer)
{
	return (local->secure_6ghz && peer->secure_6ghz &&
	    local->akm_mask != 0 && powerof2(local->akm_mask) &&
	    local->pairwise_mask != 0 && powerof2(local->pairwise_mask) &&
	    (local->akm_mask & peer->akm_mask) == local->akm_mask &&
	    (local->pairwise_mask & peer->pairwise_mask) == local->pairwise_mask &&
	    local->group_cipher == peer->group_cipher &&
	    local->group_management_cipher == peer->group_management_cipher &&
	    ieee80211_bip_keylen(local->group_management_cipher) != 0);
}

/* Always pass the selected station suites first, even in hostap mode. */
bool
ieee80211_pmf_negotiate(const struct ieee80211_pmf_rsn *sta,
    const struct ieee80211_pmf_rsn *ap, bool six_ghz, bool *enabled)
{

	*enabled = false;
	if (six_ghz && !ieee80211_pmf_6ghz_match(sta, ap))
		return (false);
	if ((sta->caps & ap->caps & RSN_CAP_MFP_CAPABLE) == 0)
		return (((sta->caps | ap->caps) & RSN_CAP_MFP_REQUIRED) == 0);
	if (!sta->secure_pairwise ||
	    sta->group_management_cipher != ap->group_management_cipher ||
	    ieee80211_bip_keylen(sta->group_management_cipher) == 0)
		return (false);
	*enabled = true;
	return (true);
}

/* Only pass the RSN and OWE parameter elements through the reply ioctl.
 * hostapd and wpa_supplicant perform the group-specific validation. */
bool
ieee80211_owe_ies(const uint8_t *ies, size_t len)
{
	struct ieee80211_pmf_rsn rsn;
	size_t n;

	if (ies == NULL || len < 2 || len > IEEE80211_OWE_MAX_IES)
		return (false);
	n = 2 + ies[1];
	if (n > len || !ieee80211_pmf_parse_rsn(ies, n, &rsn) ||
	    rsn.akm_mask != (1U << (RSN_ASE_OWE - 1)) || !rsn.secure_pairwise ||
	    (rsn.caps & RSN_CAP_MFP_CAPABLE) == 0)
		return (false);
	ies += n;
	len -= n;
	if (len == 0)
		return (rsn.pmkid_count == 1);
	return (len >= 6 && ies[0] == IEEE80211_ELEMID_EXTFIELD &&
	    ies[1] + 2 == len && ies[2] == IEEE80211_ELEMID_EXT_OWE_DH_PARAM);
}
