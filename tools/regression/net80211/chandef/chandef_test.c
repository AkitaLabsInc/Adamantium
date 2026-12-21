/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#include <sys/param.h>
#include <sys/kernel.h>
#include <sys/module.h>
#include <sys/systm.h>

#include <net/cfg80211.h>
#include <dev/sdio/sdio_transfer.h>

#define CHECK(expr) do { \
	if (!(expr)) { \
		printf("chandef_test: %s failed at line %d\n", #expr, __LINE__); \
		return (EINVAL); \
	} \
} while (0)

static int
test_channels(void)
{
	static struct wiphy wiphy;
	struct linuxkpi_ieee80211_channel channels[16] = {0};
	struct ieee80211_sband_iftype_data iftype = {0};
	struct ieee80211_supported_band band = {
	    .band = NL80211_BAND_6GHZ, .channels = channels,
	    .n_channels = nitems(channels), .iftype_data = &iftype,
	    .n_iftype_data = 1 };
	struct cfg80211_chan_def cd = { .chan = &channels[3],
	    .width = NL80211_CHAN_WIDTH_320, .center_freq1 = 6105 };
	struct cfg80211_chan_def other;
	uint8_t he6[] = { IEEE80211_ELEMID_EXTFIELD, 12,
	    IEEE80211_ELEMID_EXT_HE_OPER, 0, 0, 2, 0, 0, 0, 5, 0, 5, 0, 12 };
	uint8_t s1g[] = { IEEE80211_ELEMID_SIG_OP, 6, 0x26, 1, 12, 14, 0, 0 };

	/* The SDIO transport is also used by wireless radio ports. */
	CHECK(sdio_transfer_range(0x1ffff, 1, true));
	CHECK(!sdio_transfer_range(0x1ffff, 2, true));
	CHECK(sdio_transfer_range(0x1ffff, 4096, false));
	CHECK(!sdio_transfer_range(0x20000, 1, false));
	CHECK(sdio_cis_range(SD_IO_CIS_START, 1));
	CHECK(!sdio_cis_range(SD_IO_CIS_START - 1, 1));
	CHECK(sdio_cis_range(SD_IO_CIS_START + SD_IO_CIS_SIZE - 1, 1));
	CHECK(!sdio_cis_range(SD_IO_CIS_START + SD_IO_CIS_SIZE - 1, 2));
	CHECK(!sdio_cis_range(SD_IO_CIS_START + SD_IO_CIS_SIZE, 1));
	CHECK(sdio_byte_count(2048, 2048) == 512);
	CHECK(sdio_byte_count(500, 256) == 256);
	CHECK(sdio_r5_error(0xa5) == 0);
	CHECK(sdio_r5_error(R5_COM_CRC_ERROR) == EILSEQ);
	CHECK(sdio_r5_error(R5_FUNCTION_NUMBER) == ENXIO);
	CHECK(sdio_r5_error(R5_OUT_OF_RANGE) == EINVAL);
	CHECK(sdio_r5_error(R5_ILLEGAL_COMMAND) == EOPNOTSUPP);
	CHECK(sdio_r5_error(R5_ERROR) == EIO);
	CHECK(sdio_irq_enable(0, 2, true) == 5);
	CHECK(sdio_irq_enable(5, 1, true) == 7);
	CHECK(sdio_irq_enable(7, 2, false) == 3);
	CHECK(sdio_irq_enable(3, 1, false) == 0);

	for (unsigned int i = 0; i < nitems(channels); i++) {
		channels[i].center_freq = 5955 + i * 20;
		channels[i].band = NL80211_BAND_6GHZ;
	}
	wiphy.bands[NL80211_BAND_6GHZ] = &band;
	CHECK(cfg80211_channel_is_psc(&channels[1]));
	CHECK(!cfg80211_channel_is_psc(&channels[0]));
	CHECK(cfg80211_get_ies_channel_number(he6, sizeof(he6), NL80211_BAND_6GHZ) == 5);
	CHECK(cfg80211_get_ies_channel_number(he6, sizeof(he6) - 1, NL80211_BAND_6GHZ) == -1);
	CHECK(cfg80211_chandef_valid(&cd));
	CHECK(!cfg80211_chandef_usable(&wiphy, &cd, 0));
	iftype.eht_cap.has_eht = true;
	iftype.eht_cap.eht_cap_elem.phy_cap_info[0] = IEEE80211_EHT_PHY_CAP0_320MHZ_IN_6GHZ;
	CHECK(cfg80211_chandef_usable(&wiphy, &cd, 0));
	cd.punctured = 0xf000;
	CHECK(cfg80211_chandef_valid(&cd));
	cd.punctured = 0xc;
	CHECK(!cfg80211_chandef_valid(&cd));
	cd.punctured = 0x100;
	CHECK(!cfg80211_chandef_valid(&cd));
	cd.punctured = 0;
	cd.center_freq1 = 6125;
	CHECK(!cfg80211_chandef_valid(&cd));
	cd.center_freq1 = 6105;
	channels[10].flags = IEEE80211_CHAN_NO_320MHZ;
	CHECK(!cfg80211_chandef_usable(&wiphy, &cd, 0));
	channels[10].flags = IEEE80211_CHAN_NO_IR;
	CHECK(!cfg80211_chandef_usable(&wiphy, &cd, IEEE80211_CHAN_NO_IR));
	CHECK(cfg80211_chandef_usable(&wiphy, &cd, 0));
	wiphy.bands[NL80211_BAND_6GHZ] = NULL;

	band.band = NL80211_BAND_S1GHZ;
	band.n_channels = 4;
	wiphy.bands[NL80211_BAND_S1GHZ] = &band;
	for (int i = 0; i < band.n_channels; i++) {
		channels[i].center_freq = 915 + i;
		channels[i].freq_offset = 250;
		channels[i].band = NL80211_BAND_S1GHZ;
		channels[i].hw_value = 11 + 2 * i;
	}
	cd = (struct cfg80211_chan_def){ .chan = &channels[1],
	    .width = NL80211_CHAN_WIDTH_4, .center_freq1 = 916,
	    .freq1_offset = 750, .s1g_primary_2mhz = true };
	CHECK(cfg80211_chandef_valid(&cd));
	CHECK(cfg80211_s1g_get_primary_sibling(&wiphy, &cd) == &channels[0]);
	CHECK(!cfg80211_chandef_usable(&wiphy, &cd, 0));
	band.s1g_cap.s1g = true;
	CHECK(!cfg80211_chandef_usable(&wiphy, &cd, 0));
	band.s1g_cap.cap[0] = 0x40; /* Supported channel widths up to 4 MHz. */
	CHECK(cfg80211_chandef_usable(&wiphy, &cd, 0));
	CHECK(linuxkpi_cfg80211_s1g_widths(&wiphy, &channels[1], 0) == (1 | 2 | 4));
	channels[0].flags = IEEE80211_CHAN_NO_IR;
	channels[2].flags = IEEE80211_CHAN_NO_IR;
	CHECK(linuxkpi_cfg80211_s1g_widths(&wiphy, &channels[1], 0) == (1 | 2 | 4));
	CHECK(linuxkpi_cfg80211_s1g_widths(&wiphy, &channels[1],
	    IEEE80211_CHAN_NO_IR) == 1);
	channels[0].flags = channels[2].flags = 0;
	CHECK(linuxkpi_cfg80211_s1g_chandef(&wiphy, s1g, sizeof(s1g), 1, 0, &other));
	CHECK(cfg80211_chandef_identical(&cd, &other));
	CHECK(cfg80211_get_ies_channel_number(s1g, sizeof(s1g), NL80211_BAND_S1GHZ) == 13);
	CHECK(!linuxkpi_cfg80211_s1g_chandef(&wiphy, s1g, sizeof(s1g), 2, 0, &other));
	s1g[2] = 0x28;
	CHECK(!linuxkpi_cfg80211_s1g_chandef(&wiphy, s1g, sizeof(s1g), 1, 0, &other));
	s1g[2] = 0x26;
	other = cd;
	CHECK(cfg80211_chandef_identical(&cd, &other));
	other.freq1_offset--;
	CHECK(!cfg80211_chandef_identical(&cd, &other));
	CHECK(!cfg80211_chandef_valid(&other));
	channels[0].flags = IEEE80211_CHAN_S1G_NO_PRIMARY;
	CHECK(!cfg80211_chandef_usable(&wiphy, &cd, 0));
	channels[0].flags = 0;
	channels[2].flags = IEEE80211_CHAN_NO_4MHZ;
	CHECK(!cfg80211_chandef_usable(&wiphy, &cd, 0));
	CHECK(!linuxkpi_cfg80211_s1g_chandef(&wiphy, s1g, sizeof(s1g), 1, 0, &other));
	wiphy.bands[NL80211_BAND_S1GHZ] = NULL;
	printf("LinuxKPI EHT 320 MHz, puncturing, regulatory and fractional S1G channel checks passed\n");
	return (0);
}

static int
chandef_modevent(module_t mod __unused, int type, void *arg __unused)
{
	switch (type) {
	case MOD_LOAD:
		return (test_channels());
	case MOD_UNLOAD:
		return (0);
	default:
		return (EOPNOTSUPP);
	}
}

static moduledata_t chandef_test = {
	"chandef_test", chandef_modevent, NULL
};
DECLARE_MODULE(chandef_test, chandef_test, SI_SUB_DRIVERS, SI_ORDER_ANY);
MODULE_DEPEND(chandef_test, linuxkpi_wlan, 1, 1, 1);
MODULE_VERSION(chandef_test, 1);
