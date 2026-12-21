/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Verify that a real station association carries the complete response IEs
 * through the routing socket, including a payload larger than an mbuf.
 * Run on two isolated wtap radios, with the AP already configured.
 */
#include <sys/param.h>
#include <sys/endian.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/time.h>

#include <net/if.h>
#include <net/route.h>
#include <net80211/ieee80211.h>
#include <net80211/ieee80211_ioctl.h>
#include <net80211/ieee80211_freebsd.h>

#include <err.h>
#include <poll.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static void
set80211(int fd, const char *name, uint16_t type, uint16_t value,
    void *data, size_t len)
{
	struct ieee80211req req = { .i_type = type, .i_val = value,
	    .i_len = len, .i_data = data };

	strlcpy(req.i_name, name, sizeof(req.i_name));
	if (ioctl(fd, SIOCS80211, &req) != 0)
		err(1, "%s: SIOCS80211 type %u", name, type);
}

static void
check_scan(int fd, const char *name, const char *ssid, bool timing)
{
	uint8_t buffer[24 * 1024];
	struct ieee80211req req = { .i_type = timing ? IEEE80211_IOC_SCAN_RESULTS_V2 :
	    IEEE80211_IOC_SCAN_RESULTS, .i_len = sizeof(buffer), .i_data = buffer };
	size_t header = sizeof(struct ieee80211req_scan_result);

	if (timing)
		header += sizeof(struct ieee80211req_scan_timing);
	strlcpy(req.i_name, name, sizeof(req.i_name));
	if (ioctl(fd, SIOCG80211, &req) != 0)
		err(1, "get scan results");
	for (size_t offset = 0; offset + header <= req.i_len;) {
		const struct ieee80211req_scan_result *sr = (const void *)(buffer + offset);

		if (sr->isr_len < header || sr->isr_len > req.i_len - offset ||
		    sr->isr_ie_off != header || (size_t)sr->isr_ssid_len +
		    sr->isr_meshid_len + sr->isr_ie_len > sr->isr_len - header)
			errx(1, "invalid scan result ABI");
		if (sr->isr_ssid_len == strlen(ssid) &&
		    memcmp(buffer + offset + header, ssid, sr->isr_ssid_len) == 0) {
			if (timing) {
				const struct ieee80211req_scan_timing *t = (const void *)(sr + 1);

				if (le32dec(t->isrt_age_ms) > 30000)
					errx(1, "invalid scan age");
				printf("Native scan V2 TSF=%ju age=%u ms\n",
				    (uintmax_t)le64dec(t->isrt_tsf), le32dec(t->isrt_age_ms));
			}
			return;
		}
		offset += sr->isr_len;
	}
	errx(1, "test SSID missing from scan cache");
}

int
main(int argc, char **argv)
{
	uint8_t app[2 * 257], message[4096];
	struct if_announcemsghdr *ifan = (void *)message;
	struct ifreq flags = {0};
	struct timespec start, now;
	struct pollfd pfd;
	int control, route;
	unsigned int index;
	ssize_t n;

	if (argc != 4 || strlen(argv[3]) > IEEE80211_NWID_LEN)
		errx(1, "usage: assoc_test ap-interface sta-interface ssid");
	index = if_nametoindex(argv[2]);
	if (index == 0)
		err(1, "%s", argv[2]);
	control = socket(AF_INET, SOCK_DGRAM, 0);
	route = socket(PF_ROUTE, SOCK_RAW, 0);
	if (control < 0 || route < 0)
		err(1, "socket");

	for (unsigned int i = 0; i < 2; i++) {
		uint8_t *ie = app + i * 257;

		ie[0] = IEEE80211_ELEMID_VENDOR;
		ie[1] = 255;
		ie[2] = 0x02;
		ie[3] = 0x42;
		ie[4] = 0x99;
		ie[5] = i;
		for (unsigned int j = 6; j < 257; j++)
			ie[j] = i * 17 + j;
	}
	set80211(control, argv[1], IEEE80211_IOC_APPIE,
	    IEEE80211_FC0_SUBTYPE_ASSOC_RESP, app, sizeof(app));
	set80211(control, argv[2], IEEE80211_IOC_SSID, 0, argv[3], strlen(argv[3]));
	strlcpy(flags.ifr_name, argv[2], sizeof(flags.ifr_name));
	if (ioctl(control, SIOCGIFFLAGS, &flags) != 0)
		err(1, "get interface flags");
	flags.ifr_flags |= IFF_UP;
	if (ioctl(control, SIOCSIFFLAGS, &flags) != 0)
		err(1, "start station");

	pfd = (struct pollfd){ .fd = route, .events = POLLIN };
	clock_gettime(CLOCK_MONOTONIC, &start);
	for (;;) {
		clock_gettime(CLOCK_MONOTONIC, &now);
		if (now.tv_sec - start.tv_sec >= 30)
			errx(1, "association response event timed out");
		if (poll(&pfd, 1, 1000) != 1)
			continue;
		n = read(route, message, sizeof(message));
		if (n < (ssize_t)sizeof(*ifan) || ifan->ifan_msglen != n ||
		    ifan->ifan_type != RTM_IEEE80211 || ifan->ifan_index != index ||
		    ifan->ifan_what != RTM_IEEE80211_ASSOC)
			continue;
		struct ieee80211_assoc_event *event = (void *)(ifan + 1);
		size_t len = n - sizeof(*ifan);

		if (len < sizeof(*event) || event->iev_ies_len != len - sizeof(*event))
			errx(1, "association response IEs missing");
		/* The AP publishes both test elements at the end of the response. */
		if (event->iev_ies_len < sizeof(app) ||
		    memcmp(event->iev_ies + event->iev_ies_len - sizeof(app),
		    app, sizeof(app)) != 0)
			errx(1, "association response IE data truncated or corrupted");
		printf("Received %u native association-response IE bytes through PF_ROUTE\n",
		    event->iev_ies_len);
		break;
	}
	check_scan(control, argv[2], argv[3], false);
	check_scan(control, argv[2], argv[3], true);
	close(route);
	close(control);
	return (0);
}
