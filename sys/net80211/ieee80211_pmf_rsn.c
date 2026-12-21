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
	    (rsn.group_management_cipher == RSN_CSE_BIP_CMAC_128 ||
	    rsn.group_management_cipher == RSN_CSE_BIP_CMAC_256 ||
	    rsn.group_management_cipher == RSN_CSE_BIP_GMAC_128 ||
	    rsn.group_management_cipher == RSN_CSE_BIP_GMAC_256);
	*result = rsn;
	return (true);
legacy:
	*result = rsn;
	return (true);
}
