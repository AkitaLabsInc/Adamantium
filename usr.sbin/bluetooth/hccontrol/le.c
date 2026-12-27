/*
 * le.c
 *
 * Copyright (c) 2015 Takanori Watanabe <takawata@freebsd.org>
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions
 * are met:
 * 1. Redistributions of source code must retain the above copyright
 *    notice, this list of conditions and the following disclaimer.
 * 2. Redistributions in binary form must reproduce the above copyright
 *    notice, this list of conditions and the following disclaimer in the
 *    documentation and/or other materials provided with the distribution.
 *
 * THIS SOFTWARE IS PROVIDED BY THE AUTHOR AND CONTRIBUTORS ``AS IS'' AND
 * ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
 * ARE DISCLAIMED. IN NO EVENT SHALL THE AUTHOR OR CONTRIBUTORS BE LIABLE
 * FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
 * DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS
 * OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
 * HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
 * LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY
 * OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF
 * SUCH DAMAGE.
 *
 * $Id: hccontrol.c,v 1.5 2003/09/05 00:38:24 max Exp $
 */

#include <sys/param.h>
#include <sys/ioctl.h>
#include <sys/sysctl.h>
#include <sys/select.h>
#include <assert.h>
#include <bitstring.h>
#include <err.h>
#include <errno.h>
#include <netgraph/ng_message.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <stdint.h>
#include <time.h>
#define L2CAP_SOCKET_CHECKED
#include <bluetooth.h>
#include <netgraph/bluetooth/include/ng_hci_iso.h>
#include "hccontrol.h"

static int le_set_scan_param(int s, int argc, char *argv[]);
static int le_set_scan_enable(int s, int argc, char *argv[]);
static int parse_param(int argc, char *argv[], char *buf, int *len);
static int le_set_scan_response(int s, int argc, char *argv[]);
static int le_read_supported_states(int s, int argc, char *argv[]);
static int le_read_local_supported_features(int s, int argc ,char *argv[]);
static int set_le_event_mask(int s, uint64_t mask);
static int set_event_mask(int s, uint64_t mask);
static int le_enable(int s, int argc, char *argv[]);
static int le_set_advertising_enable(int s, int argc, char *argv[]);
static int le_set_advertising_param(int s, int argc, char *argv[]);
static int le_read_advertising_channel_tx_power(int s, int argc, char *argv[]);
static int le_scan(int s, int argc, char *argv[]);
static int le_read_white_list_size(int s, int argc, char *argv[]);
static int le_clear_white_list(int s, int argc, char *argv[]);
static int le_add_device_to_white_list(int s, int argc, char *argv[]);
static int le_remove_device_from_white_list(int s, int argc, char *argv[]);
static int le_connect(int s, int argc, char *argv[]);
static int le_read_channel_map(int s, int argc, char *argv[]);
static int le_rand(int s, int argc, char *argv[]);

static int
le_set_scan_param(int s, int argc, char *argv[])
{
	int type;
	int interval;
	int window;
	int adrtype;
	int policy;
	int n;
	double interval_ms, window_ms;
	char *end;

	ng_hci_le_set_scan_parameters_cp cp;
	ng_hci_le_set_scan_parameters_rp rp;

	if (argc != 5)
		return (USAGE);
	
	if (strcmp(argv[0], "active") == 0)
		type = 1;
	else if (strcmp(argv[0], "passive") == 0)
		type = 0;
	else
		return (USAGE);

	interval_ms = strtod(argv[1], &end);
	if (*end != '\0' || !(interval_ms >= 2.5 && interval_ms <= 10240))
		return (USAGE);
	window_ms = strtod(argv[2], &end);
	if (*end != '\0' || !(window_ms >= 2.5 && window_ms <= interval_ms))
		return (USAGE);
	interval = interval_ms / 0.625;
	window = window_ms / 0.625;
	
	if (strcmp(argv[3], "public") == 0)
		adrtype = 0;
	else if (strcmp(argv[3], "random") == 0)
		adrtype = 1;
	else
		return (USAGE);

	if (strcmp(argv[4], "all") == 0)
		policy = 0;
	else if (strcmp(argv[4], "whitelist") == 0)
		policy = 1;
	else
		return (USAGE);

	cp.le_scan_type = type;
	cp.le_scan_interval = htole16(interval);
	cp.own_address_type = adrtype;
	cp.le_scan_window = htole16(window);
	cp.scanning_filter_policy = policy;
	n = sizeof(rp);

	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_SET_SCAN_PARAMETERS), 
		(void *)&cp, sizeof(cp), (void *)&rp, &n) == ERROR)
		return (ERROR);

	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

	return (OK);
}

static int
le_set_scan_enable(int s, int argc, char *argv[])
{
	ng_hci_le_set_scan_enable_cp cp;
	ng_hci_le_set_scan_enable_rp rp;
	int n, enable = 0;

	if (argc != 1)
		return (USAGE);
	  
	if (strcmp(argv[0], "enable") == 0)
		enable = 1;
	else if (strcmp(argv[0], "disable") != 0)
		return (USAGE);

	n = sizeof(rp);
	cp.le_scan_enable = enable;
	cp.filter_duplicates = 0;
	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_SET_SCAN_ENABLE), 
		(void *)&cp, sizeof(cp),
		(void *)&rp, &n) == ERROR)
		return (ERROR);
			
	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

	fprintf(stdout, "LE Scan: %s\n",
		enable? "Enabled" : "Disabled");

	return (OK);
}

static int
parse_param(int argc, char *argv[], char *buf, int *len)
{
	char *buflast  =  buf + (*len);
	char *curbuf = buf;
	char *token,*lenpos;
	int ch;
	int datalen;
	uint16_t value;
	optreset = 1;
	optind = 0;
	while ((ch = getopt(argc, argv , "n:f:u:b:")) != -1) {
		switch(ch){
		case 'n':
			datalen = strlen(optarg);
			if ((curbuf + datalen + 2) >= buflast)
				goto done;
			curbuf[0] = datalen + 1;
			curbuf[1] = 8;
			curbuf += 2;
			memcpy(curbuf, optarg, datalen);
			curbuf += datalen;
			break;
		case 'f':
			if (curbuf+3 > buflast)
				goto done;
			curbuf[0] = 2;
			curbuf[1] = 1;
			curbuf[2] = (uint8_t)strtol(optarg, NULL, 16);
			curbuf += 3;
			break;
		case 'u':
			if ((buf+2) >= buflast)
				goto done;
			lenpos = curbuf;
			curbuf[1] = 2;
			*lenpos = 1;
			curbuf += 2;
			while ((token = strsep(&optarg, ",")) != NULL) {
				value = strtol(token, NULL, 16);
				if ((curbuf+2) >= buflast)
					break;
				curbuf[0] = value &0xff;
				curbuf[1] = (value>>8)&0xff;
				curbuf += 2;
				*lenpos += 2;
			}
			break;
		case 'b':
			datalen = 1;
			token = optarg;
			while ((token = strchr(token, ',')) != NULL) {
				datalen++;
				token++;
			}
			if ((curbuf + datalen + 1) >= buflast)
				goto done;
			curbuf[0] = datalen;
			curbuf++;
			token = optarg;
			while ((token = strsep(&optarg, ",")) != NULL) {
				value = strtol(token, NULL, 16);
				curbuf[0] = value & 0xff;
				curbuf++;
			}
		}
	}
done:
	*len = curbuf - buf;

	return (OK);
}

static int
le_set_scan_response(int s, int argc, char *argv[])
{
	ng_hci_le_set_scan_response_data_cp cp;
	ng_hci_le_set_scan_response_data_rp rp;
	int n;
	int len;
	char buf[NG_HCI_ADVERTISING_DATA_SIZE];

	len = sizeof(buf);
	parse_param(argc, argv, buf, &len);
	memset(cp.scan_response_data, 0, sizeof(cp.scan_response_data));
	cp.scan_response_data_length = len;
	memcpy(cp.scan_response_data, buf, len);
	n = sizeof(rp);
	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
			NG_HCI_OCF_LE_SET_SCAN_RESPONSE_DATA), 
			(void *)&cp, sizeof(cp),
			(void *)&rp, &n) == ERROR)
		return (ERROR);
			
	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

	return (OK);
}

static int
le_read_local_supported_features(int s, int argc ,char *argv[])
{
	ng_hci_le_read_local_supported_features_rp rp;
	int n = sizeof(rp);

	union {
		uint64_t raw;
		uint8_t octets[8];
	} le_features;

	char buffer[2048];

	if (hci_simple_request(s,
			NG_HCI_OPCODE(NG_HCI_OGF_LE,
			NG_HCI_OCF_LE_READ_LOCAL_SUPPORTED_FEATURES), 
			(void *)&rp, &n) == ERROR)
		return (ERROR);

	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

	le_features.raw = rp.le_features;

	fprintf(stdout, "LE Features: ");
	for(int i = 0; i < 8; i++)
                fprintf(stdout, " %#02x", le_features.octets[i]);
	fprintf(stdout, "\n%s\n", hci_le_features2str(le_features.octets, 
		buffer, sizeof(buffer)));
	fprintf(stdout, "\n");

	return (OK);
}

static int
le_print_feature_pages(const uint8_t *features, unsigned int highest, unsigned int valid)
{
	static const char *const names[] = {
		[0] = "Monitoring advertisers",
		[1] = "Frame space update",
		[2] = "UTP OTA mode",
		[3] = "UTP HCI mode",
		[8] = "Shorter connection intervals",
		[9] = "Shorter connection intervals (host)",
		[10] = "Flushable ACL data",
		[11] = "Channel sounding enhancement 1",
		[12] = "Encryption key schedule",
		[13] = "High data throughput",
		[14] = "Receive HDT6",
		[15] = "Transmit HDT6",
		[16] = "Receive HDT7.5",
		[17] = "Transmit HDT7.5",
		[18] = "HDT packet format 1",
		[19] = "Link quality feedback",
		[20] = "HDT isochronous broadcaster",
		[21] = "HDT synchronized receiver",
		[22] = "CIS parameter update",
		[23] = "CIS parameter update (host)",
		[24] = "CIS transport latency change",
		[25] = "CIS transport latency change (host)",
		[26] = "Opportunistic encryption (host)",
		[27] = "Data-change-driven private address updates",
	};
	char buffer[2048];
	uint8_t page0[NG_HCI_FEATURES_SIZE];
	unsigned int bits;

	if (highest > NG_HCI_LE_MAX_FEATURE_PAGE || valid > NG_HCI_LE_MAX_FEATURE_PAGE) {
		errno = EPROTO;
		return (ERROR);
	}
	memcpy(page0, features, sizeof(page0));
	printf("LE feature page 0:\n%s\n", hci_le_features2str(page0, buffer, sizeof(buffer)));
	printf("Highest supported feature page: %u; highest available page: %u\n", highest, valid);
	bits = 64 + MIN(highest, valid) * 192;
	for (unsigned int bit = 64; bit < bits; bit++) {
		if ((features[bit / 8] & (1U << (bit % 8))) == 0)
			continue;
		printf("Feature %u: %s\n", bit,
		    bit - 64 < nitems(names) && names[bit - 64] != NULL ? names[bit - 64] : "set");
	}
	return (OK);
}

