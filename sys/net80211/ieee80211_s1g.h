/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _NET80211_IEEE80211_S1G_H_
#define _NET80211_IEEE80211_S1G_H_

#include <sys/endian.h>
#include <net80211/ieee80211.h>
#ifndef _KERNEL
#include <string.h>
#endif

/* IEEE 802.11 S1G operation fields, normalized into host-order values. */
struct net80211_s1g_operation {
	uint8_t operating_class;
	uint8_t primary_channel;
	uint8_t center_channel;
	uint8_t primary_1mhz;
	uint8_t width_mhz;
	bool primary_2mhz;
	uint16_t basic_mcs_nss;
};

static inline bool
ieee80211_parse_s1g_oper(const uint8_t *ie, size_t len,
    struct net80211_s1g_operation *out)
{
	struct net80211_s1g_operation op = {0};
	int width, first, primary, lower;

	if (out == NULL)
		return (false);
	*out = op;
	if (ie == NULL || len < 8 || ie[0] != IEEE80211_ELEMID_SIG_OP || ie[1] != 6)
		return (false);
	/* The operating width is encoded as MHz minus one. */
	width = ((ie[2] >> 1) & 15) + 1;
	if ((width & (width - 1)) != 0 || ie[3] == 0)
		return (false);
	op.operating_class = ie[3];
	op.primary_channel = ie[4];
	op.center_channel = ie[5];
	op.width_mhz = width;
	op.primary_2mhz = (ie[2] & 1) == 0;
	op.basic_mcs_nss = ie[6] | ((uint16_t)ie[7] << 8);
	/* Channel numbers are spaced at 500 kHz. */
	first = (int)op.center_channel - width + 1;
	primary = op.primary_channel;
	if (first < 0 || first + 2 * (width - 1) > 255)
		return (false);
	if (op.primary_2mhz) {
		lower = primary - 1;
		if (width < 2 || lower < first || lower + 2 > first + 2 * (width - 1) ||
		    (lower - first) % 4 != 0)
			return (false);
		primary = lower + ((ie[2] & 0x20) != 0 ? 2 : 0);
	} else if (primary < first || primary > first + 2 * (width - 1) ||
	    (primary - first) % 2 != 0)
		return (false);
	op.primary_1mhz = primary;
	*out = op;
	return (true);
}

/* S1G capabilities have ten capability and five MCS/NSS octets. */
struct net80211_s1g_capability {
	uint8_t info[10], mcs_nss[5], max_width;
};

static inline unsigned int
ieee80211_s1g_max_width(uint8_t cap0)
{
	return (2U << (cap0 >> 6));
}

static inline bool
ieee80211_parse_s1g_cap(const uint8_t *ie, size_t len,
    struct net80211_s1g_capability *cap)
{
	if (cap == NULL)
		return (false);
	memset(cap, 0, sizeof(*cap));
	if (ie == NULL || len < 17 ||
	    ie[0] != IEEE80211_ELEMID_SIG_CAPS || ie[1] != 15)
		return (false);
	memcpy(cap->info, ie + 2, sizeof(cap->info));
	memcpy(cap->mcs_nss, ie + 12, sizeof(cap->mcs_nss));
	cap->max_width = ieee80211_s1g_max_width(cap->info[0]);
	return (true);
}

/* The S1G extension-frame header has a variable beacon body prefix. */
struct net80211_s1g_beacon {
	const uint8_t *ies, *ssid, *operation, *capabilities, *compatibility;
	size_t ies_len;
	uint32_t timestamp, short_ssid;
	uint8_t source[6], change_sequence;
	bool has_short_ssid;
};

static inline bool
ieee80211_parse_s1g_ies(const uint8_t *ie, size_t len,
    struct net80211_s1g_beacon *beacon)
{
	struct net80211_s1g_operation op;
	struct net80211_s1g_capability cap;

	while (len >= 2) {
		size_t length = (size_t)ie[1] + 2;

		if (length > len)
			return (false);
		switch (ie[0]) {
		case IEEE80211_ELEMID_SSID:
			if (beacon->ssid != NULL || ie[1] > 32)
				return (false);
			beacon->ssid = ie;
			break;
		case IEEE80211_ELEMID_SIG_OP:
			if (beacon->operation != NULL || !ieee80211_parse_s1g_oper(ie, length, &op))
				return (false);
			beacon->operation = ie;
			break;
		case IEEE80211_ELEMID_SIG_CAPS:
			if (beacon->capabilities != NULL || !ieee80211_parse_s1g_cap(ie, length, &cap))
				return (false);
			beacon->capabilities = ie;
			break;
		case IEEE80211_ELEMID_SIG_BEACON_COMPAT:
			if (beacon->compatibility != NULL || ie[1] != 8)
				return (false);
			beacon->compatibility = ie;
			break;
		}
		ie += length;
		len -= length;
	}
	return (len == 0);
}

static inline bool
ieee80211_parse_s1g_beacon(const uint8_t *frame, size_t len,
    struct net80211_s1g_beacon *out)
{
	struct net80211_s1g_beacon beacon = {0};
	size_t offset = 15;

	if (out == NULL)
		return (false);
	memset(out, 0, sizeof(*out));
	if (frame == NULL || len < offset || frame[0] !=
	    (IEEE80211_FC0_TYPE_EXT | IEEE80211_FC0_SUBTYPE_S1G_BEACON) ||
	    (frame[4] & 1) != 0)
		return (false);
	if (frame[1] & 1) /* Next TBTT. */
		offset += 3;
	if (frame[1] & 2) {
		if (offset + 4 > len)
			return (false);
		beacon.has_short_ssid = true;
		beacon.short_ssid = le32dec(frame + offset);
		offset += 4;
	}
	if (frame[1] & 4) /* Access network options. */
		offset++;
	if (offset > len)
		return (false);
	memcpy(beacon.source, frame + 4, sizeof(beacon.source));
	beacon.timestamp = le32dec(frame + 10);
	beacon.change_sequence = frame[14];
	beacon.ies = frame + offset;
	beacon.ies_len = len - offset;
	if (!ieee80211_parse_s1g_ies(beacon.ies, beacon.ies_len, &beacon))
		return (false);
	*out = beacon;
	return (true);
}

#endif
