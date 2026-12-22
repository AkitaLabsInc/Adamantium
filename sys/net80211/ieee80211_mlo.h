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
#define IEEE80211_MLO_TIDS 8
#define IEEE80211_MLO_LINK_MASK ((1U << IEEE80211_MLO_LINKS) - 1)

#define IEEE80211_TTLM_DOWNLINK 0
#define IEEE80211_TTLM_UPLINK 1
#define IEEE80211_TTLM_BOTH 2
#define IEEE80211_TTLM_DEFAULT 0x04
#define IEEE80211_TTLM_SWITCH_TIME 0x08
#define IEEE80211_TTLM_DURATION 0x10
#define IEEE80211_TTLM_SINGLE_OCTET 0x20

struct net80211_mlo_link {
	uint8_t addr[6];
	uint16_t control, beacon_interval, capability, status;
	uint64_t tsf_offset;
	uint8_t dtim_count, dtim_period, bss_change_count;
	bool has_addr, complete;
};

struct net80211_mlo_basic {
	uint8_t mld_addr[6], reporting_link;
	uint16_t control, eml_cap, mld_cap, ext_mld_cap, links;
	struct net80211_mlo_link profile[IEEE80211_MLO_LINKS];
};

struct net80211_mlo_ttlm {
	uint16_t links[IEEE80211_MLO_TIDS];
	uint16_t switch_time;
	uint32_t duration;
	uint8_t direction, present;
	bool is_default, has_switch_time, has_duration;
};

/* Parse the optional fields in on-air order, including short link bitmaps. */
static inline int
ieee80211_mlo_parse_ttlm(const uint8_t *ie, size_t len,
    struct net80211_mlo_ttlm *out)
{
	struct net80211_mlo_ttlm map = {0};
	const uint8_t *p;
	uint8_t control;
	size_t left, width;

	if (out == NULL)
		return (EINVAL);
	memset(out, 0, sizeof(*out));
	if (ie == NULL || len < 4 || ie[0] != IEEE80211_ELEMID_EXTFIELD ||
	    ie[2] != IEEE80211_ELEMID_EXT_TID_TO_LINK_MAPPING ||
	    (size_t)ie[1] + 2 != len)
		return (EINVAL);
	control = ie[3];
	map.direction = control & 3;
	if (map.direction == 3 || (control & 0xc0) != 0)
		return (EINVAL);
	map.is_default = (control & IEEE80211_TTLM_DEFAULT) != 0;
	map.has_switch_time = (control & IEEE80211_TTLM_SWITCH_TIME) != 0;
	map.has_duration = (control & IEEE80211_TTLM_DURATION) != 0;
	p = ie + 4;
	left = len - 4;
	if (!map.is_default) {
		if (left == 0 || *p == 0)
			return (EINVAL);
		map.present = *p++;
		left--;
	}
	if (map.has_switch_time) {
		if (left < 2)
			return (EMSGSIZE);
		map.switch_time = le16dec(p);
		p += 2;
		left -= 2;
	}
	if (map.has_duration) {
		if (left < 3)
			return (EMSGSIZE);
		map.duration = le16dec(p) | (uint32_t)p[2] << 16;
		p += 3;
		left -= 3;
	}
	width = (control & IEEE80211_TTLM_SINGLE_OCTET) != 0 ? 1 : 2;
	for (unsigned int tid = 0; tid < IEEE80211_MLO_TIDS; tid++) {
		if ((map.present & (1U << tid)) == 0)
			continue;
		if (left < width)
			return (EMSGSIZE);
		map.links[tid] = width == 1 ? *p : le16dec(p);
		if (map.links[tid] == 0 || (map.links[tid] & ~IEEE80211_MLO_LINK_MASK) != 0)
			return (EINVAL);
		p += width;
		left -= width;
	}
	if (left != 0)
		return (EINVAL);
	*out = map;
	return (0);
}

/*
 * Apply an immediately effective negotiated map to the setup links. Preserve
 * omitted TIDs and reject the entire operation if any TID would lose its
 * usable link. Timed advertisements must first be synchronized to the TSF.
 */