static int
le_read_all_local_features(int s, int argc, char *argv[] __unused)
{
	ng_hci_le_read_all_local_features_rp rp;
	int n = sizeof(rp);

	if (argc != 0)
		return (USAGE);
	if (hci_simple_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
	    NG_HCI_OCF_LE_READ_ALL_LOCAL_SUPPORTED_FEATURES), (void *)&rp, &n) == ERROR)
		return (ERROR);
	if (rp.status != 0) {
		fprintf(stderr, "Status: %s [%#02x]\n",
		    hci_status2str(rp.status), rp.status);
		return (FAILED);
	}
	if (n != sizeof(rp)) {
		errno = EMSGSIZE;
		return (ERROR);
	}
	return (le_print_feature_pages(rp.features, rp.max_page, rp.max_page));
}

static int
le_read_supported_states(int s, int argc, char *argv[])
{
	ng_hci_le_read_supported_states_rp rp;
	int n = sizeof(rp);

	if (hci_simple_request(s, NG_HCI_OPCODE(
					NG_HCI_OGF_LE,
					NG_HCI_OCF_LE_READ_SUPPORTED_STATES),
			       		(void *)&rp, &n) == ERROR)
		return (ERROR);

	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

	fprintf(stdout, "LE States: %jx\n", rp.le_states);
	
	return (OK); 
}

static int
set_le_event_mask(int s, uint64_t mask)
{
	ng_hci_le_set_event_mask_cp semc;
	ng_hci_le_set_event_mask_rp rp;  
	int i, n;
	
	n = sizeof(rp);
	
	for (i=0; i < NG_HCI_LE_EVENT_MASK_SIZE; i++) {
		semc.event_mask[i] = mask&0xff;
		mask >>= 8;
	}
	if(hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
			NG_HCI_OCF_LE_SET_EVENT_MASK),
			(void *)&semc, sizeof(semc), (void *)&rp, &n) == ERROR)
		return (ERROR);

	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}
	
	return (OK);
}

static int
set_event_mask(int s, uint64_t mask)
{
	ng_hci_set_event_mask_cp semc;
	ng_hci_set_event_mask_rp rp;  
	int i, n;
	
	n = sizeof(rp);
	
	for (i=0; i < NG_HCI_EVENT_MASK_SIZE; i++) {
		semc.event_mask[i] = mask&0xff;
		mask >>= 8;
	}
	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_HC_BASEBAND,
			NG_HCI_OCF_SET_EVENT_MASK),
			(void *)&semc, sizeof(semc), (void *)&rp, &n) == ERROR)
		return (ERROR);

	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}
	
	return (OK);
}

static
int le_enable(int s, int argc, char *argv[])
{
	ng_hci_le_read_local_supported_features_rp features;
	uint64_t mask, cis_mask = 0;
	int result, n;

	if (argc != 1)
		return (USAGE);
	
	if (strcasecmp(argv[0], "enable") == 0) {
		result = set_event_mask(s, NG_HCI_EVENT_MASK_DEFAULT |
			       NG_HCI_EVENT_MASK_LE);
		if (result != OK)
			return result;
		mask = NG_HCI_LE_EVENT_MASK_ALL;
		n = sizeof(features);
		if (hci_simple_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		    NG_HCI_OCF_LE_READ_LOCAL_SUPPORTED_FEATURES),
		    (void *)&features, &n) == OK && n == sizeof(features) &&
		    features.status == 0) {
			uint64_t caps = le64toh(features.le_features);

			if ((caps & NG_HCI_LE_FEATURE_EXT_ADV) != 0)
				mask |= NG_HCI_LE_EVENT_MASK_EXT_SCAN;
			if ((caps & (NG_HCI_LE_FEATURE_CIS_CENTRAL |
			    NG_HCI_LE_FEATURE_CIS_PERIPHERAL)) != 0)
				cis_mask = NG_HCI_LE_EVENT_MASK_CIS;
		}
		mask |= cis_mask;
		result = set_le_event_mask(s, mask | NG_HCI_LE_EVENT_MASK_LINK_UPDATES |
		    NG_HCI_LE_EVENT_MASK_ENH_CONN | NG_HCI_LE_EVENT_MASK_EXT_FEATURES |
		    (cis_mask != 0 ? NG_HCI_LE_EVENT_MASK_CIS_NEW : 0));
		if (result == FAILED)
			result = set_le_event_mask(s, mask | NG_HCI_LE_EVENT_MASK_LINK_UPDATES |
			    NG_HCI_LE_EVENT_MASK_ENH_CONN | NG_HCI_LE_EVENT_MASK_EXT_FEATURES);
		if (result == FAILED)
			result = set_le_event_mask(s, mask | NG_HCI_LE_EVENT_MASK_LINK_UPDATES |
			    NG_HCI_LE_EVENT_MASK_ENH_CONN);
		if (result == FAILED)
			result = set_le_event_mask(s, mask);
		if (result == FAILED && mask != (NG_HCI_LE_EVENT_MASK_ALL | cis_mask))
			result = set_le_event_mask(s, NG_HCI_LE_EVENT_MASK_ALL | cis_mask);
		if (result == OK) {
			fprintf(stdout, "LE enabled\n"); 
			return (OK);
		} else
			return result;
	} else if (strcasecmp(argv[0], "disable") == 0) {
		result = set_event_mask(s, NG_HCI_EVENT_MASK_DEFAULT);
		if (result == OK) {
			fprintf(stdout, "LE disabled\n"); 
			return (OK);
		} else
			return result;
	} else
		return (USAGE);
}

static int
le_set_advertising_enable(int s, int argc, char *argv[])
{
	ng_hci_le_set_advertise_enable_cp cp;
	ng_hci_le_set_advertise_enable_rp rp;
	int n, enable = 0;

	if (argc != 1)
		return USAGE;
	  
	if (strcmp(argv[0], "enable") == 0)
		enable = 1;
	else if (strcmp(argv[0], "disable") != 0)
		return USAGE;

	n = sizeof(rp);
	cp.advertising_enable = enable;
	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_SET_ADVERTISE_ENABLE), 
		(void *)&cp, sizeof(cp), (void *)&rp, &n) == ERROR)
		return (ERROR);
			
	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}
        fprintf(stdout, "LE Advertising %s\n", (enable ? "enabled" : "disabled"));

	return (OK);
}

static int
le_set_advertising_param(int s, int argc, char *argv[])
{
	ng_hci_le_set_advertising_parameters_cp cp;
	ng_hci_le_set_advertising_parameters_rp rp;

	int n, ch;

	cp.advertising_interval_min = 0x800;
	cp.advertising_interval_max = 0x800;
	cp.advertising_type = 0;
	cp.own_address_type = 0;
	cp.direct_address_type = 0;

	cp.advertising_channel_map = 7;
	cp.advertising_filter_policy = 0;

	optreset = 1;
	optind = 0;
	while ((ch = getopt(argc, argv , "m:M:t:o:p:a:c:f:")) != -1) {
		switch(ch) {
		case 'm':
			cp.advertising_interval_min =
				(uint16_t)(strtod(optarg, NULL)/0.625);
			break;
		case 'M':
			cp.advertising_interval_max =
				(uint16_t)(strtod(optarg, NULL)/0.625);
			break;
		case 't':
			cp.advertising_type =
				(uint8_t)strtod(optarg, NULL);
			break;
		case 'o':
			cp.own_address_type =
				(uint8_t)strtod(optarg, NULL);
			break;
		case 'p':
			cp.direct_address_type =
				(uint8_t)strtod(optarg, NULL);
			break;
		case 'a':
			if (!bt_aton(optarg, &cp.direct_address)) {
				struct hostent	*he = NULL;

				if ((he = bt_gethostbyname(optarg)) == NULL)
					return (USAGE);

				memcpy(&cp.direct_address, he->h_addr, sizeof(cp.direct_address));
			}
			break;
		case 'c':
			cp.advertising_channel_map =
				(uint8_t)strtod(optarg, NULL);
			break;
		case 'f':
			cp.advertising_filter_policy =
				(uint8_t)strtod(optarg, NULL);
			break;
		}
	}

	n = sizeof(rp);
	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_SET_ADVERTISING_PARAMETERS), 
		(void *)&cp, sizeof(cp), (void *)&rp, &n) == ERROR)
		return (ERROR);
			
	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

	return (OK);
}

static int
le_read_advertising_channel_tx_power(int s, int argc, char *argv[])
{
	ng_hci_le_read_advertising_channel_tx_power_rp rp;
	int n;

	n = sizeof(rp);

	if (hci_simple_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_READ_ADVERTISING_CHANNEL_TX_POWER), 
		(void *)&rp, &n) == ERROR)
		return (ERROR);
			
	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

        fprintf(stdout, "Advertising transmit power level: %d dBm\n",
		(int8_t)rp.transmit_power_level);

	return (OK);
}

static int
le_set_advertising_data(int s, int argc, char *argv[])
{
	ng_hci_le_set_advertising_data_cp cp;
	ng_hci_le_set_advertising_data_rp rp;
	int n, len;

	n = sizeof(rp);

	char buf[NG_HCI_ADVERTISING_DATA_SIZE];

	len = sizeof(buf);
	parse_param(argc, argv, buf, &len);
	memset(cp.advertising_data, 0, sizeof(cp.advertising_data));
	cp.advertising_data_length = len;
	memcpy(cp.advertising_data, buf, len);

	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_SET_ADVERTISING_DATA), 
		(void *)&cp, sizeof(cp), (void *)&rp, &n) == ERROR)
		return (ERROR);
			
	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

	return (OK);
}
/* Validate complete HCI replies, including status-only error replies. */
static int
le_command(int s, int ocf, const void *cp, int cp_size, void *rp, int rp_size)
{
	uint8_t reply[UINT8_MAX];
	int n = sizeof(reply);

	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE, ocf), cp, cp_size,
	    (void *)reply, &n) == ERROR)
		return (ERROR);
	if (n > 0 && reply[0] != 0) {
		fprintf(stderr, "LE command %#x: %s [%#02x]\n", ocf,
		    hci_status2str(reply[0]), reply[0]);
		return (FAILED);
	}
	if (n != rp_size) {
		errno = EMSGSIZE;
		return (ERROR);
	}
	memcpy(rp, reply, rp_size);
	return (OK);
}

