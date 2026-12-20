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
	struct net80211_eht_cap eht = {0}, eht_parsed;
	struct net80211_eht_operation eht_oper;
	uint8_t ie[IEEE80211_HE_CAP_IE_MAX], op[32], fuzz[64];
	uint8_t eht_ie[IEEE80211_EHT_CAP_IE_MAX];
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
	assert(ieee80211_eht_mcs_size(0, 0, false) == 4);
	assert(ieee80211_eht_mcs_size(0, 0, true) == 3);
	assert(ieee80211_eht_mcs_size(IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_40MHZ_IN_2G, 0, false) == 3);
	uint8_t widths = IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_40MHZ_80MHZ_IN_5G |
	    IEEE80211_HE_PHY_CAP0_CHANNEL_WIDTH_SET_160MHZ_IN_5G;
	assert(ieee80211_eht_mcs_size(widths, 2, true) == 9);
	eht.phy[0] = 2;
	eht.phy[5] = 8;
	eht.mcs_len = 9;
	memset(eht.mcs, 0x22, sizeof(eht.mcs));
	eht.ppe[0] = 0x10;
	eht.ppe_len = 2;
	assert(ieee80211_encode_ehtcap(&eht, eht_ie, sizeof(eht_ie), &size) == 0);
	assert(ieee80211_parse_ehtcap(eht_ie, size, widths, true, &eht_parsed) == 0);
	assert(memcmp(&eht, &eht_parsed, sizeof(eht)) == 0);
	for (size_t i = 0; i < size; i++)
		assert(ieee80211_parse_ehtcap(eht_ie, i, widths, true, &eht_parsed) != 0);
	eht_ie[14] = 0xff; /* reserved RX/TX spatial stream counts */
	assert(ieee80211_parse_ehtcap(eht_ie, size, widths, true, &eht_parsed) != 0);
	uint8_t eht_op[] = { IEEE80211_ELEMID_EXTFIELD, 11, IEEE80211_ELEMID_EXT_EHT_OPER,
	    3, 0x11, 0x11, 0, 0, 2, 42, 0, 4, 0 };
	assert(ieee80211_parse_ehtoper(eht_op, sizeof(eht_op), &eht_oper) == 0);
	assert(eht_oper.has_info && eht_oper.width == 2 && eht_oper.punctured == 4);
	assert(ieee80211_eht_puncturing_valid(80, 8));
	assert(!ieee80211_eht_puncturing_valid(80, 3));
	assert(ieee80211_eht_puncturing_valid(160, 0x30));
	assert(!ieee80211_eht_puncturing_valid(160, 0x18));
	assert(ieee80211_eht_puncturing_valid(320, 0xf00c));
	assert(ieee80211_eht_puncturing_valid(320, 0x003f));
	assert(!ieee80211_eht_puncturing_valid(320, 0x0f03));
	assert(!ieee80211_eht_puncturing_valid(320, 1));
	assert(!ieee80211_eht_puncturing_valid(40, 2));
	/* Exactly 4, 12 and 24 nonzero patterns for 80, 160 and 320 MHz. */
	unsigned int puncture_counts[3] = {0};
	for (unsigned int mask = 1; mask <= UINT16_MAX; mask++)
		for (unsigned int w = 0; w < 3; w++)
			puncture_counts[w] += ieee80211_eht_puncturing_valid(80U << w, mask);
	assert(puncture_counts[0] == 4 && puncture_counts[1] == 12 && puncture_counts[2] == 24);
	eht_op[11] = 3;
	assert(ieee80211_parse_ehtoper(eht_op, sizeof(eht_op), &eht_oper) != 0);
	eht_op[11] = 4;
	assert(ieee80211_parse_ehtoper(eht_op, sizeof(eht_op) - 1, &eht_oper) != 0);
	eht_op[3] = 2;
	assert(ieee80211_parse_ehtoper(eht_op, sizeof(eht_op), &eht_oper) != 0);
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
		fuzz[2] = IEEE80211_ELEMID_EXT_EHT_CAPA;
		(void)ieee80211_parse_ehtcap(fuzz, i % sizeof(fuzz), widths, true, &eht_parsed);
		fuzz[2] = IEEE80211_ELEMID_EXT_EHT_OPER;
		(void)ieee80211_parse_ehtoper(fuzz, i % sizeof(fuzz), &eht_oper);
	}
	puts("HE/EHT capability, operation, MCS and malformed-element checks passed");
	return (0);
}
