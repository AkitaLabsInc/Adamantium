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

static void
test_sa_query(void)
{
	struct ieee80211_saq_state q = {0};
	const int deauth = IEEE80211_FC0_SUBTYPE_DEAUTH;
	const int disassoc = IEEE80211_FC0_SUBTYPE_DISASSOC;
	uint64_t now = 500;

	assert(!ieee80211_saq_start(&q, now, IEEE80211_FC0_SUBTYPE_ACTION, 6));
	assert(!ieee80211_saq_start(&q, now, deauth, 3));
	assert(ieee80211_saq_start(&q, now, deauth, 6));
	assert(ieee80211_saq_request(&q, now, 0x5103));
	q.sent = true;
	assert(!ieee80211_saq_start(&q, now + 1, disassoc, 7));
	assert(!ieee80211_saq_request(&q, q.next - 1, 0));
	assert(ieee80211_saq_request(&q, q.next, 0x434a));
	assert(!ieee80211_saq_response(&q, q.next, 0x9999));
	assert(ieee80211_saq_response(&q, q.next, 0x5103));
	assert(!ieee80211_saq_response(&q, q.next, 0x434a));
	assert(!ieee80211_saq_expired(&q, now + IEEE80211_SAQ_MAX_US));
	assert(!ieee80211_saq_start(&q, q.inhibit - 1, disassoc, 7));
	now = q.inhibit;
	assert(ieee80211_saq_start(&q, now, disassoc, 7));
	assert(!ieee80211_saq_response(&q, now, 0x5103));
	for (unsigned int i = 0; i < IEEE80211_SAQ_SLOTS; i++)
		assert(ieee80211_saq_request(&q, q.next, i));
	q.sent = true;
	assert(q.next == now + IEEE80211_SAQ_MAX_US);
	assert(!ieee80211_saq_request(&q, q.next, 6));
	assert(!ieee80211_saq_expired(&q, q.next - 1));
	assert(!ieee80211_saq_response(&q, q.next, 1));
	assert(ieee80211_saq_expired(&q, q.next));
	assert(!ieee80211_saq_expired(&q, q.next));
	assert(ieee80211_saq_start(&q, q.inhibit, deauth, 6));
	assert(!ieee80211_saq_expired(&q, q.deadline));
	assert(q.deadline == 0);
	puts("Station SA Query reason, retry, response and deadline tests passed");
}