static int
le_read_buffer_size(int s, int argc, char *argv[])
{
	union {
		ng_hci_le_read_buffer_size_rp v1;
		ng_hci_le_read_buffer_size_rp_v2 v2;
	} rp;
	const char *version;
	bool v2 = false;
	int error;

	if (argc != 0) {
		if (argc == 2 && strcmp(argv[0], "-v") == 0)
			version = argv[1];
		else if (argc == 1 && strncmp(argv[0], "-v", 2) == 0)
			version = argv[0] + 2;
		else
			return (USAGE);
		if (strcmp(version, "2") == 0)
			v2 = true;
		else if (strcmp(version, "1") != 0)
			return (USAGE);
	}
	error = le_command(s, v2 ? NG_HCI_OCF_LE_READ_BUFFER_SIZE_V2 :
	    NG_HCI_OCF_LE_READ_BUFFER_SIZE, NULL, 0, &rp,
	    v2 ? sizeof(rp.v2) : sizeof(rp.v1));
	if (error != OK)
		return (error);

	printf("ACL data packet length: %u\n",
	    le16toh(rp.v1.hc_le_data_packet_length));
	printf("Number of ACL data packets: %u\n",
	    rp.v1.hc_total_num_le_data_packets);
	if (v2) {
		printf("ISO data packet length: %u\n",
		    le16toh(rp.v2.hc_iso_data_packet_length));
		printf("Number of ISO data packets: %u\n",
		    rp.v2.hc_total_num_iso_data_packets);
	}
	return (OK);
}

static int
le_phy_value(const char *name)
{
	if (strcmp(name, "1m") == 0)
		return (NG_HCI_LE_PHY_1M);
	if (strcmp(name, "2m") == 0)
		return (NG_HCI_LE_PHY_2M);
	if (strcmp(name, "coded") == 0)
		return (NG_HCI_LE_PHY_CODED);
	if (strcmp(name, "hdt") == 0)
		return (NG_HCI_LE_PHY_HDT);
	return (-1);
}

static const char *
le_phy_name(uint8_t phy)
{
	switch (phy) {
	case NG_HCI_LE_PHY_1M: return ("LE 1M");
	case NG_HCI_LE_PHY_2M: return ("LE 2M");
	case NG_HCI_LE_PHY_CODED: return ("LE Coded");
	case NG_HCI_LE_PHY_HDT: return ("LE HDT");
	default: return ("Unknown");
	}
}

static int
le_uint16(const char *arg, unsigned int min, unsigned int max, uint16_t *value)
{
	char *end;
	unsigned long n;

	errno = 0;
	n = strtoul(arg, &end, 0);
	if (arg[0] == '-' || end == arg || *end != '\0' || errno != 0 ||
	    n < min || n > max)
		return (USAGE);
	*value = n;
	return (OK);
}

static int
le_read_phy(int s, int argc, char *argv[])
{
	ng_hci_le_read_phy_cp cp;
	ng_hci_le_read_phy_rp rp;
	uint16_t handle;
	int error;

	if (argc != 1 || le_uint16(argv[0], 0, 0x0eff, &handle) != OK)
		return (USAGE);
	cp.connection_handle = htole16(handle);
	error = le_command(s, NG_HCI_OCF_LE_READ_PHY, &cp, sizeof(cp),
	    &rp, sizeof(rp));
	if (error != OK)
		return (error);
	if (le16toh(rp.connection_handle) != handle) {
		errno = EPROTO;
		return (ERROR);
	}
	printf("Connection handle: %u\n", handle);
	printf("TX PHY: %s (%#x)\n", le_phy_name(rp.tx_phy), rp.tx_phy);
	printf("RX PHY: %s (%#x)\n", le_phy_name(rp.rx_phy), rp.rx_phy);
	return (OK);
}

static int
le_phy_preference(int argc, char *argv[], ng_hci_le_set_default_phy_cp *cp)
{
	int tx, rx;

	if (argc != 1 && argc != 2)
		return (USAGE);
	tx = strcmp(argv[0], "auto") == 0 ? 0 : le_phy_value(argv[0]);
	rx = argc == 1 ? tx : (strcmp(argv[1], "auto") == 0 ?
	    0 : le_phy_value(argv[1]));
	if (tx < 0 || rx < 0)
		return (USAGE);
	memset(cp, 0, sizeof(*cp));
	if (tx == 0)
		cp->all_phys |= 1;
	else
		cp->tx_phys = 1U << (tx - 1);
	if (rx == 0)
		cp->all_phys |= 2;
	else
		cp->rx_phys = 1U << (rx - 1);
	return (OK);
}

static int
le_set_default_phy(int s, int argc, char *argv[])
{
	ng_hci_le_set_default_phy_cp cp;
	ng_hci_status_rp rp;
	int error;

	error = le_phy_preference(argc, argv, &cp);
	if (error != OK)
		return (error);
	return (le_command(s, NG_HCI_OCF_LE_SET_DEFAULT_PHY, &cp, sizeof(cp),
	    &rp, sizeof(rp)));
}

static int
le_set_hdt_defaults(int s, int argc, char *argv[])
{
	ng_hci_le_set_hdt_default_parameters_cp cp;
	ng_hci_status_rp rp;
	uint16_t mic, rates;

	if (argc != 3 || le_uint16(argv[0], 64, 128, &mic) != OK ||
	    (mic != 64 && mic != 128) || le_uint16(argv[2], 1, 0x1f, &rates) != OK)
		return (USAGE);
	cp.preferred_mic_length = mic == 64 ? 1 : 2;
	if (strcmp(argv[1], "auto") == 0)
		cp.preferred_packet_format = 0;
	else if (strcmp(argv[1], "0") == 0)
		cp.preferred_packet_format = 1;
	else if (strcmp(argv[1], "1") == 0)
		cp.preferred_packet_format = 2;
	else
		return (USAGE);
	cp.preferred_acl_rates = htole16(rates);
	return (le_command(s, NG_HCI_OCF_LE_SET_HDT_DEFAULT_PARAMETERS, &cp, sizeof(cp), &rp, sizeof(rp)));
}

/* Decode only complete events for the selected connection. */
static int
le_link_event(int s, uint16_t handle, uint8_t wanted, int64_t deadline)
{
	char buffer[sizeof(ng_hci_event_pkt_t) + NG_HCI_EVENT_PKT_SIZE];
	ng_hci_event_pkt_t *event = (void *)buffer;
	ng_hci_le_ep *meta = (void *)(event + 1);
	const void *payload = meta + 1;
	uint8_t code, status;
	int n, length;

	for (;;) {
		n = sizeof(buffer);
		if (hci_recv_until(s, buffer, &n, deadline) == ERROR)
			return (ERROR);
		if (n < (int)(sizeof(*event) + sizeof(*meta)) ||
		    event->type != NG_HCI_EVENT_PKT || event->event != NG_HCI_EVENT_LE ||
		    event->length != n - sizeof(*event))
			continue;
		code = meta->subevent_code;
		if (wanted != 0 && wanted != code)
			continue;
		length = n - sizeof(*event) - sizeof(*meta);
		status = 0;
		switch (code) {
		case NG_HCI_LEEV_READ_REMOTE_FEATURES_COMPL: {
			const ng_hci_le_read_remote_features_ep *ep = payload;

			if (length != sizeof(*ep) || le16toh(ep->connection_handle) != handle)
				continue;
			status = ep->status;
			if (status == 0)
				return (le_print_feature_pages(ep->features, 0, 0));
			break;
		}
		case NG_HCI_LEEV_READ_ALL_REMOTE_FEATURES_COMPL: {
			const ng_hci_le_read_all_remote_features_ep *ep = payload;

			if (length != sizeof(*ep) || le16toh(ep->connection_handle) != handle)
				continue;
			status = ep->status;
			if (status == 0)
				return (le_print_feature_pages(ep->features, ep->max_remote_page, ep->max_valid_page));
			break;
		}
		case NG_HCI_LEEV_PHY_UPDATE_COMPLETE: {
			const ng_hci_le_phy_update_complete_ep *ep = payload;

			if (length != sizeof(*ep) || le16toh(ep->connection_handle) != handle)
				continue;
			status = ep->status;
			if (status == 0)
				printf("TX PHY: %s; RX PHY: %s\n", le_phy_name(ep->tx_phy),
				    le_phy_name(ep->rx_phy));
			break;
		}
		case NG_HCI_LEEV_DATA_LENGTH_CHANGE:
		case NG_HCI_LEEV_DATA_LENGTH_CHANGE_V2: {
			const ng_hci_le_data_length_change_ep_v2 *ep = payload;
			bool v2 = code == NG_HCI_LEEV_DATA_LENGTH_CHANGE_V2;

			if (length != (v2 ? sizeof(*ep) : sizeof(ep->v1)) ||
			    le16toh(ep->v1.connection_handle) != handle)
				continue;
			printf("%s TX %u octets/%u us; RX %u octets/%u us\n",
			    !v2 || ep->phys == 0 ? "GFSK" : ep->phys == 1 ? "HDT" : "Unknown PHY",
			    le16toh(ep->v1.max_tx_octets), le16toh(ep->v1.max_tx_time),
			    le16toh(ep->v1.max_rx_octets), le16toh(ep->v1.max_rx_time));
			break;
		}
		case NG_HCI_LEEV_CON_UPDATE_COMPL: {
			const ng_hci_connection_update_complete_ep *ep = payload;

			if (length != sizeof(*ep) || le16toh(ep->connection_handle) != handle)
				continue;
			status = ep->status;
			if (status == 0)
				printf("Interval %.2f ms; latency %u events; timeout %u ms\n",
				    le16toh(ep->conn_interval) * 1.25, le16toh(ep->conn_latency),
				    le16toh(ep->supervision_timeout) * 10);
			break;
		}
		default:
			continue;
		}
		if (status != 0) {
			fprintf(stderr, "LE link update: %s [%#02x]\n", hci_status2str(status), status);
			return (FAILED);
		}
		return (OK);
	}
}

static int
le_update_command(int s, int ocf, const void *cp, size_t size,
    uint16_t handle, uint8_t event)
{
	ng_hci_status_rp rp;
	int64_t now;
	int error;

	error = le_command(s, ocf, cp, size, &rp, sizeof(rp));
	if (error != OK)
		return (error);
	now = hci_now();
	if (now < 0)
		return (ERROR);
	return (le_link_event(s, handle, event, now + (int64_t)timeout * 1000));
}

