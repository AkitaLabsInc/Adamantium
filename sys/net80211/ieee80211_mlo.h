/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Bounded Basic Multi-Link element discovery (IEEE 802.11be).
 */
#ifndef _NET80211_IEEE80211_MLO_H_
#define _NET80211_IEEE80211_MLO_H_

#include <sys/endian.h>
#include <net80211/ieee80211.h>
#include <sys/errno.h>
#ifndef _KERNEL
#include <string.h>
#endif

#define IEEE80211_MLO_LINKS 15
#define IEEE80211_MLO_MAX_LENGTH 2048

struct net80211_mlo_link {
	uint8_t addr[6];
	bool has_addr, complete;
};

struct net80211_mlo_basic {
	uint8_t mld_addr[6], reporting_link;
	uint16_t control, eml_cap, mld_cap, ext_mld_cap, links;
	struct net80211_mlo_link profile[IEEE80211_MLO_LINKS];
};

static inline bool
ieee80211_mlo_addr_valid(const uint8_t *addr)
{
	uint8_t any = 0;

	for (unsigned int i = 0; i < 6; i++)
		any |= addr[i];
	return (any != 0 && (addr[0] & 1) == 0);
}

/*
 * Defragment the outer extension element before interpreting its common
 * information or per-STA profiles. A profile's continuation subelements
 * are opaque to discovery, but must follow a full-sized profile fragment.
 */
static inline int
ieee80211_mlo_parse_basic(const uint8_t *ie, size_t len,
    struct net80211_mlo_basic *out)
{
	struct net80211_mlo_basic ml = { .reporting_link = 0xff };
	uint8_t data[IEEE80211_MLO_MAX_LENGTH];
	const uint8_t *p, *end, *common;
	size_t n, copied, fields;
	uint16_t ctrl, sta_ctrl;
	uint8_t previous, previous_len;

	if (out == NULL)
		return (EINVAL);
	memset(out, 0, sizeof(*out));
	if (ie == NULL || len < 3 || ie[0] != IEEE80211_ELEMID_EXTFIELD ||
	    ie[1] < 1 || ie[2] != IEEE80211_ELEMID_EXT_MULTI_LINK ||
	    (size_t)ie[1] + 2 > len)
		return (EINVAL);
	copied = ie[1] - 1;
	memcpy(data, ie + 3, copied);
	n = (size_t)ie[1] + 2;
	previous_len = ie[1];
	while (len - n >= 2 && ie[n] == IEEE80211_ELEMID_FRAGMENT) {
		size_t fragment = ie[n + 1];

		if (previous_len != 255 || fragment == 0 || fragment > len - n - 2 ||
		    fragment > sizeof(data) - copied)
			return (EMSGSIZE);
		memcpy(data + copied, ie + n + 2, fragment);
		copied += fragment;
		n += fragment + 2;
		previous_len = fragment;
	}
	if (copied < 9)
		return (EMSGSIZE);
	ctrl = le16dec(data);
	if ((ctrl & 7) != 0)
		return (EOPNOTSUPP);
	p = data + 2;
	end = data + copied;
	if (*p < 7 || *p > end - p || !ieee80211_mlo_addr_valid(p + 1))
		return (EINVAL);
	common = p + *p;
	ml.control = ctrl;
	memcpy(ml.mld_addr, p + 1, sizeof(ml.mld_addr));
	p += 7;
	/* Link ID, change counter, medium sync delay, EML, MLD, AP MLD ID,
	 * extended MLD capabilities, in presence bit order. */
	const uint8_t lengths[] = {1, 1, 2, 2, 2, 1, 2};
	for (unsigned int i = 0; i < sizeof(lengths); i++) {
		if (!(ctrl & (0x10U << i)))
			continue;
		if (common - p < lengths[i])
			return (EMSGSIZE);
		switch (i) {
		case 0:
			ml.reporting_link = p[0] & 15;
			if (ml.reporting_link >= IEEE80211_MLO_LINKS)
				return (EINVAL);
			ml.links = 1U << ml.reporting_link;
			break;
		case 3: ml.eml_cap = le16dec(p); break;
		case 4: ml.mld_cap = le16dec(p); break;
		case 6: ml.ext_mld_cap = le16dec(p); break;
		}
		p += lengths[i];
	}
	p = common;
	previous = 0xff;
	previous_len = 0;
	while (end - p >= 2) {
		uint8_t id = p[0], length = p[1];

		p += 2;
		if (length > end - p)
			return (EMSGSIZE);
		if (id == 254) {
			if ((previous != 0 && previous != 254) || previous_len != 255 ||
			    length == 0)
				return (EINVAL);
		} else if (id == 0) {
			unsigned int link;
			struct net80211_mlo_link *profile;

			if (length < 3 || p[2] == 0 || p[2] > length - 2)
				return (EMSGSIZE);
			sta_ctrl = le16dec(p);
			link = sta_ctrl & 15;
			if (link >= IEEE80211_MLO_LINKS || (ml.links & (1U << link)))
				return (EINVAL);
			ml.links |= 1U << link;
			profile = &ml.profile[link];
			profile->complete = (sta_ctrl & 0x10) != 0;
			fields = 1;
			if (sta_ctrl & 0x20) fields += 6;
			if (sta_ctrl & 0x40) fields += 2;
			if (sta_ctrl & 0x80) fields += 8;
			if (sta_ctrl & 0x100) fields += 2;
			if (sta_ctrl & 0x200) fields += (sta_ctrl & 0x400) ? 2 : 1;
			if (sta_ctrl & 0x800) fields++;
			if (fields > p[2])
				return (EMSGSIZE);
			if (sta_ctrl & 0x20) {
				if (!ieee80211_mlo_addr_valid(p + 3))
					return (EINVAL);
				profile->has_addr = true;
				memcpy(profile->addr, p + 3, sizeof(profile->addr));
			}
		}
		previous = id;
		previous_len = length;
		p += length;
	}
	if (p != end)
		return (EMSGSIZE);
	*out = ml;
	return (0);
}

#endif