static void
test_negotiation(void)
{
	struct ieee80211_pmf_rsn ap, sta, legacy = {0};
	uint8_t owe[] = {
		48,20,1,0, 0,0x0f,0xac,4, 1,0,0,0x0f,0xac,4,
		1,0,0,0x0f,0xac,18, 0xc0,0,
		255,4,32,19,0,1
	};
	bool enabled;

	assert(ieee80211_pmf_parse_rsn(owe, 22, &ap));
	sta = ap;
	assert(ieee80211_pmf_negotiate(&sta, &ap, true, &enabled) && enabled);
	assert(!ieee80211_pmf_negotiate(&legacy, &ap, false, &enabled) && !enabled);
	assert(!ieee80211_pmf_negotiate(&sta, &legacy, false, &enabled) && !enabled);
	ap.caps = RSN_CAP_MFP_CAPABLE;
	assert(ieee80211_pmf_negotiate(&legacy, &ap, false, &enabled) && !enabled);
	assert(ieee80211_pmf_negotiate(&sta, &ap, false, &enabled) && enabled);
	sta.secure_pairwise = false;
	assert(!ieee80211_pmf_negotiate(&sta, &ap, false, &enabled) && !enabled);
	sta = ap;
	sta.group_management_cipher = RSN_CSE_BIP_GMAC_128;
	assert(!ieee80211_pmf_negotiate(&sta, &ap, false, &enabled) && !enabled);
	/* Validate the IE envelope only. hostapd validates the group data. */
	assert(ieee80211_owe_ies(owe, sizeof(owe)));
	for (size_t len = 0; len < sizeof(owe); len++)
		assert(!ieee80211_owe_ies(owe, len));
	owe[24] = 33;
	assert(!ieee80211_owe_ies(owe, sizeof(owe)));
	owe[24] = 32;
	owe[19] = RSN_ASE_SAE_UNSPEC;
	assert(!ieee80211_owe_ies(owe, sizeof(owe)));
	puts("PMF negotiation and OWE association envelope tests passed");
}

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
	/* Independently generated using AES-GCM with empty plaintext and
	 * the 802.11 BIP nonce and complete masked frame as associated data. */
	static const uint8_t gmac[2][2][16] = {
		{
			{0xd4,0x3c,0xb4,0x6c,0x1e,0x0c,0x6f,0x0d,
			    0x66,0x96,0xc2,0x77,0x25,0x20,0xd8,0x06},
			{0x02,0x59,0x5c,0x08,0x8e,0xf7,0xeb,0x2d,
			    0xa7,0xfc,0xef,0xe9,0x55,0x9c,0x34,0x58},
		}, {
			{0xcb,0xbb,0xd5,0xba,0x36,0x2a,0x26,0x98,
			    0xd5,0x23,0x5a,0xec,0x75,0xee,0xe1,0xf2},
			{0x80,0x3e,0xf1,0x45,0x22,0x99,0xea,0x83,
			    0x85,0xbb,0xf7,0xa8,0x5e,0x3d,0xc5,0x73},
		},
	};
	uint8_t rsn[] = {48,26,1,0, 0,0x0f,0xac,4, 1,0,0,0x0f,0xac,4,
	    1,0,0,0x0f,0xac,8, 0xc0,0,0,0, 0,0x0f,0xac,6};
	struct ieee80211_pmf_rsn info, selected;
	struct ieee80211_bip_key key;
	uint8_t data[32], packet[128], changed[128];
	size_t len, miclen;
	uint64_t ipn = UINT64_C(0x060504030201);

	test_sa_query();
	test_negotiation();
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
	for (unsigned int extra = 0; extra < 2; extra++) {
		for (unsigned int k = 0; k < 2; k++) {
			uint8_t cipher = k == 0 ? RSN_CSE_BIP_GMAC_128 : RSN_CSE_BIP_GMAC_256;
			size_t size = (k + 1) * 16;

			memset(&key, 0, sizeof(key));
			assert(ieee80211_bip_install_cipher(&key, cipher, data, size, 0));
			memcpy(packet, frame, sizeof(frame));
			len = sizeof(frame);
			if (extra != 0) {
				for (unsigned int i = 1; i <= 21; i++)
					packet[len++] = i;
			}
			assert(ieee80211_bip_sign_cipher(cipher, data, size, 4, ipn,
			    packet, &len, sizeof(packet)));
			assert(memcmp(packet + len - 16, gmac[extra][k], 16) == 0);
			memcpy(changed, packet, len);
			changed[24] ^= 1;
			assert(!ieee80211_bip_verify(&key, 4, changed, len));
			memcpy(changed, packet, len);
			changed[len - 22] ^= 1; /* IPN is part of both the nonce and AAD. */
			assert(!ieee80211_bip_verify(&key, 4, changed, len));
			assert(key.rx_ipn == 0);
			assert(!ieee80211_bip_verify(&key, 5, packet, len));
			packet[1] ^= 0x38;
			assert(ieee80211_bip_verify(&key, 4, packet, len));
			assert(ieee80211_bip_install_cipher(&key, cipher, data, size, 0));
			assert(key.rx_ipn == ipn && !ieee80211_bip_verify(&key, 4, packet, len));
			assert(!ieee80211_bip_install_cipher(&key, cipher, data, 20, 0));
		}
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
	rsn[27] = RSN_CSE_BIP_GMAC_128;
	assert(ieee80211_pmf_parse_rsn(rsn, sizeof(rsn), &info) && info.secure_6ghz);
	assert(ieee80211_pmf_6ghz_match(&info, &info));
	assert(!ieee80211_pmf_6ghz_match(&selected, &info));
	rsn[27] = RSN_CSE_BIP_GMAC_256;
	assert(ieee80211_pmf_parse_rsn(rsn, sizeof(rsn), &info) && info.secure_6ghz);
	assert(ieee80211_pmf_6ghz_match(&info, &info));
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
	puts("BIP-CMAC and BIP-GMAC 128/256 vectors, replay and 6 GHz RSN validation passed");
	return (0);
}