static int
le_set_phy(int s, int argc, char *argv[])
{
	ng_hci_le_set_phy_cp cp = {0};
	uint16_t handle, mic = 128, rates = 7, format = 0;
	int error, nphys = 1, i;
	bool hdt;

	if (argc < 2 || le_uint16(argv[0], 0, 0x0eff, &handle) != OK)
		return (USAGE);
	if (argc >= 3 && strncmp(argv[2], "--", 2) != 0)
		nphys = 2;
	error = le_phy_preference(nphys, argv + 1, &cp.preference);
	if (error != OK)
		return (error);
	hdt = ((cp.preference.tx_phys | cp.preference.rx_phys) & (1U << 4)) != 0;
	for (i = 1 + nphys; i < argc; i += 2) {
		if (!hdt || i + 1 >= argc)
			return (USAGE);
		if (strcmp(argv[i], "--hdt-rates") == 0) {
			if (le_uint16(argv[i + 1], 1, 0x1f, &rates) != OK)
				return (USAGE);
		} else if (strcmp(argv[i], "--hdt-mic") == 0) {
			if (le_uint16(argv[i + 1], 64, 128, &mic) != OK || (mic != 64 && mic != 128))
				return (USAGE);
		} else if (strcmp(argv[i], "--hdt-format") == 0) {
			if (strcmp(argv[i + 1], "auto") == 0)
				format = 0;
			else if (strcmp(argv[i + 1], "0") == 0)
				format = 1;
			else if (strcmp(argv[i + 1], "1") == 0)
				format = 2;
			else
				return (USAGE);
		} else
			return (USAGE);
	}
	if (hdt)
		cp.phy_options = htole16((rates << 2) | (mic == 64 ? 1U << 7 : 0) | (format << 8));
	cp.connection_handle = htole16(handle);
	return (le_update_command(s, NG_HCI_OCF_LE_SET_PHY, &cp, sizeof(cp),
	    handle, NG_HCI_LEEV_PHY_UPDATE_COMPLETE));
}

static int
le_connection_update(int s, int argc, char *argv[])
{
	ng_hci_le_connection_update_cp cp = {0};
	uint16_t handle, min, max, latency, supervision;

	if (argc != 5 || le_uint16(argv[0], 0, 0x0eff, &handle) != OK ||
	    le_uint16(argv[1], 6, 3200, &min) != OK ||
	    le_uint16(argv[2], min, 3200, &max) != OK ||
	    le_uint16(argv[3], 0, 499, &latency) != OK ||
	    le_uint16(argv[4], 10, 3200, &supervision) != OK ||
	    4U * supervision <= (1U + latency) * max)
		return (USAGE);
	cp.connection_handle = htole16(handle);
	cp.conn_interval_min = htole16(min);
	cp.conn_interval_max = htole16(max);
	cp.conn_latency = htole16(latency);
	cp.supervision_timeout = htole16(supervision);
	return (le_update_command(s, NG_HCI_OCF_LE_CONNECTION_UPDATE, &cp,
	    sizeof(cp), handle, NG_HCI_LEEV_CON_UPDATE_COMPL));
}

static int
le_set_data_length(int s, int argc, char *argv[])
{
	ng_hci_le_set_data_length_cp_v2 cp = {0};
	ng_hci_le_set_data_length_rp rp;
	uint16_t handle, octets, duration;
	unsigned int max_octets = 251, min_time = 328;
	int ocf = NG_HCI_OCF_LE_SET_DATA_LENGTH, size = sizeof(cp.v1), error;

	if (argc == 4) {
		if (strcmp(argv[3], "hdt") == 0) {
			cp.phys = 1;
			max_octets = 0x1fef;
			min_time = 0x0109;
		} else if (strcmp(argv[3], "gfsk") != 0)
			return (USAGE);
		ocf = NG_HCI_OCF_LE_SET_DATA_LENGTH_V2;
		size = sizeof(cp);
	} else if (argc != 3)
		return (USAGE);
	if (le_uint16(argv[0], 0, 0x0eff, &handle) != OK ||
	    le_uint16(argv[1], 27, max_octets, &octets) != OK ||
	    le_uint16(argv[2], min_time, 0x4290, &duration) != OK)
		return (USAGE);
	cp.v1.connection_handle = htole16(handle);
	cp.v1.tx_octets = htole16(octets);
	cp.v1.tx_time = htole16(duration);
	error = le_command(s, ocf, &cp, size, &rp, sizeof(rp));
	if (error != OK)
		return (error);
	if (le16toh(rp.connection_handle) != handle) {
		errno = EPROTO;
		return (ERROR);
	}
	printf("Data length request accepted for connection %u\n", handle);
	return (OK);
}

static int
le_watch_link(int s, int argc, char *argv[])
{
	uint16_t handle, seconds = 30;
	int64_t deadline;
	int error;

	if ((argc != 1 && argc != 2) || le_uint16(argv[0], 0, 0x0eff, &handle) != OK ||
	    (argc == 2 && le_uint16(argv[1], 1, 3600, &seconds) != OK))
		return (USAGE);
	deadline = hci_now();
	if (deadline < 0)
		return (ERROR);
	deadline += (int64_t)seconds * 1000;
	while ((error = le_link_event(s, handle, 0, deadline)) == OK)
		fflush(stdout);
	return (error == ERROR && errno == ETIMEDOUT ? OK : error);
}

static int
le_link_info(int s, int argc, char *argv[])
{
	struct ng_hci_le_link_info info = {0};

	if (argc != 1 || le_uint16(argv[0], 0, 0x0eff, &info.connection_handle) != OK)
		return (USAGE);
	if (ioctl(s, SIOC_HCI_RAW_NODE_GET_LE_LINK_INFO, &info) != 0)
		return (ERROR);
	printf("Connection %u\n", info.connection_handle);
	if ((info.valid & NG_HCI_LE_LINK_ENCRYPTION) != 0) {
		printf("Encryption: %s (HCI event v%u)\n",
		    info.encryption_mode == 0 ? "off" : "AES-CCM", info.encryption_event_version);
		if (info.encryption_mode != 0 && info.encryption_event_version == 3)
			printf("MIC length: %u; key schedule: %u; debug: %u\n",
			    info.mic_length, info.key_schedule_enabled, info.key_schedule_debug);
	}
	if ((info.valid & NG_HCI_LE_LINK_PARAMS) != 0)
		printf("Interval %.2f ms; latency %u events; timeout %u ms\n",
		    info.interval * 1.25, info.latency, info.supervision_timeout * 10);
	if ((info.valid & NG_HCI_LE_LINK_PHY) != 0)
		printf("TX PHY: %s; RX PHY: %s\n", le_phy_name(info.tx_phy),
		    le_phy_name(info.rx_phy));
	if ((info.valid & NG_HCI_LE_LINK_GFSK) != 0)
		printf("GFSK TX %u octets/%u us; RX %u octets/%u us\n",
		    info.gfsk.tx_octets, info.gfsk.tx_time, info.gfsk.rx_octets, info.gfsk.rx_time);
	if ((info.valid & NG_HCI_LE_LINK_HDT) != 0)
		printf("HDT TX %u octets/%u us; RX %u octets/%u us\n",
		    info.hdt.tx_octets, info.hdt.tx_time, info.hdt.rx_octets, info.hdt.rx_time);
	if ((info.valid & NG_HCI_LE_LINK_FEATURES) != 0)
		return (le_print_feature_pages(info.features, info.max_remote_page, info.max_valid_page));
	return (OK);
}

static int
le_read_maximum_data_length(int s, int argc, char *argv[])
{
	ng_hci_le_read_maximum_data_length_rp_v2 rp;
	uint8_t phy;
	int value, error;

	if (argc == 0) {
		error = le_command(s, NG_HCI_OCF_LE_READ_MAXIMUM_DATA_LENGTH,
		    NULL, 0, &rp.v1, sizeof(rp.v1));
	} else if (argc == 1) {
		value = strcmp(argv[0], "all") == 0 ? 0 : le_phy_value(argv[0]);
		if (value < 0)
			return (USAGE);
		phy = value;
		error = le_command(s, NG_HCI_OCF_LE_READ_MAXIMUM_DATA_LENGTH_V2,
		    &phy, sizeof(phy), &rp, sizeof(rp));
	} else
		return (USAGE);
	if (error != OK)
		return (error);
	printf("Maximum TX payload: %u octets\n", le16toh(rp.v1.max_tx_octets));
	printf("Maximum TX time: %u us\n", le16toh(rp.v1.max_tx_time));
	printf("Maximum RX payload: %u octets\n", le16toh(rp.v1.max_rx_octets));
	printf("Maximum RX time: %u us\n", le16toh(rp.v1.max_rx_time));
	if (argc == 1) {
		printf("Maximum TX payload window: %u\n", rp.max_tx_window);
		printf("Maximum RX payload window: %u\n", rp.max_rx_window);
		printf("Maximum RX octets per packet: %u\n",
		    le16toh(rp.max_rx_octets_per_packet));
	}
	return (OK);
}

static int
le_read_suggested_data_length(int s, int argc, char *argv[])
{
	ng_hci_le_read_suggested_data_length_rp rp;
	uint8_t phys;
	int error;

	if (argc == 0) {
		error = le_command(s, NG_HCI_OCF_LE_READ_SUGGESTED_DATA_LENGTH,
		    NULL, 0, &rp, sizeof(rp));
	} else if (argc == 1) {
		if (strcmp(argv[0], "gfsk") == 0)
			phys = 0;
		else if (strcmp(argv[0], "hdt") == 0)
			phys = 1;
		else
			return (USAGE);
		error = le_command(s, NG_HCI_OCF_LE_READ_SUGGESTED_DATA_LENGTH_V2,
		    &phys, sizeof(phys), &rp, sizeof(rp));
	} else
		return (USAGE);
	if (error != OK)
		return (error);
	printf("Suggested TX payload: %u octets\n",
	    le16toh(rp.suggested_max_tx_octets));
	printf("Suggested TX time: %u us\n", le16toh(rp.suggested_max_tx_time));
	return (OK);
}