static inline int
ieee80211_mlo_apply_ttlm(const struct net80211_mlo_ttlm *map,
    uint16_t setup, uint16_t uplink[IEEE80211_MLO_TIDS],
    uint16_t downlink[IEEE80211_MLO_TIDS])
{
	uint16_t tx[IEEE80211_MLO_TIDS], rx[IEEE80211_MLO_TIDS];

	if (map == NULL || setup == 0 || (setup & ~IEEE80211_MLO_LINK_MASK) != 0 ||
	    map->direction > IEEE80211_TTLM_BOTH || map->has_switch_time ||
	    map->has_duration)
		return (EINVAL);
	for (unsigned int tid = 0; tid < IEEE80211_MLO_TIDS; tid++) {
		uint16_t links = map->is_default ? setup : map->links[tid];

		if ((links & ~setup) != 0)
			return (EINVAL);
		tx[tid] = uplink[tid] != 0 ? uplink[tid] : setup;
		rx[tid] = downlink[tid] != 0 ? downlink[tid] : setup;
		if (links != 0) {
			if (map->direction != IEEE80211_TTLM_DOWNLINK)
				tx[tid] = links;
			if (map->direction != IEEE80211_TTLM_UPLINK)
				rx[tid] = links;
		}
		if (((tx[tid] | rx[tid]) & ~setup) != 0 ||
		    tx[tid] == 0 || rx[tid] == 0)
			return (EINVAL);
	}
	memcpy(uplink, tx, sizeof(tx));
	memcpy(downlink, rx, sizeof(rx));
	return (0);
}

/* A driver link switch must leave a usable transmit and receive path per TID. */
static inline bool
ieee80211_mlo_active_valid(uint16_t active, uint16_t usable,
    const uint16_t uplink[IEEE80211_MLO_TIDS],
    const uint16_t downlink[IEEE80211_MLO_TIDS])
{
	if (active == 0 || (active & ~usable) != 0 ||
	    (usable & ~IEEE80211_MLO_LINK_MASK) != 0)
		return (false);
	for (unsigned int tid = 0; tid < IEEE80211_MLO_TIDS; tid++)
		if ((active & uplink[tid]) == 0 || (active & downlink[tid]) == 0)
			return (false);
	return (true);
}

/* Beacon/probe-response advertised mappings apply to both directions and
 * all eight TIDs equally. An AP may advertise links we did not set up. */
static inline int
ieee80211_mlo_advertised_links(const struct net80211_mlo_ttlm *map,
    uint16_t setup, uint16_t *links)
{
	uint16_t mask;

	if (map == NULL || links == NULL || setup == 0 ||
	    (setup & ~IEEE80211_MLO_LINK_MASK) != 0 || map->direction != IEEE80211_TTLM_BOTH)
		return (EINVAL);
	if (map->is_default)
		mask = setup;
	else {
		if (map->present != 0xff || map->links[0] == 0 ||
		    (map->links[0] & ~IEEE80211_MLO_LINK_MASK) != 0)
			return (EINVAL);
		for (unsigned int tid = 1; tid < IEEE80211_MLO_TIDS; tid++)
			if (map->links[tid] != map->links[0])
				return (EINVAL);
		mask = setup & map->links[0];
	}
	if (mask == 0)
		return (ENETUNREACH);
	*links = mask;
	return (0);
}

/* Mapping Switch Time is TSF bits 10..25, not an absolute timestamp.
 * Use the timestamp of the beacon carrying the map. A large backwards
 * distance may be an old announcement rather than a future switch. */
static inline int
ieee80211_mlo_switch_delay(const struct net80211_mlo_ttlm *map,
    uint64_t beacon_tsf, uint64_t *delay_us)
{
	uint16_t delta;

	if (map == NULL || delay_us == NULL || !map->has_switch_time)
		return (EINVAL);
	delta = (uint16_t)(map->switch_time - (uint16_t)(beacon_tsf >> 10));
	if (delta >= 0x8000)
		return (ESTALE);
	*delay_us = delta == 0 ? 0 : (uint64_t)delta * 1024 - (beacon_tsf & 1023);
	return (0);
}

/*
 * Determine when a driver should begin preparing the new radio context.
 * Both the scan age and the preparation latency are in microseconds.
 * Keep the actual advertised switch deadline separate from preparation.
 */
