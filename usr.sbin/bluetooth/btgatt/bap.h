/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * LE Audio Published Audio Capabilities and ASCS control point framing.
 */
#ifndef _BTGATT_BAP_H_
#define _BTGATT_BAP_H_

#define BAP_ASCS 0x184e
#define BAP_PACS 0x1850
#define BAP_SINK_ASE 0x2bc4
#define BAP_SOURCE_ASE 0x2bc5
#define BAP_CONTROL_POINT 0x2bc6
#define BAP_SINK_PAC 0x2bc9
#define BAP_SOURCE_PAC 0x2bcb
#define BAP_CODEC_LC3 6

struct bap_lc3_capability {
	uint16_t frequency_mask, min_octets, max_octets;
	uint8_t duration_mask, channel_mask, max_frames;
};

static inline bool
bap_ltv_valid(const uint8_t *p, size_t len)
{
	while (len != 0) {
		size_t n = *p + 1U;

		if (n < 2 || n > len)
			return (false);
		p += n;
		len -= n;
	}
	return (true);
}

static inline bool
bap_lc3_capability(const uint8_t *p, size_t len, struct bap_lc3_capability *cap)
{
	uint8_t seen = 0;

	*cap = (struct bap_lc3_capability){ .channel_mask = 1, .max_frames = 1 };
	if (!bap_ltv_valid(p, len))
		return (false);
	while (len != 0) {
		size_t n = *p + 1U;
		uint8_t type = p[1];

		if (type >= 1 && type <= 5) {
			if (seen & (1U << type))
				return (false);
			seen |= 1U << type;
		}
		switch (type) {
		case 1:
			if (n != 4)
				return (false);
			cap->frequency_mask = le16dec(p + 2);
			break;
		case 2:
			if (n != 3)
				return (false);
			cap->duration_mask = p[2] & 3;
			break;
		case 3:
			if (n != 3)
				return (false);
			cap->channel_mask = p[2];
			break;
		case 4:
			if (n != 6)
				return (false);
			cap->min_octets = le16dec(p + 2);
			cap->max_octets = le16dec(p + 4);
			break;
		case 5:
			if (n != 3)
				return (false);
			cap->max_frames = p[2];
			break;
		}
		p += n;
		len -= n;
	}
	return (cap->frequency_mask != 0 && cap->duration_mask != 0 &&
	    cap->channel_mask != 0 && cap->min_octets != 0 &&
	    cap->max_octets >= cap->min_octets && cap->max_frames != 0);
}

typedef void bap_pac_handler(const void *, const uint8_t *, const struct bap_lc3_capability *);

static inline bool
bap_parse_pacs(const uint8_t *p, size_t len, bap_pac_handler *handler, const void *arg)
{
	struct bap_lc3_capability capability;
	const uint8_t *codec;
	unsigned int records;
	size_t n;

	if (len == 0)
		return (false);
	records = *p++;
	len--;
	for (unsigned int i = 0; i < records; i++) {
		if (len < 6)
			return (false);
		codec = p;
		n = p[5];
		p += 6;
		len -= 6;
		if (n >= len)
			return (false);
		if (codec[0] == BAP_CODEC_LC3 &&
		    (!bap_lc3_capability(p, n, &capability) ||
		    le16dec(codec + 1) != 0 || le16dec(codec + 3) != 0))
			return (false);
		p += n;
		len -= n;
		n = *p++;
		len--;
		if (n > len || !bap_ltv_valid(p, n))
			return (false);
		if (handler != NULL)
			handler(arg, codec, codec[0] == BAP_CODEC_LC3 ? &capability : NULL);
		p += n;
		len -= n;
	}
	return (len == 0);
}

static inline size_t
bap_config_codec(uint8_t *p, uint8_t ase, uint8_t frequency,
    uint8_t duration, uint16_t octets, uint8_t phy)
{
	if (ase == 0 || frequency == 0 || frequency > 13 || duration > 1 ||
	    octets < 20 || octets > 400 || phy < 1 || phy > 3)
		return (0);
	/* One ASE, low target latency, LC3 codec, one frame per SDU. */
	const uint8_t prefix[] = {1, 1, ase, 1, phy, BAP_CODEC_LC3, 0, 0, 0, 0, 13};
	const uint8_t config[] = {2, 1, frequency, 2, 2, duration,
	    3, 4, octets & 0xff, octets >> 8, 2, 5, 1};
	memcpy(p, prefix, sizeof(prefix));
	memcpy(p + sizeof(prefix), config, sizeof(config));
	return (sizeof(prefix) + sizeof(config));
}

static inline size_t
bap_config_qos(uint8_t *p, uint8_t ase, uint8_t cig, uint8_t cis,
    uint32_t interval, uint8_t framing, uint8_t phy, uint16_t sdu,
    uint8_t rtn, uint16_t latency, uint32_t delay)
{
	if (ase == 0 || cig > 0xef || cis > 0xef || interval < 255 ||
	    interval > 0xfffff || framing > 1 || phy < 1 || phy > 3 ||
	    sdu == 0 || sdu > 0xfff || rtn > 15 || latency < 5 ||
	    latency > 4000 || delay > 0xffffff)
		return (0);
	p[0] = 2;
	p[1] = 1;
	p[2] = ase;
	p[3] = cig;
	p[4] = cis;
	le16enc(p + 5, interval);
	p[7] = interval >> 16;
	p[8] = framing;
	p[9] = phy;
	le16enc(p + 10, sdu);
	p[12] = rtn;
	le16enc(p + 13, latency);
	le16enc(p + 15, delay);
	p[17] = delay >> 16;
	return (18);
}

#endif