static int
le_write_suggested_data_length(int s, int argc, char *argv[])
{
	ng_hci_le_write_suggested_data_length_cp_v2 cp;
	ng_hci_status_rp rp;
	uint16_t octets, time;
	unsigned int max_octets = 251, min_time = 328;
	int ocf = NG_HCI_OCF_LE_WRITE_SUGGESTED_DATA_LENGTH;
	int size = sizeof(cp.v1);

	if (argc == 3) {
		if (strcmp(argv[2], "gfsk") == 0)
			cp.phys = 0;
		else if (strcmp(argv[2], "hdt") == 0) {
			cp.phys = 1;
			max_octets = 0x1fef;
			min_time = 0x0109;
		} else
			return (USAGE);
		ocf = NG_HCI_OCF_LE_WRITE_SUGGESTED_DATA_LENGTH_V2;
		size = sizeof(cp);
	} else if (argc != 2)
		return (USAGE);
	if (le_uint16(argv[0], 27, max_octets, &octets) != OK ||
	    le_uint16(argv[1], min_time, 0x4290, &time) != OK)
		return (USAGE);
	cp.v1.suggested_max_tx_octets = htole16(octets);
	cp.v1.suggested_max_tx_time = htole16(time);
	return (le_command(s, ocf, &cp, size, &rp, sizeof(rp)));
}

static volatile sig_atomic_t scan_interrupted;

static void
scan_signal(int signo __unused)
{
	scan_interrupted = 1;
}

static int
scan_command(int s, int ocf, const void *cp, int len)
{
	ng_hci_status_rp rp;

	return (le_command(s, ocf, cp, len, &rp, sizeof(rp)));
}

/* An event can contain several reports with distinct payload lengths. */
static int
handle_le_event(const uint8_t *b, size_t len, bool verbose, int limit)
{
	const ng_hci_event_pkt_t *e = (const void *)b;
	const ng_hci_le_advreport *legacy;
	const ng_hci_le_ext_advreport *ext;
	const uint8_t *p, *data;
	const bdaddr_t *addr;
	size_t header, trailer, length;
	int count, printed = 0, rssi, addr_type;
	bool extended, complete;

	if (len < sizeof(*e) + 2 || e->type != NG_HCI_EVENT_PKT ||
	    e->event != NG_HCI_EVENT_LE || e->length != len - sizeof(*e))
		return (0);
	p = b + sizeof(*e);
	extended = *p == NG_HCI_LEEV_EXT_ADVREP;
	if (!extended && *p != NG_HCI_LEEV_ADVREP)
		return (0);
	count = p[1];
	p += 2;
	len -= sizeof(*e) + 2;
	for (int i = 0; i < count && printed < limit; i++) {
		if (extended) {
			header = sizeof(*ext);
			trailer = 0;
			if (len < header)
				break;
			ext = (const void *)p;
			addr = &ext->bdaddr;
			addr_type = ext->addr_type;
			length = ext->length_data;
			rssi = ext->rssi;
			complete = (le16toh(ext->event_type) &
			    NG_HCI_LE_EXT_ADV_DATA_STATUS) == 0;
		} else {
			header = offsetof(ng_hci_le_advreport, data);
			trailer = 1;
			if (len < header + trailer)
				break;
			legacy = (const void *)p;
			addr = &legacy->bdaddr;
			addr_type = legacy->addr_type;
			length = legacy->length_data;
			if (length > NG_HCI_SCAN_RESPONSE_DATA_MAX)
				break;
			complete = true;
		}
		if (length + header + trailer > len)
			break;
		data = p + header;
		if (!extended)
			rssi = (int8_t)data[length];
		fprintf(stdout, "\tBD_ADDR %s\n",
		    addr_type == 0xff ? "anonymous" : hci_bdaddr2str(addr));
		fprintf(stdout, "\tAddress type: %s\n",
		    addr_type == 0xff ? "Anonymous" : hci_addrtype2str(addr_type));
		if (rssi == 127)
			fprintf(stdout, "\tRSSI: unavailable\n");
		else
			fprintf(stdout, "\tRSSI: %d dBm\n", rssi);
		if (extended) {
			fprintf(stdout, "\tPrimary PHY: %u, secondary PHY: %u, SID: %u%s\n",
			    ext->primary_phy, ext->secondary_phy, ext->sid,
			    complete ? "" : " (incomplete data)");
		}
		if (verbose && length != 0) {
			dump_adv_data(length, data);
			if (complete)
				print_adv_data(length, data);
		}
		fprintf(stdout, "\n");
		printed++;
		p += header + length + trailer;
		len -= header + length + trailer;
	}
	return (printed);
}

static int64_t
scan_clock(void)
{
	struct timespec now;

	if (clock_gettime(CLOCK_MONOTONIC, &now) == -1)
		return (-1);
	return ((int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000);
}

static int
le_scan(int s, int argc, char *argv[])
{
	ng_hci_le_set_scan_parameters_cp legacy = {0};
	ng_hci_le_set_scan_enable_cp legacy_enable = {0};
	ng_hci_le_set_ext_scan_parameters_cp ext = {0};
	ng_hci_le_set_ext_scan_enable_cp ext_enable = {0};
	struct sigaction action = {0}, old_int, old_term, old_hup;
	struct pollfd pfd = { .fd = s, .events = POLLIN };
	uint8_t buffer[sizeof(ng_hci_event_pkt_t) + NG_HCI_EVENT_PKT_SIZE];
	const char *errstr;
	void *enable;
	int64_t deadline, now;
	int ch, duration = 10, count = 1, printed = 0, n, result, stop_result;
	int interval = 160, window = 80;
	int enable_ocf, enable_size, saved_errno;
	bool active = false, automatic = false, extended = false, coded = false;
	bool verbose = false, duplicates = false;

	optreset = 1;
	optind = 0;
	while ((ch = getopt(argc, argv, "aAEcDi:n:t:vw:")) != -1) {
		switch (ch) {
		case 'a':
			active = true;
			break;
		case 'A':
			automatic = true;
			break;
		case 'E':
			extended = true;
			break;
		case 'c':
			coded = true;
			break;
		case 'D':
			duplicates = true;
			break;
		case 'i':
			interval = strtonum(optarg, 4, 65535, &errstr);
			if (errstr != NULL)
				return (USAGE);
			break;
		case 'w':
			window = strtonum(optarg, 4, 65535, &errstr);
			if (errstr != NULL)
				return (USAGE);
			break;
		case 'n':
			count = strtonum(optarg, 0, INT_MAX, &errstr);
			if (errstr != NULL)
				return (USAGE);
			break;
		case 't':
			duration = strtonum(optarg, 1, 655, &errstr);
			if (errstr != NULL)
				return (USAGE);
			break;
		case 'v':
			verbose = true;
			break;
		default:
			return (USAGE);
		}
	}
	if (optind != argc || window > interval || (coded && !extended) ||
	    (automatic && (extended || coded)))
		return (USAGE);
	if (count == 0)
		count = INT_MAX;

	if (automatic || extended) {
		ng_hci_le_read_local_supported_features_rp features;
		uint64_t supported, required = NG_HCI_LE_FEATURE_EXT_ADV;

		if (coded)
			required |= NG_HCI_LE_FEATURE_CODED_PHY;
		n = sizeof(features);
		if (hci_simple_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		    NG_HCI_OCF_LE_READ_LOCAL_SUPPORTED_FEATURES),
		    (void *)&features, &n) == ERROR)
			return (ERROR);
		if (n != sizeof(features) || features.status != 0)
			return (FAILED);
		supported = le64toh(features.le_features);
		if (automatic) {
			extended = (supported & NG_HCI_LE_FEATURE_EXT_ADV) != 0;
			coded = extended &&
			    (supported & NG_HCI_LE_FEATURE_CODED_PHY) != 0;
		} else if ((supported & required) != required) {
			fprintf(stderr, "Controller lacks requested LE scan features\n");
			return (FAILED);
		}
	}
	if (!extended && interval > 0x4000)
		return (USAGE);
	if (extended) {
		ext.scanning_phys = NG_HCI_LE_SCAN_PHY_1M;
		ext.phys[0].scan_type = active;
		ext.phys[0].scan_interval = htole16(interval);
		ext.phys[0].scan_window = htole16(window);
		n = 1;
		if (coded) {
			ext.scanning_phys |= NG_HCI_LE_SCAN_PHY_CODED;
			ext.phys[1] = ext.phys[0];
			n++;
		}
		result = scan_command(s, NG_HCI_OCF_LE_SET_EXT_SCAN_PARAMETERS,
		    &ext, offsetof(ng_hci_le_set_ext_scan_parameters_cp, phys) +
		    n * sizeof(ext.phys[0]));
		enable_ocf = NG_HCI_OCF_LE_SET_EXT_SCAN_ENABLE;
		ext_enable.enable = 1;
		ext_enable.filter_duplicates = !duplicates;
		ext_enable.duration = htole16(duration * 100);
		enable = &ext_enable;
		enable_size = sizeof(ext_enable);
	} else {
		legacy.le_scan_type = active;
		legacy.le_scan_interval = htole16(interval);
		legacy.le_scan_window = htole16(window);
		result = scan_command(s, NG_HCI_OCF_LE_SET_SCAN_PARAMETERS,
		    &legacy, sizeof(legacy));
		enable_ocf = NG_HCI_OCF_LE_SET_SCAN_ENABLE;
		legacy_enable.le_scan_enable = 1;
		legacy_enable.filter_duplicates = !duplicates;
		enable = &legacy_enable;
		enable_size = sizeof(legacy_enable);
	}
	if (result != OK)
		return (result);

	/* Always stop the controller scan after a timeout or interruption. */
	action.sa_handler = scan_signal;
	sigemptyset(&action.sa_mask);
	scan_interrupted = 0;
	if (sigaction(SIGINT, &action, &old_int) == -1)
		return (ERROR);
	if (sigaction(SIGTERM, &action, &old_term) == -1) {
		sigaction(SIGINT, &old_int, NULL);
		return (ERROR);
	}
	if (sigaction(SIGHUP, &action, &old_hup) == -1) {
		sigaction(SIGTERM, &old_term, NULL);
		sigaction(SIGINT, &old_int, NULL);
		return (ERROR);
	}
	result = scan_command(s, enable_ocf, enable, enable_size);
	if (result == FAILED)
		goto restore;
	if (result == ERROR)
		goto stop;

	now = scan_clock();
	if (now < 0) {
		result = ERROR;
		goto stop;
	}
	deadline = now + (int64_t)duration * 1000;
	while (!scan_interrupted && printed < count) {
		now = scan_clock();
		if (now < 0) {
			result = ERROR;
			break;
		}
		if (now >= deadline)
			break;
		n = poll(&pfd, 1, deadline - now);
		if (n < 0 && errno == EINTR)
			continue;
		if (n <= 0) {
			if (n < 0)
				result = ERROR;
			break;
		}
		n = recv(s, buffer, sizeof(buffer), MSG_DONTWAIT);
		if (n < 0 && (errno == EINTR || errno == EAGAIN))
			continue;
		if (n <= 0) {
			if (n == 0)
				errno = EIO;
			result = ERROR;
			break;
		}
		if (extended && n == (int)(sizeof(ng_hci_event_pkt_t) + 1) &&
		    buffer[1] == NG_HCI_EVENT_LE && buffer[2] == 1 &&
		    buffer[3] == NG_HCI_LEEV_SCAN_TIMEOUT)
			break;
		printed += handle_le_event(buffer, n, verbose, count - printed);
	}