static inline int
ieee80211_mlo_prepare_delay(const struct net80211_mlo_ttlm *map,
    uint64_t beacon_tsf, uint64_t age_us, uint64_t preparation_us,
    uint64_t *switch_us, uint64_t *prepare_us)
{
	uint64_t delay;
	int error;

	if (switch_us == NULL || prepare_us == NULL)
		return (EINVAL);
	error = ieee80211_mlo_switch_delay(map, beacon_tsf, &delay);
	if (error != 0)
		return (error);
	if (age_us > delay)
		return (ESTALE);
	*switch_us = delay - age_us;
	*prepare_us = *switch_us > preparation_us ?
	    *switch_us - preparation_us : 0;
	return (0);
}

/* Choose an active link set for a management transition. Every TID needs
 * a usable path in both directions. Retain existing links when possible,
 * then prefer the smallest set satisfying the hardware concurrency budget. */
static inline uint16_t
ieee80211_mlo_choose_active(uint16_t usable, uint16_t preferred, unsigned int limit,
    const uint16_t uplink[IEEE80211_MLO_TIDS],
    const uint16_t downlink[IEEE80211_MLO_TIDS])
{
	uint16_t best = 0;
	unsigned int best_changes = IEEE80211_MLO_LINKS + 1, best_count = best_changes;

	if (limit == 0 || (usable & ~IEEE80211_MLO_LINK_MASK) != 0)
		return (0);
	preferred &= usable;
	/* A single radio must cover all TIDs on the same link. Avoid
	 * enumerating up to 32767 subsets in this common case. Preserve
	 * the descending-mask tie break of the general search. */
	if (limit == 1) {
		uint16_t common = usable;

		for (unsigned int tid = 0; tid < IEEE80211_MLO_TIDS; tid++)
			common &= uplink[tid] & downlink[tid];
		if ((common & preferred) != 0)
			common &= preferred;
		for (uint16_t bit = 1U << (IEEE80211_MLO_LINKS - 1);
		    bit != 0; bit >>= 1)
			if ((common & bit) != 0)
				return (bit);
		return (0);
	}
	if ((unsigned int)__builtin_popcount(preferred) <= limit &&
	    ieee80211_mlo_active_valid(preferred, usable, uplink, downlink))
		return (preferred);
	for (uint16_t mask = usable; mask != 0; mask = (mask - 1) & usable) {
		unsigned int count = __builtin_popcount(mask);
		unsigned int changes = __builtin_popcount(mask ^ preferred);

		if (count > limit || changes > best_changes ||
		    (changes == best_changes && count >= best_count) ||
		    !ieee80211_mlo_active_valid(mask, usable, uplink, downlink))
			continue;
		best = mask;
		best_changes = changes;
		best_count = count;
		if (changes == 0)
			break;
	}
	return (best);
}

/*
 * Plan a timed AP-advertised change without altering negotiated TID maps.
 * A driver must supply the setup links with installed keys and permitted
 * channel contexts, then revalidate those inputs at the actual switch.
 * A nonzero stop_first mask requires a break before new radios can start.
 */
struct net80211_mlo_transition {
	uint64_t prepare_us, switch_us;
	uint16_t target, start, stop, stop_first;
};

static inline int
ieee80211_mlo_plan_switch(const struct net80211_mlo_ttlm *map,
    uint64_t beacon_tsf, uint64_t age_us, uint64_t preparation_us,
    uint16_t setup, uint16_t ready, uint16_t active, unsigned int limit,
    const uint16_t uplink[IEEE80211_MLO_TIDS],
    const uint16_t downlink[IEEE80211_MLO_TIDS],
    struct net80211_mlo_transition *out)
{
	struct net80211_mlo_transition plan = {0};
	uint16_t advertised;
	int error;

