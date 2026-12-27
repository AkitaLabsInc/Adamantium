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
#include <net80211/ieee80211_mlo.h>
#include <net80211/ieee80211_s1g.h>

static void
test_multilink_s1g(void)
{
	struct net80211_mlo_basic ml;
	struct net80211_s1g_beacon beacon;
	struct net80211_s1g_capability cap;
	uint8_t basic[] = {
	    IEEE80211_ELEMID_EXTFIELD, 24, IEEE80211_ELEMID_EXT_MULTI_LINK,
	    0x90, 0x01, 12, 2, 3, 4, 5, 6, 7, 1, 1, 0, 2, 0,
	    0, 9, 0x32, 0, 7, 2, 9, 8, 7, 6, 5,
	};
	/* The common info is 12 octets, including its length. */
	basic[1] = sizeof(basic) - 2;
	assert(ieee80211_mlo_parse_basic(basic, sizeof(basic), &ml) == 0);
	assert(ml.reporting_link == 1 && ml.links == 6 && ml.eml_cap == 1 &&
	    ml.mld_cap == 2 && ml.profile[2].complete && ml.profile[2].has_addr);
	for (size_t i = 0; i < sizeof(basic); i++)
		assert(ieee80211_mlo_parse_basic(basic, i, &ml) != 0);
	basic[19] = 0x31; /* Duplicate reporting link. */
	assert(ieee80211_mlo_parse_basic(basic, sizeof(basic), &ml) != 0);
	basic[19] = 0x32;
	basic[21] = 8; /* STA info extends beyond the subelement. */
	assert(ieee80211_mlo_parse_basic(basic, sizeof(basic), &ml) != 0);
	basic[21] = 7;
	/* Secondary-link admission includes the AP address, beacon/DTIM
	 * timing, BSS change counter, capability and status. */
	uint8_t assoc[] = {
	    IEEE80211_ELEMID_EXTFIELD, 0, IEEE80211_ELEMID_EXT_MULTI_LINK,
	    0x90, 0x01, 12, 2, 3, 4, 5, 6, 7, 1, 1, 0, 2, 0,
	    0, 26, 0xf2, 0x09, 20, 2, 9, 8, 7, 6, 5,
	    100, 0, 0x10, 0, 0, 0, 0, 0, 0, 0, 1, 3, 9,
	    0x31, 0x04, 0, 0,
	};
	struct net80211_mlo_basic discovery, response;
	uint8_t reporting_bssid[] = {2, 3, 4, 5, 6, 8};
	uint16_t accepted = 0;
	assoc[1] = sizeof(assoc) - 2;
	assert(ieee80211_mlo_parse_basic(basic, sizeof(basic), &discovery) == 0);
	assert(ieee80211_mlo_assoc_links(assoc, sizeof(assoc), &discovery, 1,
	    reporting_bssid, 6, &response, &accepted) == 0);
	assert(accepted == 6 && response.profile[2].beacon_interval == 100 &&
	    response.profile[2].tsf_offset == 16 &&
	    response.profile[2].dtim_period == 3 &&
	    response.profile[2].bss_change_count == 9 &&
	    response.profile[2].capability == 0x431);
	assoc[sizeof(assoc) - 2] = 17;
	assert(ieee80211_mlo_assoc_links(assoc, sizeof(assoc), &discovery, 1,
	    reporting_bssid, 6, &response, &accepted) == 0 && accepted == 2);
	assoc[sizeof(assoc) - 2] = 0;
	assoc[22] ^= 2;
	assert(ieee80211_mlo_assoc_links(assoc, sizeof(assoc), &discovery, 1,
	    reporting_bssid, 6, &response, &accepted) == EINVAL && accepted == 2);
	assoc[22] ^= 2;
	for (size_t i = 0; i < sizeof(assoc); i++)
		assert(ieee80211_mlo_assoc_links(assoc, i, &discovery, 1,
		    reporting_bssid, 6, &response, &accepted) != 0);
	uint8_t body[sizeof(basic) - 3 + 242] = {0};
	uint8_t fragmented[3 + sizeof(body) + 2] = {0};
	memcpy(body, basic + 3, sizeof(basic) - 3);
	body[sizeof(basic) - 3] = 221; /* Vendor subelement spanning outer fragments. */
	body[sizeof(basic) - 2] = 240;
	fragmented[0] = IEEE80211_ELEMID_EXTFIELD;
	fragmented[1] = 255;
	fragmented[2] = IEEE80211_ELEMID_EXT_MULTI_LINK;
	memcpy(fragmented + 3, body, 254);
	fragmented[257] = IEEE80211_ELEMID_FRAGMENT;
	fragmented[258] = sizeof(body) - 254;
	memcpy(fragmented + 259, body + 254, sizeof(body) - 254);
	assert(ieee80211_mlo_parse_basic(fragmented, sizeof(fragmented), &ml) == 0);
	assert(ml.links == 6);
	assert(ieee80211_mlo_parse_basic(fragmented, sizeof(fragmented) - 1, &ml) != 0);

	struct net80211_mlo_ttlm map;
	uint16_t tx[IEEE80211_MLO_TIDS] = {0}, rx[IEEE80211_MLO_TIDS] = {0};
	uint8_t mapping[] = {IEEE80211_ELEMID_EXTFIELD, 5,
	    IEEE80211_ELEMID_EXT_TID_TO_LINK_MAPPING,
	    IEEE80211_TTLM_UPLINK, 1, 4, 0};
	assert(ieee80211_mlo_parse_ttlm(mapping, sizeof(mapping), &map) == 0);
	assert(map.direction == IEEE80211_TTLM_UPLINK && map.links[0] == 4);
	assert(ieee80211_mlo_apply_ttlm(&map, 6, tx, rx) == 0);
	assert(tx[0] == 4 && tx[1] == 6 && rx[0] == 6);
	assert(ieee80211_mlo_active_valid(4, 6, tx, rx));
	assert(!ieee80211_mlo_active_valid(2, 6, tx, rx));
	assert(!ieee80211_mlo_active_valid(4, 2, tx, rx));
	assert(ieee80211_mlo_choose_active(6, 2, 1, tx, rx) == 4);
	tx[1] = 2;
	assert(ieee80211_mlo_choose_active(6, 2, 1, tx, rx) == 0);
	assert(ieee80211_mlo_choose_active(6, 2, 2, tx, rx) == 6);
	tx[1] = 6;
	map.links[0] = 8;
	assert(ieee80211_mlo_apply_ttlm(&map, 6, tx, rx) != 0 && tx[0] == 4);
	uint8_t default_map[] = {IEEE80211_ELEMID_EXTFIELD, 2,
	    IEEE80211_ELEMID_EXT_TID_TO_LINK_MAPPING, IEEE80211_TTLM_BOTH | IEEE80211_TTLM_DEFAULT};
	assert(ieee80211_mlo_parse_ttlm(default_map, sizeof(default_map), &map) == 0);
	assert(ieee80211_mlo_apply_ttlm(&map, 6, tx, rx) == 0 && tx[0] == 6 && rx[0] == 6);
	uint8_t timed[] = {IEEE80211_ELEMID_EXTFIELD, 10,
	    IEEE80211_ELEMID_EXT_TID_TO_LINK_MAPPING,
	    IEEE80211_TTLM_BOTH | IEEE80211_TTLM_SWITCH_TIME | IEEE80211_TTLM_DURATION |
	    IEEE80211_TTLM_SINGLE_OCTET, 0x81, 0x34, 0x12, 1, 2, 3, 2, 4};
	assert(ieee80211_mlo_parse_ttlm(timed, sizeof(timed), &map) == 0);
	assert(map.switch_time == 0x1234 && map.duration == 0x030201 &&
	    map.links[0] == 2 && map.links[7] == 4);
	uint64_t delay;
	uint16_t advertised;
	assert(ieee80211_mlo_switch_delay(&map, (uint64_t)0x1232 << 10, &delay) == 0 &&
	    delay == 2048);
	assert(ieee80211_mlo_switch_delay(&map, (uint64_t)0x1235 << 10, &delay) == ESTALE);
	assert(ieee80211_mlo_advertised_links(&map, 6, &advertised) != 0);
	map.switch_time = 1;
	assert(ieee80211_mlo_switch_delay(&map, (uint64_t)0xffff << 10, &delay) == 0 &&
	    delay == 2048);
	uint64_t preparation;
	assert(ieee80211_mlo_prepare_delay(&map, (uint64_t)0xffff << 10,
	    1024, 400, &delay, &preparation) == 0 &&
	    delay == 1024 && preparation == 624);
	assert(ieee80211_mlo_prepare_delay(&map, (uint64_t)0xffff << 10,
	    2049, 400, &delay, &preparation) == ESTALE);
	map.present = 0xff;
	for (unsigned int tid = 0; tid < IEEE80211_MLO_TIDS; tid++)
		map.links[tid] = 0x12;
	assert(ieee80211_mlo_advertised_links(&map, 6, &advertised) == 0 && advertised == 2);
	assert(ieee80211_mlo_advertised_links(&map, 4, &advertised) == ENETUNREACH);
	struct net80211_mlo_transition plan;
	uint64_t tsf = (uint64_t)0xffff << 10;
	assert(ieee80211_mlo_plan_switch(&map, tsf, 1024, 400, 6, 6, 4, 1,
	    tx, rx, &plan) == 0);
	assert(plan.target == 2 && plan.start == 2 && plan.stop == 4 &&
	    plan.stop_first == 4 && plan.prepare_us == 624 && plan.switch_us == 1024);
	assert(ieee80211_mlo_plan_switch(&map, tsf, 1024, 400, 6, 6, 4, 2,
	    tx, rx, &plan) == 0 && plan.stop_first == 0);
	assert(ieee80211_mlo_plan_switch(&map, tsf, 1024, 400, 6, 4, 4, 1,
	    tx, rx, &plan) == ENETUNREACH);
	assert(ieee80211_mlo_plan_switch(&map, tsf, 1900, 400, 6, 6, 4, 1,
	    tx, rx, &plan) == ETIMEDOUT);
	assert(ieee80211_mlo_plan_switch(&map, tsf, 2200, 0, 6, 6, 4, 1,
	    tx, rx, &plan) == ESTALE);
	rx[6] = 4;
	assert(ieee80211_mlo_plan_switch(&map, tsf, 0, 400, 6, 6, 4, 1,
	    tx, rx, &plan) == ENETUNREACH);
	assert(plan.target == 2 && plan.stop_first == 0);
	rx[6] = 6;
	assert(ieee80211_mlo_choose_active(6, 2, 1, tx, rx) == 2);
	assert(ieee80211_mlo_choose_active(6, 0, 1, tx, rx) == 4);
	assert(ieee80211_mlo_apply_ttlm(&map, 6, tx, rx) != 0);
	for (size_t i = 0; i < sizeof(timed); i++)
		assert(ieee80211_mlo_parse_ttlm(timed, i, &map) != 0);
	mapping[6] = 0x80; /* Reserved link ID 15. */
	assert(ieee80211_mlo_parse_ttlm(mapping, sizeof(mapping), &map) != 0);

	uint8_t s1g[] = {
	    IEEE80211_FC0_TYPE_EXT | IEEE80211_FC0_SUBTYPE_S1G_BEACON,
	    7, 0, 0, 2, 1, 2, 3, 4, 5, 1, 2, 3, 4, 9,
	    0, 0, 0, 0x12, 0x34, 0x56, 0x78, 0,
	    IEEE80211_ELEMID_SIG_OP, 6, 0x27, 1, 11, 14, 0xff, 0xff,
	    IEEE80211_ELEMID_SIG_CAPS, 15, 0x40, 0, 0, 0, 0, 0, 0, 0, 0, 0,
	    0, 0, 0, 0, 0,
	};
	assert(ieee80211_parse_s1g_beacon(s1g, sizeof(s1g), &beacon));
	assert(beacon.change_sequence == 9 && beacon.has_short_ssid &&
	    beacon.short_ssid == 0x78563412 && beacon.ies == s1g + 23);
	assert(ieee80211_parse_s1g_cap(beacon.capabilities, 17, &cap) && cap.max_width == 4);
	assert(!ieee80211_parse_s1g_beacon(s1g, 22, &beacon));
	assert(!ieee80211_parse_s1g_beacon(s1g, sizeof(s1g) - 1, &beacon));
}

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

	test_multilink_s1g();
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
	struct net80211_he_6ghz_operation op6;
	assert(ieee80211_parse_he_6ghz_oper(op, op[1] + 2, &op6) != 0);
	/* Optional VHT, co-hosted BSSID and 6 GHz operation fields. */
	op[1] += 3 + 1 + 5;
	op[4] = 0xc0;
	op[5] = 2;
	op[13] = 5;
	op[14] = 3;
	op[15] = 7;
	op[16] = 15;
	op[17] = 12;
	assert(ieee80211_parse_he_6ghz_oper(op, op[1] + 2, &op6) == 0);
	assert(op6.primary == 5 && op6.center0 == 7 && op6.center1 == 15);
	for (size_t i = 0; i < (size_t)op[1] + 2; i++)
		assert(ieee80211_parse_he_6ghz_oper(op, i, &op6) != 0);
	op[16] = 23;
	assert(ieee80211_parse_he_6ghz_oper(op, op[1] + 2, &op6) != 0);
	op[13] = 2;
	op[14] = 0;
	op[15] = 2;
	op[16] = 0;
	assert(ieee80211_parse_he_6ghz_oper(op, op[1] + 2, &op6) == 0);
	struct net80211_6ghz_channel ch6;
	uint16_t he6_cap;
	const uint8_t he6_ie[] = {IEEE80211_ELEMID_EXTFIELD, 3,
	    IEEE80211_ELEMID_EXT_HE_6GHZ_BAND_CAPA, 0x18, 0x36};
	assert(ieee80211_parse_he6cap(he6_ie, sizeof(he6_ie), &he6_cap) == 0);
	assert(le16toh(he6_cap) == 0x3618);
	for (size_t i = 0; i < sizeof(he6_ie); i++)
		assert(ieee80211_parse_he6cap(he6_ie, i, &he6_cap) != 0);
	assert(ieee80211_6ghz_channel(&op6, NULL, 160, &ch6) == 0);
	assert(ch6.width == 20 && ch6.center_freq == 5935);
	op6 = (struct net80211_he_6ghz_operation){
	    .primary = 5, .center0 = 7, .center1 = 15, .control = 3 };
	assert(ieee80211_6ghz_channel(&op6, NULL, 160, &ch6) == 0);
	assert(ch6.width == 160 && ch6.center_freq == 6025);
	assert(ieee80211_6ghz_channel(&op6, NULL, 80, &ch6) == 0);
	assert(ch6.width == 80 && ch6.center_freq == 5985);
	struct net80211_eht_operation wide6 = {
	    .width = 4, .center0 = 15, .center1 = 31, .has_info = true,
	    .punctured = 0xc0 };
	assert(ieee80211_6ghz_channel(&op6, &wide6, 320, &ch6) == 0);
	assert(ch6.width == 320 && ch6.center_freq == 6105 && ch6.punctured == 0xc0);
	assert(ieee80211_6ghz_channel(&op6, &wide6, 80, &ch6) == 0);
	assert(ch6.width == 80 && ch6.center_freq == 5985 && ch6.punctured == 0);
	wide6.punctured = 3;
	assert(ieee80211_6ghz_channel(&op6, &wide6, 320, &ch6) != 0);
	wide6.punctured = 0;
	wide6.center1 = 33;
	assert(ieee80211_6ghz_channel(&op6, &wide6, 320, &ch6) != 0);
	op6.control |= 1 << 3; /* No standard-power transmission without AFC. */
	assert(ieee80211_6ghz_channel(&op6, NULL, 20, &ch6) != 0);
	memset(op, 0, sizeof(op));
	op[0] = IEEE80211_ELEMID_EXTFIELD;
	op[1] = 1 + sizeof(operation);
	op[2] = IEEE80211_ELEMID_EXT_HE_OPER;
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
	uint16_t punctured;
	assert(ieee80211_eht_oper_channel(&eht_oper, 5180, 5210, 80, false, &punctured) == 0 &&
	    punctured == 4);
	assert(ieee80211_eht_oper_channel(&eht_oper, 5180, 5190, 40, false, &punctured) == 0 &&
	    punctured == 0);
	assert(ieee80211_eht_oper_channel(&eht_oper, 5220, 5210, 80, false, &punctured) != 0);
	struct net80211_eht_operation wide = { .has_info = true, .width = 3,
	    .center0 = 42, .center1 = 50, .punctured = 0x30, .basic = {0x11, 0x11, 0, 0} };
	assert(ieee80211_eht_oper_channel(&wide, 5180, 5250, 160, false, &punctured) == 0 &&
	    punctured == 0x30);
	assert(ieee80211_eht_oper_channel(&wide, 5180, 5210, 80, false, &punctured) == 0 &&
	    punctured == 0);
	assert(ieee80211_eht_oper_channel(&wide, 5260, 5250, 160, false, &punctured) != 0);
	wide.center0 = 15;
	wide.center1 = 31;
	wide.width = 4;
	wide.punctured = 0xf000;
	assert(ieee80211_eht_oper_channel(&wide, 5955, 6105, 320, true, &punctured) == 0 &&
	    punctured == 0xf000);
	assert(ieee80211_eht_oper_channel(&wide, 5955, 6105, 320, false, &punctured) != 0);
	struct net80211_eht_cap wide_cap = { .phy = {2, 0xff, 0xff, 1, 0, 8},
	    .mcs = {0x22, 0x22, 0x11, 0x11, 0x11, 0x11, 0x22, 0x22, 0x22},
	    .mcs_len = 9, .ppe_len = 6, .ppe = {0x91, 1} };
	/* Two NSS, RU 0, 3 and 4 (six bits per tuple). */
	for (unsigned int i = 0; i < 6; i++)
		for (unsigned int bit = 0; bit < 6; bit++) {
			unsigned int offset = 9 + 6 * i + bit;
			wide_cap.ppe[offset / 8] |= (((i + 9) >> bit) & 1) << (offset % 8);
		}
	assert(ieee80211_eht_limit_width(&wide_cap, 160, false) == 0);
	assert(wide_cap.mcs_len == 6 && wide_cap.ppe_len == 5 &&
	    wide_cap.ppe[0] == 0x91 && (wide_cap.ppe[1] & 1) == 0 &&
	    (wide_cap.phy[1] & 0x1c) == 0x1c && (wide_cap.phy[1] & 0xe0) == 0);
	for (unsigned int i = 0; i < 4; i++) {
		unsigned int tuple = 0;
		for (unsigned int bit = 0; bit < 6; bit++) {
			unsigned int offset = 9 + 6 * i + bit;
			tuple |= ((wide_cap.ppe[offset / 8] >> (offset % 8)) & 1) << bit;
		}
		assert(tuple == 9 + (i / 2) * 3 + i % 2);
	}
	/* EHT 20 MHz-only capabilities use a distinct 4-byte MCS/NSS map. */
	struct net80211_eht_cap only20 = { .mcs = {0x22, 0x22, 0x11, 0x11},
	    .mcs_len = 4 }, only20_parsed;
	struct net80211_eht_operation op20 = { .basic = {0x11, 0x11, 0x11, 0x11} };
	assert(ieee80211_encode_ehtcap(&only20, eht_ie, sizeof(eht_ie), &size) == 0);
	assert(ieee80211_parse_ehtcap(eht_ie, size, 0, false, &only20_parsed) == 0);
	assert(only20_parsed.mcs_len == 4 &&
	    memcmp(&only20, &only20_parsed, sizeof(only20)) == 0);
	only20_parsed = only20;
	assert(ieee80211_eht_limit_width(&only20_parsed, 20, false) == 0 &&
	    only20_parsed.mcs_len == 4 &&
	    memcmp(only20_parsed.mcs, only20.mcs, sizeof(only20.mcs)) == 0);
	only20_parsed = only20;
	assert(ieee80211_eht_limit_width(&only20_parsed, 80, false) == ENOTSUP);
	struct net80211_eht_cap only3 = { .mcs = {0x22, 0x22, 0x22},
	    .mcs_len = 3 };
	assert(ieee80211_eht_limit_width(&only3, 20, false) == 0 &&
	    only3.mcs_len == 3);
	struct net80211_eht_cap badlen = only3;
	badlen.mcs_len = 5;
	assert(ieee80211_eht_limit_width(&badlen, 20, false) == ENOTSUP);
	badlen = only3;
	badlen.mcs_len = 0;
	assert(ieee80211_eht_limit_width(&badlen, 80, false) == ENOTSUP);
	struct net80211_eht_cap match4 = only20;
	assert(ieee80211_eht_match(&match4, &only20, &op20) &&
	    memcmp(match4.mcs, only20.mcs, sizeof(only20.mcs)) == 0);
	match4 = only20;
	op20.basic[0] = 0x33;
	assert(!ieee80211_eht_match(&match4, &only20, &op20));
	op20.basic[0] = 0x11;
	op20.basic[1] = 0x33;
	match4 = only20;
	assert(!ieee80211_eht_match(&match4, &only20, &op20));
	op20.basic[1] = 0x11;
	match4 = only20;
	match4.mcs[0] = 0x02; /* No TX spatial stream. */
	assert(!ieee80211_eht_match(&match4, &only20, &op20));
	op20.basic[1] = 0;
	match4 = only20;
	match4.mcs[1] = 0;
	assert(ieee80211_eht_match(&match4, &only20, &op20));
	op20.basic[1] = 0x11;
	match4 = only20;
	match4.mcs_len = 5;
	assert(!ieee80211_eht_match(&match4, &only20, &op20));
	match4 = only20;
	match4.mcs[0] = 0x11;
	assert(ieee80211_eht_match(&match4, &only20, &op20) &&
	    match4.mcs[0] == 0x11);
	struct net80211_eht_cap match3 = only3;
	assert(ieee80211_eht_match(&match3, &only20, &op20) &&
	    match3.mcs[0] == 0x22 && match3.mcs[1] == 0x11 &&
	    match3.mcs[2] == 0x11);
	match3 = only3;
	only20_parsed = only20;
	only20_parsed.mcs[1] = 0;
	assert(!ieee80211_eht_match(&match3, &only20_parsed, &op20));
	match3 = only3;
	op20.basic[2] = 0x33;
	assert(!ieee80211_eht_match(&match3, &only20, &op20));
	op20.basic[2] = 0x11;
	match4 = only20;
	assert(ieee80211_eht_match(&match4, &only3, &op20) &&
	    match4.mcs[0] == 0x22 && match4.mcs[1] == 0x22 &&
	    match4.mcs[2] == 0x11 && match4.mcs[3] == 0x11);
	match4 = only20;
	op20.basic[3] = 0x33;
	assert(!ieee80211_eht_match(&match4, &only3, &op20));
	op20.basic[3] = 0x11;
	op20 = (struct net80211_eht_operation){ .basic = {0x11, 0x11, 0, 0} };
	struct net80211_eht_cap common = wide_cap;
	assert(ieee80211_eht_match(&common, &wide_cap, &wide));
	common.mcs[3] = 0;
	assert(!ieee80211_eht_match(&common, &wide_cap, &wide));
	assert(ieee80211_eht_limit_width(&wide_cap, 80, false) == 0 &&
	    wide_cap.mcs_len == 3 && wide_cap.ppe_len == 3);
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