stop:
	saved_errno = errno;
	memset(enable, 0, enable_size);
	stop_result = scan_command(s, enable_ocf, enable, enable_size);
	if (result == OK)
		result = stop_result;
	else
		errno = saved_errno;
restore:
	sigaction(SIGHUP, &old_hup, NULL);
	sigaction(SIGTERM, &old_term, NULL);
	sigaction(SIGINT, &old_int, NULL);
	if (result == OK)
		fprintf(stdout, "Scan complete (%d reports)\n", printed);
	return (result);
}

static int
le_read_white_list_size(int s, int argc, char *argv[])
{
	ng_hci_le_read_white_list_size_rp rp;
	int n;

	n = sizeof(rp);

	if (hci_simple_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_READ_WHITE_LIST_SIZE), 
		(void *)&rp, &n) == ERROR)
		return (ERROR);
			
	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

        fprintf(stdout, "White list size: %d\n",
		(uint8_t)rp.white_list_size);

	return (OK);
}

static int
le_clear_white_list(int s, int argc, char *argv[])
{
	ng_hci_le_clear_white_list_rp rp;
	int n;

	n = sizeof(rp);

	if (hci_simple_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_CLEAR_WHITE_LIST), 
		(void *)&rp, &n) == ERROR)
		return (ERROR);
			
	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

        fprintf(stdout, "White list cleared\n");

	return (OK);
}

static int
le_add_device_to_white_list(int s, int argc, char *argv[])
{
	ng_hci_le_add_device_to_white_list_cp cp;
	ng_hci_le_add_device_to_white_list_rp rp;
	int n;
	char ch;
	optreset = 1;
	optind = 0;
	bool addr_set = false;

	n = sizeof(rp);

	cp.address_type = 0x00;

	while ((ch = getopt(argc, argv , "t:a:")) != -1) {
		switch(ch) {
		case 't':
			if (strcmp(optarg, "public") == 0)
				cp.address_type = 0x00;
			else if (strcmp(optarg, "random") == 0)
				cp.address_type = 0x01;
			else 
				return (USAGE);
			break;
		case 'a':
			addr_set = true;
			if (!bt_aton(optarg, &cp.address)) {
				struct hostent	*he = NULL;

				if ((he = bt_gethostbyname(optarg)) == NULL)
					return (USAGE);

				memcpy(&cp.address, he->h_addr,
					sizeof(cp.address));
			}
			break;
		}
	}

	if (addr_set == false) 
		return (USAGE);

	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_ADD_DEVICE_TO_WHITE_LIST), 
		(void *)&cp, sizeof(cp), (void *)&rp, &n) == ERROR)
		return (ERROR);
			
	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

        fprintf(stdout, "Address added to white list\n");

	return (OK);
}

static int
le_remove_device_from_white_list(int s, int argc, char *argv[])
{
	ng_hci_le_remove_device_from_white_list_cp cp;
	ng_hci_le_remove_device_from_white_list_rp rp;
	int n;
	char ch;
	optreset = 1;
	optind = 0;
	bool addr_set = false;

	n = sizeof(rp);

	cp.address_type = 0x00;

	while ((ch = getopt(argc, argv , "t:a:")) != -1) {
		switch(ch) {
		case 't':
			if (strcmp(optarg, "public") == 0)
				cp.address_type = 0x00;
			else if (strcmp(optarg, "random") == 0)
				cp.address_type = 0x01;
			else 
				return (USAGE);
			break;
		case 'a':
			addr_set = true;
			if (!bt_aton(optarg, &cp.address)) {
				struct hostent	*he = NULL;

				if ((he = bt_gethostbyname(optarg)) == NULL)
					return (USAGE);

				memcpy(&cp.address, he->h_addr,
					sizeof(cp.address));
			}
			break;
		}
	}

	if (addr_set == false) 
		return (USAGE);

	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_ADD_DEVICE_TO_WHITE_LIST), 
		(void *)&cp, sizeof(cp), (void *)&rp, &n) == ERROR)
		return (ERROR);
			
	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

        fprintf(stdout, "Address removed from white list\n");

	return (OK);
}

