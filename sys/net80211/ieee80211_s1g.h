/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _NET80211_IEEE80211_S1G_H_
#define _NET80211_IEEE80211_S1G_H_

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

#endif
