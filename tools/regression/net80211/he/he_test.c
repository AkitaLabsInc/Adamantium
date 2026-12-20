/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#include <sys/param.h>
#include <sys/endian.h>
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <net80211/ieee80211.h>
#include <net80211/ieee80211_he.h>

int
main(void)
{
	struct net80211_he_cap cap, parsed;
	struct ieee80211_he_operation operation;
	uint8_t ie[IEEE80211_HE_CAP_IE_MAX], op[32], fuzz[64];
	uint32_t seed = 1;
	size_t size, n;

	memset(&cap, 0, sizeof(cap));
	cap.has_he = true;
	cap.he_cap_elem.phy_cap_info[0] = IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_160MHZ_IN_5G;
	cap.he_cap_elem.phy_cap_info[6] = IEEE80211_HE_PHY_CAP6_PPE_THRESHOLD_PRESENT;
	memset(&cap.he_mcs_nss_supp, 0xff, sizeof(cap.he_mcs_nss_supp));
	cap.he_mcs_nss_supp.rx_mcs_80 = cap.he_mcs_nss_supp.tx_mcs_80 = htole16(0xfffe);
	cap.he_mcs_nss_supp.rx_mcs_160 = cap.he_mcs_nss_supp.tx_mcs_160 = htole16(0xfffd);
	cap.ppe_thres[0] = 8; /* one spatial stream, one RU, two thresholds */
	cap.ppe_thres[1] = 1;
	assert(ieee80211_encode_hecap(&cap, NULL, 0, &size) == 0);
	assert(size <= sizeof(ie));
	assert(ieee80211_encode_hecap(&cap, ie, sizeof(ie), &n) == 0 && n == size);
	assert(ieee80211_parse_hecap(ie, n, &parsed) == 0);
	assert(parsed.has_he);
	assert(memcmp(&cap.he_cap_elem, &parsed.he_cap_elem, sizeof(cap.he_cap_elem)) == 0);
	assert(memcmp(&cap.he_mcs_nss_supp, &parsed.he_mcs_nss_supp, sizeof(cap.he_mcs_nss_supp)) == 0);
	assert(memcmp(cap.ppe_thres, parsed.ppe_thres, sizeof(cap.ppe_thres)) == 0);
	for (size_t i = 0; i < size; i++) {
		assert(ieee80211_parse_hecap(ie, i, &parsed) != 0);
		assert(!parsed.has_he);
	}
	ie[size - 2] = 0; /* invalid PPE RU bitmap */
	assert(ieee80211_parse_hecap(ie, size, &parsed) != 0);
	assert(ieee80211_he_mcs_intersect(0xfffe, 0xfffd) == 0xfffd);
	assert(!ieee80211_he_mcs_supports_basic(0xfffd, 0xfffe));
	assert(ieee80211_he_mcs_supports_basic(0xfffe, 0xfffd));

	memset(op, 0, sizeof(op));
	op[0] = IEEE80211_ELEMID_EXTFIELD;
	op[1] = 1 + sizeof(operation);
	op[2] = IEEE80211_ELEMID_EXT_HE_OPER;
	assert(ieee80211_parse_heoper(op, op[1] + 2, &operation) == 0);
	op[5] = 2; /* operation advertises 6 GHz information */
	assert(ieee80211_parse_heoper(op, op[1] + 2, &operation) != 0);
	op[1] += 5;
	assert(ieee80211_parse_heoper(op, op[1] + 2, &operation) == 0);

	for (unsigned int i = 0; i < 10000; i++) {
		for (size_t j = 0; j < sizeof(fuzz); j++) {
			seed = seed * 1664525U + 1013904223U;
			fuzz[j] = seed >> 24;
		}
		fuzz[0] = IEEE80211_ELEMID_EXTFIELD;
		fuzz[2] = IEEE80211_ELEMID_EXT_HE_CAPA;
		(void)ieee80211_parse_hecap(fuzz, i % sizeof(fuzz), &parsed);
		fuzz[2] = IEEE80211_ELEMID_EXT_HE_OPER;
		(void)ieee80211_parse_heoper(fuzz, i % sizeof(fuzz), &operation);
	}
	puts("HE capability, operation, MCS and malformed-element checks passed");
	return (0);
}
