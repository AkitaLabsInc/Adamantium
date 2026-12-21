/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#include <sys/param.h>
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <net80211/ieee80211.h>
#include <net80211/ieee80211_pmf.h>

int
main(void)
{
	static const uint8_t frame[] = {
		0xc0,0,0,0, 0xff,0xff,0xff,0xff,0xff,0xff,
		2,0x11,0x22,0x33,0x44,0x55, 2,0x11,0x22,0x33,0x44,0x55,
		0x10,0,2,0
	};
	static const uint8_t mic128[] = {0xa9,0x70,0x59,0xae,0x68,0xdf,0x21,0x21};
	static const uint8_t mic256[] = {
		0x63,0x93,0x1f,0x08,0xde,0x39,0x82,0x4c,
		0xe3,0xb0,0xe7,0xce,0xb4,0xd2,0x02,0x4e
	};
	uint8_t rsn[] = {48,26,1,0, 0,0x0f,0xac,4, 1,0,0,0x0f,0xac,4,
	    1,0,0,0x0f,0xac,8, 0xc0,0,0,0, 0,0x0f,0xac,6};
	struct ieee80211_pmf_rsn info, selected;
	struct ieee80211_bip_key key;
	uint8_t data[32], packet[128], changed[128];
	size_t len, miclen;
	uint64_t ipn = UINT64_C(0x060504030201);

	for (size_t i = 0; i < sizeof(data); i++)
		data[i] = i;
	for (size_t size = 16; size <= 32; size += 16) {
		memset(&key, 0, sizeof(key));
		assert(ieee80211_bip_install(&key, data, size, 0));
		memcpy(packet, frame, sizeof(frame));
		len = sizeof(frame);
		miclen = size == 16 ? 8 : 16;
		assert(ieee80211_bip_sign(data, size, 4, ipn, packet, &len, sizeof(packet)));
		assert(memcmp(packet + len - miclen, size == 16 ? mic128 : mic256, miclen) == 0);
		memcpy(changed, packet, len);
		changed[24] ^= 1;
		assert(!ieee80211_bip_verify(&key, 4, changed, len));
		assert(key.rx_ipn == 0);
		assert(!ieee80211_bip_verify(&key, 5, packet, len));
		/* Retry, power management and more-data bits are excluded from AAD. */
		packet[1] ^= 0x38;
		assert(ieee80211_bip_verify(&key, 4, packet, len));
		assert(key.rx_ipn == ipn);
		assert(!ieee80211_bip_verify(&key, 4, packet, len));
		assert(ieee80211_bip_install(&key, data, size, 0));
		assert(key.rx_ipn == ipn);
		assert(!ieee80211_bip_verify(&key, 4, packet, len));
		assert(!ieee80211_bip_sign(data, size, 4, IEEE80211_BIP_IPN_MAX + 1,
		    packet, &len, sizeof(packet)));
	}
	assert(ieee80211_pmf_parse_rsn(rsn, sizeof(rsn), &info));
	assert(info.secure_6ghz && info.secure_pairwise && info.group_management_cipher == 6);
	selected = info;
	assert(ieee80211_pmf_6ghz_match(&selected, &info));
	rsn[19] = 5; /* Different secure AKM. */
	assert(ieee80211_pmf_parse_rsn(rsn, sizeof(rsn), &info) && info.secure_6ghz);
	assert(!ieee80211_pmf_6ghz_match(&selected, &info));
	rsn[19] = 8;
	rsn[13] = 8; /* Different pairwise cipher. */
	assert(ieee80211_pmf_parse_rsn(rsn, sizeof(rsn), &info) && info.secure_6ghz);
	assert(!ieee80211_pmf_6ghz_match(&selected, &info));
	rsn[13] = 4;
	rsn[27] = 11; /* GMAC needs a separate native BIP implementation. */
	assert(ieee80211_pmf_parse_rsn(rsn, sizeof(rsn), &info) && info.secure_6ghz);
	assert(!ieee80211_pmf_6ghz_match(&info, &info));
	rsn[27] = 6;
	rsn[19] = 2; /* WPA2 PSK */
	assert(ieee80211_pmf_parse_rsn(rsn, sizeof(rsn), &info) && !info.secure_6ghz);
	rsn[19] = 8;
	rsn[20] = 0x80;
	assert(ieee80211_pmf_parse_rsn(rsn, sizeof(rsn), &info) && !info.secure_6ghz);
	rsn[20] = 0x40;
	assert(!ieee80211_pmf_parse_rsn(rsn, sizeof(rsn), &info));
	rsn[20] = 0xc0;
	for (size_t i = 0; i < sizeof(rsn); i++)
		assert(!ieee80211_pmf_parse_rsn(rsn, i, &info));
	memcpy(packet, frame, sizeof(frame));
	packet[0] = IEEE80211_FC0_SUBTYPE_ACTION;
	packet[24] = IEEE80211_ACTION_CAT_PUBLIC;
	assert(!ieee80211_pmf_robust(packet, sizeof(frame)));
	packet[24] = IEEE80211_ACTION_CAT_SA_QUERY;
	assert(ieee80211_pmf_robust(packet, sizeof(frame)));
	puts("BIP-CMAC-128/256 interoperability vectors, replay and 6 GHz RSN validation passed");
	return (0);
}