	if (out == NULL || uplink == NULL || downlink == NULL || limit == 0 ||
	    ((active | ready) & ~setup) != 0 ||
	    (unsigned int)__builtin_popcount(active) > limit)
		return (EINVAL);
	error = ieee80211_mlo_advertised_links(map, setup, &advertised);
	if (error != 0)
		return (error);
	error = ieee80211_mlo_prepare_delay(map, beacon_tsf, age_us,
	    preparation_us, &plan.switch_us, &plan.prepare_us);
	if (error != 0)
		return (error);
	plan.target = ieee80211_mlo_choose_active(advertised & ready,
	    active, limit, uplink, downlink);
	if (plan.target == 0)
		return (ENETUNREACH);
	plan.start = plan.target & ~active;
	plan.stop = active & ~plan.target;
	if (plan.start != 0 && preparation_us > plan.switch_us)
		return (ETIMEDOUT);
	if ((unsigned int)__builtin_popcount(active | plan.target) > limit)
		plan.stop_first = plan.stop;
	*out = plan;
	return (0);
}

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
ieee80211_mlo_parse_basic_frame(const uint8_t *ie, size_t len,
    bool association_response, struct net80211_mlo_basic *out)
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
			const uint8_t *info;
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
			profile->control = sta_ctrl;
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
			info = p + 3;
			if (sta_ctrl & 0x20) {
				if (!ieee80211_mlo_addr_valid(info))
					return (EINVAL);
				profile->has_addr = true;
				memcpy(profile->addr, info, sizeof(profile->addr));
				info += 6;
			}
			if (sta_ctrl & 0x40) {
				profile->beacon_interval = le16dec(info);
				info += 2;
			}
			if (sta_ctrl & 0x80) {
				profile->tsf_offset = le64dec(info);
				info += 8;
			}
			if (sta_ctrl & 0x100) {
				profile->dtim_count = info[0];
				profile->dtim_period = info[1];
				info += 2;
			}
			if (sta_ctrl & 0x200)
				info += (sta_ctrl & 0x400) ? 2 : 1;
			if (sta_ctrl & 0x800)
				profile->bss_change_count = *info;
			if (association_response) {
				/* The per-STA response body starts after STA Info;
				 * it contains Capability and Status, without AID. */
				size_t offset = 2 + p[2];
				if (length - offset < 4)
					return (EMSGSIZE);
				profile->capability = le16dec(p + offset);
				profile->status = le16dec(p + offset + 2);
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

static inline int
ieee80211_mlo_parse_basic(const uint8_t *ie, size_t len,
    struct net80211_mlo_basic *out)
{
	return (ieee80211_mlo_parse_basic_frame(ie, len, false, out));
}

/*
 * Validate the link admissions in a successful association response before
 * allocating driver resources or installing keys. The reporting link was
 * accepted by the outer response. Each requested secondary link must have a
 * response profile; rejected links are excluded from the resulting mask.
 */
static inline int
ieee80211_mlo_assoc_links(const uint8_t *ie, size_t len,
    const struct net80211_mlo_basic *discovery, uint8_t reporting_link,
    const uint8_t reporting_bssid[6], uint16_t requested,
    struct net80211_mlo_basic *response, uint16_t *accepted)
{
	struct net80211_mlo_basic ml;
	uint16_t links;
	int error;

	if (discovery == NULL || response == NULL || accepted == NULL ||
	    reporting_bssid == NULL || reporting_link >= IEEE80211_MLO_LINKS ||
	    !ieee80211_mlo_addr_valid(reporting_bssid) ||
	    !(requested & (1U << reporting_link)) ||
	    (requested & ~IEEE80211_MLO_LINK_MASK) != 0 ||
	    (requested & ~discovery->links) != 0)
		return (EINVAL);
	error = ieee80211_mlo_parse_basic_frame(ie, len, true, &ml);
	if (error != 0)
		return (error);
	links = 1U << reporting_link;
	if (memcmp(ml.mld_addr, discovery->mld_addr, 6) != 0 ||
	    (ml.reporting_link != 0xff && ml.reporting_link != reporting_link) ||
	    (ml.links | links) != requested ||
	    (ml.reporting_link == 0xff && (ml.links & links) != 0))
		return (EINVAL);
	for (unsigned int link = 0; link < IEEE80211_MLO_LINKS; link++) {
		const struct net80211_mlo_link *profile = &ml.profile[link];

		if (link == reporting_link || !(requested & (1U << link)) ||
		    profile->status != 0)
			continue;
		if (!profile->complete || !profile->has_addr ||
		    !(profile->control & 0x800) ||
		    !discovery->profile[link].has_addr ||
		    memcmp(discovery->profile[link].addr, profile->addr, 6) != 0 ||
		    memcmp(reporting_bssid, profile->addr, 6) == 0)
			return (EINVAL);
		for (unsigned int previous = 0; previous < link; previous++)
			if (previous != reporting_link && (links & (1U << previous)) &&
			    memcmp(ml.profile[previous].addr, profile->addr, 6) == 0)
				return (EINVAL);
		links |= 1U << link;
	}
	ml.reporting_link = reporting_link;
	ml.links = requested;
	*response = ml;
	*accepted = links;
	return (0);
}

#endif