static int
le_connect(int s, int argc, char *argv[])
{ 
	ng_hci_le_create_connection_cp cp;
	ng_hci_status_rp rp;
	char 			b[512];
	ng_hci_event_pkt_t	*e = (ng_hci_event_pkt_t *) b;

	int n, bufsize;
	int64_t deadline;
	char ch;
	bool addr_set = false;
	bool verbose = false;

	optreset = 1;
	optind = 0;

	/* minimal scan interval (2.5ms) */ 
	cp.scan_interval = htole16(4);
	cp.scan_window = htole16(4);

	/* Don't use the whitelist */
	cp.filter_policy = 0x00;

	/* Default to public peer address */
	cp.peer_addr_type = 0x00;

	/* Own address type public */
	cp.own_address_type = 0x00;

	/* 18.75ms min connection interval */
	cp.conn_interval_min = htole16(0x000F);
	/* 18.75ms max connection interval */
	cp.conn_interval_max = htole16(0x000F);

	/* 0 events connection latency */
	cp.conn_latency = htole16(0x0000);

	/* 32s supervision timeout */
	cp.supervision_timeout = htole16(0x0C80);

	/* Min CE Length 0.625 ms */
	cp.min_ce_length = htole16(1);
	/* Max CE Length 0.625 ms */
	cp.max_ce_length = htole16(1);

	while ((ch = getopt(argc, argv , "a:t:v")) != -1) {
		switch(ch) {
		case 't':
			if (strcmp(optarg, "public") == 0)
				cp.peer_addr_type = 0x00;
			else if (strcmp(optarg, "random") == 0)
				cp.peer_addr_type = 0x01;
			else 
				return (USAGE);
			break;
		case 'a':
			addr_set = true;
			if (!bt_aton(optarg, &cp.peer_addr)) {
				struct hostent	*he = NULL;

				if ((he = bt_gethostbyname(optarg)) == NULL)
					return (USAGE);

				memcpy(&cp.peer_addr, he->h_addr,
					sizeof(cp.peer_addr));
			}
			break;
		case 'v':
			verbose = true;
			break;
		}
	}

	if (addr_set == false) 
		return (USAGE);

	n = sizeof(rp);
	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_CREATE_CONNECTION), 
		(void *)&cp, sizeof(cp), (void *)&rp, &n) == ERROR)
		return (ERROR);

	if (rp.status != 0x00) {
		fprintf(stdout,
			"Create connection failed. Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

	deadline = hci_now();
	if (deadline < 0)
		return (ERROR);
	deadline += (int64_t)timeout * 1000;
	for (;;) {
		ng_hci_le_ep *meta = (void *)(e + 1);
		ng_hci_le_connection_complete_ep event;
		const ng_hci_le_enh_conn_compl_ep *enhanced = (void *)(meta + 1);
		bool peer_match;
		int length;

		bufsize = sizeof(b);
		if (hci_recv_until(s, b, &bufsize, deadline) == ERROR)
			return (ERROR);
		if (bufsize < (int)(sizeof(*e) + sizeof(*meta)) ||
		    e->type != NG_HCI_EVENT_PKT || e->event != NG_HCI_EVENT_LE ||
		    e->length != bufsize - sizeof(*e))
			continue;
		length = bufsize - sizeof(*e) - sizeof(*meta);
		switch (meta->subevent_code) {
		case NG_HCI_LEEV_CON_COMPL:
			if (length != sizeof(event))
				continue;
			memcpy(&event, meta + 1, sizeof(event));
			peer_match = memcmp(&event.address, &cp.peer_addr, sizeof(bdaddr_t)) == 0;
			break;
		case NG_HCI_LEEV_ENH_CONN_COMPL:
		case NG_HCI_LEEV_ENH_CONN_COMPL_V2:
			if (length != (meta->subevent_code == NG_HCI_LEEV_ENH_CONN_COMPL ?
			    sizeof(*enhanced) : sizeof(ng_hci_le_enh_conn_compl_ep_v2)))
				continue;
			event = (ng_hci_le_connection_complete_ep){
				.status = enhanced->status, .handle = enhanced->connection_handle,
				.role = enhanced->role, .address_type = enhanced->peer_addr_type,
				.address = enhanced->peer_addr, .interval = enhanced->conn_interval,
				.latency = enhanced->conn_latency,
				.supervision_timeout = enhanced->supervision_timeout,
				.master_clock_accuracy = enhanced->master_clock_accuracy,
			};
			peer_match = memcmp(&event.address, &cp.peer_addr, sizeof(bdaddr_t)) == 0 ||
			    memcmp(&enhanced->peer_res_private_addr, &cp.peer_addr, sizeof(bdaddr_t)) == 0;
			break;
		default:
			continue;
		}
		/* The controller serializes connection initiation. Failed events may
		 * carry no usable address. Successful events must match our peer. */
		if (event.status != 0) {
			fprintf(stderr, "LE connection: %s [%#02x]\n",
			    hci_status2str(event.status), event.status);
			return (FAILED);
		}
		if (event.role != 0 || !peer_match)
			continue;
		printf("Handle: %u\n", le16toh(event.handle));
		if (verbose) {
			printf("Role: %s\n", hci_role2str(event.role));
			printf("Address Type: %s\n", hci_addrtype2str(event.address_type & 1));
			printf("Address: %s\n", hci_bdaddr2str(&event.address));
			printf("Interval: %.2fms\n", 1.25 * le16toh(event.interval));
			printf("Latency: %u events\n", le16toh(event.latency));
			printf("Supervision timeout: %u ms\n", 10 * le16toh(event.supervision_timeout));
		}
		return (OK);
	}
}

static int
le_read_channel_map(int s, int argc, char *argv[])
{
	ng_hci_le_read_channel_map_cp	cp;
	ng_hci_le_read_channel_map_rp	rp;
	int				n;
	char 				buffer[2048];

	/* parse command parameters */
	switch (argc) {
	case 1:
		/* connection handle */
		if (sscanf(argv[0], "%d", &n) != 1 || n <= 0 || n > 0x0eff)
			return (USAGE);

		cp.connection_handle = (uint16_t) (n & 0x0fff);
		cp.connection_handle = htole16(cp.connection_handle);
		break;

	default:
		return (USAGE);
	}

	n = sizeof(rp);
	if (hci_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_READ_CHANNEL_MAP), 
		(void *)&cp, sizeof(cp), (void *)&rp, &n) == ERROR)
		return (ERROR);

	if (rp.status != 0x00) {
		fprintf(stdout,
			"Read channel map failed. Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

	fprintf(stdout, "Connection handle: %d\n",
		le16toh(rp.connection_handle));
	fprintf(stdout, "Used channels:\n");
	fprintf(stdout, "\n%s\n", hci_le_chanmap2str(rp.le_channel_map, 
		buffer, sizeof(buffer)));

	return (OK);
} /* le_read_channel_map */

static int
le_read_remote_features(int s, int argc, char *argv[])
{
	ng_hci_le_read_remote_used_features_cp cp;
	uint16_t handle;

	if (argc != 1 || le_uint16(argv[0], 0, 0x0eff, &handle) != OK)
		return (USAGE);
	cp.connection_handle = htole16(handle);
	return (le_update_command(s, NG_HCI_OCF_LE_READ_REMOTE_USED_FEATURES, &cp,
	    sizeof(cp), handle, NG_HCI_LEEV_READ_REMOTE_FEATURES_COMPL));
}

static int
le_read_all_remote_features(int s, int argc, char *argv[])
{
	ng_hci_le_read_all_remote_features_cp cp;
	uint16_t handle, page = NG_HCI_LE_MAX_FEATURE_PAGE;

	if (argc < 1 || argc > 2 || le_uint16(argv[0], 0, 0x0eff, &handle) != OK ||
	    (argc == 2 && le_uint16(argv[1], 0, NG_HCI_LE_MAX_FEATURE_PAGE, &page) != OK))
		return (USAGE);
	cp.connection_handle = htole16(handle);
	cp.pages_requested = page;
	return (le_update_command(s, NG_HCI_OCF_LE_READ_ALL_REMOTE_FEATURES, &cp,
	    sizeof(cp), handle, NG_HCI_LEEV_READ_ALL_REMOTE_FEATURES_COMPL));
}

static int le_rand(int s, int argc, char *argv[])
{
	ng_hci_le_rand_rp rp;
	int n;

	n = sizeof(rp);

	if (hci_simple_request(s, NG_HCI_OPCODE(NG_HCI_OGF_LE,
		NG_HCI_OCF_LE_RAND), 
		(void *)&rp, &n) == ERROR)
		return (ERROR);
			
	if (rp.status != 0x00) {
		fprintf(stdout, "Status: %s [%#02x]\n", 
			hci_status2str(rp.status), rp.status);
		return (FAILED);
	}

	fprintf(stdout,
		"Random number : %08llx\n",
		(unsigned long long)le64toh(rp.random_number));

	return (OK);
}



/* Initialize the host ISO feature and controller credit pool before setup. */
static int
le_iso_enable(int s, int argc, char *argv[])
{
	ng_hci_le_read_local_supported_features_rp features;
	ng_hci_le_read_buffer_size_rp_v2 buffers;
	uint8_t cp[2] = { NG_HCI_LE_HOST_FEATURE_ISO, 1 }, status;
	int error;
	char *enable[] = { "enable" };

	if (argc != 0)
		return (USAGE);
	error = le_command(s, NG_HCI_OCF_LE_READ_LOCAL_SUPPORTED_FEATURES,
	    NULL, 0, &features, sizeof(features));
	if (error != OK)
		return (error);
	if (!(le64toh(features.le_features) & (NG_HCI_LE_FEATURE_CIS_CENTRAL |
	    NG_HCI_LE_FEATURE_CIS_PERIPHERAL))) {
		errno = EOPNOTSUPP;
		return (ERROR);
	}
	error = le_command(s, NG_HCI_OCF_LE_SET_HOST_FEATURE, cp, sizeof(cp),
	    &status, sizeof(status));
	if (error != OK)
		return (error);
	error = le_command(s, NG_HCI_OCF_LE_READ_BUFFER_SIZE_V2, NULL, 0,
	    &buffers, sizeof(buffers));
	if (error != OK)
		return (error);
	if (le16toh(buffers.hc_iso_data_packet_length) == 0 ||
	    buffers.hc_total_num_iso_data_packets == 0) {
		errno = ENOBUFS;
		return (ERROR);
	}
	return (le_enable(s, 1, enable));
}

static int
le_iso_interval(const char *arg, uint32_t *value)
{
	char *end;
	unsigned long n;

	errno = 0;
	n = strtoul(arg, &end, 0);
	if (arg[0] == '-' || end == arg || *end != '\0' || errno != 0 ||
	    n < 255 || n > 0xfffff)
		return (USAGE);
	*value = n;
	return (OK);
}

/* The controller returns the allocated CIS handles in the requested order. */
static int
le_set_cig_parameters(int s, int argc, char *argv[])
{
	uint8_t cp[255], rp[255], seen[240] = {0};
	uint16_t fields[7], count, id, sca, packing, framing, latency_tx, latency_rx;
	uint32_t interval_tx, interval_rx;
	int error;

	if (argc < 15 || (argc - 8) % 7 != 0 || (argc - 8) / 7 > 26 ||
	    le_uint16(argv[0], 0, 0xef, &id) != OK ||
	    le_iso_interval(argv[1], &interval_tx) != OK ||
	    le_iso_interval(argv[2], &interval_rx) != OK ||
	    le_uint16(argv[3], 0, 7, &sca) != OK ||
	    le_uint16(argv[4], 0, 1, &packing) != OK ||
	    le_uint16(argv[5], 0, 1, &framing) != OK ||
	    le_uint16(argv[6], 5, 4000, &latency_tx) != OK ||
	    le_uint16(argv[7], 5, 4000, &latency_rx) != OK)
		return (USAGE);
	count = (argc - 8) / 7;
	cp[0] = id;
	le16enc(cp + 1, interval_tx);
	cp[3] = interval_tx >> 16;
	le16enc(cp + 4, interval_rx);
	cp[6] = interval_rx >> 16;
	cp[7] = sca;
	cp[8] = packing;
	cp[9] = framing;
	le16enc(cp + 10, latency_tx);
	le16enc(cp + 12, latency_rx);
	cp[14] = count;
	for (unsigned int i = 0; i < count; i++) {
		char **args = argv + 8 + 7 * i;
		uint8_t *cis = cp + 15 + 9 * i;
		const uint16_t max[] = { 0xef, 0xfff, 0xfff, 7, 7, 15, 15 };
		for (unsigned int j = 0; j < 7; j++)
			if (le_uint16(args[j], (j == 3 || j == 4) ? 1 : 0,
			    max[j], &fields[j]) != OK)
				return (USAGE);
		if (seen[fields[0]] || (fields[1] == 0 && fields[2] == 0))
			return (USAGE);
		seen[fields[0]] = 1;
		cis[0] = fields[0];
		le16enc(cis + 1, fields[1]);
		le16enc(cis + 3, fields[2]);
		for (unsigned int j = 3; j < 7; j++)
			cis[j + 2] = fields[j];
	}
	error = le_command(s, NG_HCI_OCF_LE_SET_CIG_PARAMETERS, cp,
	    15 + 9 * count, rp, 3 + 2 * count);
	if (error != OK)
		return (error);
	if (rp[1] != id || rp[2] != count) {
		errno = EPROTO;
		return (ERROR);
	}
	for (unsigned int i = 0; i < count; i++) {
		uint16_t handle = le16dec(rp + 3 + 2 * i);

		if (handle > 0x0eff) {
			errno = EPROTO;
			return (ERROR);
		}
		printf("CIG %u CIS %u handle %#x\n", id, cp[15 + 9 * i], handle);
	}
	return (OK);
}

static int
le_wait_cis(int s, uint16_t handle)
{
	struct ng_hci_iso_state state = {0};
	uint8_t buf[258];
	int64_t now, deadline;
	int n;

	now = hci_now();
	if (now < 0)
		return (ERROR);
	deadline = now + (int64_t)timeout * 1000;
	for (;;) {
		n = sizeof(buf);
		if (hci_recv_until(s, (char *)buf, &n, deadline) == ERROR)
			return (ERROR);
		if (n < 5 || buf[0] != NG_HCI_EVENT_PKT || buf[1] != NG_HCI_EVENT_LE ||
		    buf[2] != n - 3 ||
		    (buf[3] != NG_HCI_LEEV_CIS_ESTABLISHED &&
		    buf[3] != NG_HCI_LEEV_CIS_ESTABLISHED_V2 &&
		    buf[3] != NG_HCI_LEEV_CIS_ESTABLISHED_V3))
			continue;
		if (buf[4] == 0 && (n < 7 || le16dec(buf + 5) != handle))
			continue;
		if (ng_hci_iso_cis_event(&state, buf[3], buf + 4, n - 4) != 0)
			continue;
		if (buf[4] != 0) {
			fprintf(stderr, "CIS %#x: %s [%#x]\n", handle,
			    hci_status2str(buf[4]), buf[4]);
			return (FAILED);
		}
		printf("CIS %#x established\n", handle);
		return (OK);
	}
}

static int
le_create_cis(int s, int argc, char *argv[])
{
	uint16_t cis, acl;
	uint8_t cp[5] = { 1 }, status;
	int error;

	if (argc != 2 || le_uint16(argv[0], 0, 0x0eff, &cis) != OK ||
	    le_uint16(argv[1], 0, 0x0eff, &acl) != OK || cis == acl)
		return (USAGE);
	le16enc(cp + 1, cis);
	le16enc(cp + 3, acl);
	error = le_command(s, NG_HCI_OCF_LE_CREATE_CIS, cp, sizeof(cp), &status, 1);
	return (error == OK ? le_wait_cis(s, cis) : error);
}

static int
le_accept_cis(int s, int argc, char *argv[])
{
	uint16_t handle;
	uint8_t cp[2], status;
	int error;

	if (argc != 1 || le_uint16(argv[0], 0, 0x0eff, &handle) != OK)
		return (USAGE);
	le16enc(cp, handle);
	error = le_command(s, NG_HCI_OCF_LE_ACCEPT_CIS_REQUEST, cp, sizeof(cp), &status, 1);
	return (error == OK ? le_wait_cis(s, handle) : error);
}

static int
le_setup_iso_path(int s, int argc, char *argv[])
{
	uint8_t cp[13] = {0}, rp[3];
	uint16_t handle;
	int error;

	if (argc != 2 || le_uint16(argv[0], 0, 0x0eff, &handle) != OK)
		return (USAGE);
	if (strcmp(argv[1], "tx") == 0)
		cp[2] = 0;
	else if (strcmp(argv[1], "rx") == 0)
		cp[2] = 1;
	else
		return (USAGE);
	le16enc(cp, handle);
	cp[4] = 3; /* Transparent coding, host encodes/decodes LC3. */
	error = le_command(s, NG_HCI_OCF_LE_SETUP_ISO_DATA_PATH, cp, sizeof(cp), rp, sizeof(rp));
	if (error == OK && le16dec(rp + 1) != handle) {
		errno = EPROTO;
		return (ERROR);
	}
	return (error);
}

static int
le_remove_iso_path(int s, int argc, char *argv[])
{
	uint8_t cp[3], rp[3];
	uint16_t handle;
	int error;

	if (argc != 2 || le_uint16(argv[0], 0, 0x0eff, &handle) != OK)
		return (USAGE);
	if (strcmp(argv[1], "tx") == 0)
		cp[2] = NG_HCI_ISO_TX;
	else if (strcmp(argv[1], "rx") == 0)
		cp[2] = NG_HCI_ISO_RX;
	else if (strcmp(argv[1], "both") == 0)
		cp[2] = NG_HCI_ISO_TX | NG_HCI_ISO_RX;
	else
		return (USAGE);
	le16enc(cp, handle);
	error = le_command(s, NG_HCI_OCF_LE_REMOVE_ISO_DATA_PATH, cp, sizeof(cp), rp, sizeof(rp));
	if (error == OK && le16dec(rp + 1) != handle) {
		errno = EPROTO;
		return (ERROR);
	}
	return (error);
}

static int
le_remove_cig(int s, int argc, char *argv[])
{
	uint16_t id;
	uint8_t cp, rp[2];
	int error;

	if (argc != 1 || le_uint16(argv[0], 0, 0xef, &id) != OK)
		return (USAGE);
	cp = id;
	error = le_command(s, NG_HCI_OCF_LE_REMOVE_CIG, &cp, 1, rp, sizeof(rp));
	if (error == OK && rp[1] != id) {
		errno = EPROTO;
		return (ERROR);
	}
	return (error);
}

struct hci_command le_commands[] = {
  {
	  "le_iso_enable",
	  "le_iso_enable\nEnable connected isochronous host support and read ISO buffer credits",
	  &le_iso_enable,
  },
  {
	  "le_set_cig_parameters",
	  "le_set_cig_parameters <cig> <tx_interval_us> <rx_interval_us> <sca> <packing> <framing> <tx_latency_ms> <rx_latency_ms> <cis> <tx_sdu> <rx_sdu> <tx_phy_mask> <rx_phy_mask> <tx_rtn> <rx_rtn> [...]\nAllocate CIS handles in a CIG",
	  &le_set_cig_parameters,
  },
  {
	  "le_create_cis",
	  "le_create_cis <cis_handle> <acl_handle>\nCreate and wait for a connected isochronous stream",
	  &le_create_cis,
  },
  {
	  "le_accept_cis",
	  "le_accept_cis <cis_handle>\nAccept an incoming CIS request",
	  &le_accept_cis,
  },
  {
	  "le_setup_iso_path",
	  "le_setup_iso_path <cis_handle> tx|rx\nSet up a transparent HCI ISO data path",
	  &le_setup_iso_path,
  },
  {
	  "le_remove_iso_path",
	  "le_remove_iso_path <cis_handle> tx|rx|both\nRemove the specified ISO path",
	  &le_remove_iso_path,
  },
  {
	  "le_remove_cig",
	  "le_remove_cig <cig>\nRemove a disconnected CIG",
	  &le_remove_cig,
  },
{
	"le_enable",
	"le_enable [enable|disable] \n"
	"Enable LE event ",
	&le_enable,
},
  {
	  "le_read_all_local_supported_features",
	  "le_read_all_local_supported_features\n"
	  "Read extended LE controller feature pages (Bluetooth 6.0 and later)",
	  &le_read_all_local_features
  },
  {
	  "le_read_local_supported_features",
	  "le_read_local_supported_features\n" 
	  "read local supported features mask",
	  &le_read_local_supported_features,
  },
  {
	  "le_read_supported_states",
	  "le_read_supported_states\n"
	  "read supported status"	  
	  ,
	  &le_read_supported_states,
  },
  {
	  "le_set_scan_response",
	  "le_set_scan_response -n $name -f $flag -u $uuid16,$uuid16 \n"
	  "set LE scan response data"
	  ,
	  &le_set_scan_response,
  },
  {
	  "le_set_scan_enable",
	  "le_set_scan_enable [enable|disable] \n"
	  "enable or disable LE device scan",
	  &le_set_scan_enable
  },
  {
	  "le_set_scan_param",
	  "le_set_scan_param [active|passive] interval(ms) window(ms) [public|random] [all|whitelist] \n"
	  "set LE device scan parameter",
	  &le_set_scan_param
  },
  {
	  "le_set_advertising_enable",
	  "le_set_advertising_enable [enable|disable] \n"
	  "start or stop advertising",
	  &le_set_advertising_enable
  },
  {
	  "le_read_advertising_channel_tx_power",
	  "le_read_advertising_channel_tx_power\n"
	  "read host advertising transmit poser level (dBm)",
	  &le_read_advertising_channel_tx_power
  },
  {
	  "le_set_advertising_param",
	  "le_set_advertising_param  [-m min_interval(ms)] [-M max_interval(ms)]\n"
	  "[-t advertising_type] [-o own_address_type] [-p peer_address_type]\n"
	  "[-c advertising_channel_map] [-f advertising_filter_policy]\n"
	  "[-a peer_address]\n"
	  "set LE device advertising parameters",
	  &le_set_advertising_param
  },
  {
	  "le_set_advertising_data",
	  "le_set_advertising_data -n $name -f $flag -u $uuid16,$uuid16 -b $byte,$byte,...,$byte\n"
	  "set LE device advertising packed data",
	  &le_set_advertising_data
  },
  {
	  "le_read_buffer_size",
	  "le_read_buffer_size [-v 1|2]\n"
	  "Read the maximum size of ACL and ISO data packets",
	  &le_read_buffer_size
  },
  {
	  "le_read_phy",
	  "le_read_phy <connection_handle>\n"
	  "Read the current connection's transmit and receive PHY",
	  &le_read_phy
  },
  {
	  "le_set_default_phy",
	  "le_set_default_phy auto|1m|2m|coded|hdt [rx_phy]\n"
	  "Set PHY preferences for subsequent LE connections",
	  &le_set_default_phy
  },
  {
	  "le_set_hdt_defaults",
	  "le_set_hdt_defaults <64|128> <auto|0|1> <rate_mask>\n"
	  "Set Core 7.0 HDT MIC length in bits, packet format and preferred ACL rates",
	  &le_set_hdt_defaults
  },
  {
	  "le_set_phy",
	  "le_set_phy <handle> auto|1m|2m|coded|hdt [rx_phy] [--hdt-rates mask] [--hdt-mic 64|128] [--hdt-format auto|0|1]\n"
	  "Request and wait for the negotiated PHY of a connection",
	  &le_set_phy
  },
  {
	  "le_connection_update",
	  "le_connection_update <handle> <min_interval> <max_interval> <latency> <timeout>\n"
	  "Request connection timing (1.25 ms interval, 10 ms timeout)",
	  &le_connection_update
  },
  {
	  "le_set_data_length",
	  "le_set_data_length <handle> <octets> <microseconds> [gfsk|hdt]\n"
	  "Request data length for the selected connection",
	  &le_set_data_length
  },
  {
	  "le_watch_link",
	  "le_watch_link <handle> [seconds]\n"
	  "Observe negotiated connection timing, PHY and data length changes",
	  &le_watch_link
  },
  {
	  "le_link_info",
	  "le_link_info <handle>\n"
	  "Show cached negotiated intervals, PHYs, data lengths and feature pages",
	  &le_link_info
  },
  {
	  "le_read_maximum_data_length",
	  "le_read_maximum_data_length [all|1m|2m|coded|hdt]\n"
	  "Read controller payload and packet-duration capabilities",
	  &le_read_maximum_data_length
  },
  {
	  "le_read_suggested_data_length",
	  "le_read_suggested_data_length [gfsk|hdt]\n"
	  "Read the suggested default payload size and TX duration",
	  &le_read_suggested_data_length
  },
  {
	  "le_write_suggested_data_length",
	  "le_write_suggested_data_length <octets> <microseconds> [gfsk|hdt]\n"
	  "Set suggested default TX payload and duration",
	  &le_write_suggested_data_length
  },
  {
	  "le_scan",
	  "le_scan [-aD] [-A | -E [-c]] [-v] [-n reports] [-t seconds]\n"
	  "        [-i interval] [-w window] (0.625 ms units)\n"
	  "Do an LE scan; -D report duplicates",
	  &le_scan
  },
  {
	  "le_read_white_list_size",
	  "le_read_white_list_size\n"
	  "Read total number of white list entries that can be stored",
	  &le_read_white_list_size
  },
  {
	  "le_clear_white_list",
	  "le_clear_white_list\n"
	  "Clear the white list in the controller",
	  &le_clear_white_list
  },
  {
	  "le_add_device_to_white_list",
	  "le_add_device_to_white_list\n"
	  "[-t public|random] -a address\n"
	  "Add device to the white list",
	  &le_add_device_to_white_list
  },
  {
	  "le_remove_device_from_white_list",
	  "le_remove_device_from_white_list\n"
	  "[-t public|random] -a address\n"
	  "Remove device from the white list",
	  &le_remove_device_from_white_list
  },
  {
	  "le_connect",
	  "le_connect -a address [-t public|random] [-v]\n"
	  "Connect to an LE device",
	  &le_connect
  },
  {
	  "le_read_channel_map",
	  "le_read_channel_map <connection_handle>\n"
	  "Read the channel map for a connection",
	  &le_read_channel_map
  },
  {
	  "le_read_remote_features",
	  "le_read_remote_features <connection_handle>\n"
	  "Read supported features for the device\n"
	  "identified by the connection handle",
	  &le_read_remote_features
  },
  {
	  "le_read_all_remote_features",
	  "le_read_all_remote_features <connection_handle> [highest_page]\n"
	  "Read extended feature pages from the selected LE connection",
	  &le_read_all_remote_features
  },
  {
	  "le_rand",
	  "le_rand\n"
	  "Generate 64 bits of random data",
	  &le_rand
  },
  {
	  NULL,
  }
};
