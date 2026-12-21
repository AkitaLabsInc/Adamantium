/*
 * WPA Supplicant - ASCII passphrase to WPA PSK tool
 * Copyright (c) 2003-2005, Jouni Malinen <j@w1.fi>
 *
 * This software may be distributed under the terms of the BSD license.
 * See README for more details.
 */

#include "includes.h"
#include <termios.h>

#include "common.h"
#include "crypto/sha1.h"


int main(int argc, char *argv[])
{
	struct termios term;
	unsigned char psk[32];
	unsigned char ssid_bytes[SSID_MAX_LEN];
	int i;
	char *ssid, *passphrase, buf[64], *pos;
	size_t len, ssid_len;
	bool hex_ssid = false;

	if (argc < 2) {
		printf("usage: wpa_passphrase <ssid> [passphrase]\n"
			"       wpa_passphrase -H <hex-ssid>\n"
			"\nIf passphrase is left out, it will be read from "
			"stdin\n");
		return 1;
	}

	/* Installer mode accepts arbitrary SSID bytes and writes only the key.
	 * Read the passphrase from stdin to keep it out of process arguments. */
	if (argc == 3 && os_strcmp(argv[1], "-H") == 0) {
		len = os_strlen(argv[2]);
		if (len < 2 || len > 2 * sizeof(ssid_bytes) || (len & 1) ||
		    hexstr2bin(argv[2], ssid_bytes, len / 2)) {
			fprintf(stderr, "SSID must contain 1..32 hexadecimal bytes\n");
			return 1;
		}
		hex_ssid = true;
		ssid = (char *)ssid_bytes;
		ssid_len = len / 2;
	} else {
		ssid = argv[1];
		ssid_len = os_strlen(ssid);
	}

	if (argc > 2 && !hex_ssid) {
		passphrase = argv[2];
	} else {
		bool ctrl_echo = false, notty = false, read_ok;

		fprintf(stderr, "# reading passphrase from stdin\n");
		if (tcgetattr(STDIN_FILENO, &term) < 0) {
			if (errno == ENOTTY) {
				notty = true;
				goto read_pw;
			}
			perror("tcgetattr");
			return 1;
		}
		ctrl_echo = term.c_lflag & ECHO;
		term.c_lflag &= ~ECHO;
		if (ctrl_echo && tcsetattr(STDIN_FILENO, TCSANOW, &term) < 0) {
			perror("tcsetattr:error disabling echo");
			return 1;
		}
	read_pw:
		read_ok = fgets(buf, sizeof(buf), stdin) != NULL;
		if (read_ok && hex_ssid && os_strlen(buf) == sizeof(buf) - 1 &&
		    !os_strchr(buf, '\n')) {
			int next = getchar();
			if (next != '\n' && next != '\r' && next != EOF)
				read_ok = false;
		}
		if (!notty)
			term.c_lflag |= ECHO;
		if (!notty &&
		    ctrl_echo && tcsetattr(STDIN_FILENO, TCSANOW, &term) < 0) {
			perror("tcsetattr:error enabling echo");
			return 1;
		}
		if (!read_ok) {
			fprintf(stderr, "Failed to read a valid passphrase\n");
			return 1;
		}
		buf[sizeof(buf) - 1] = '\0';
		pos = buf;
		while (*pos != '\0') {
			if (*pos == '\r' || *pos == '\n') {
				*pos = '\0';
				break;
			}
			pos++;
		}
		passphrase = buf;
	}

	len = os_strlen(passphrase);
	if (len < 8 || len > 63) {
		fprintf(stderr, "Passphrase must be 8..63 characters\n");
		return 1;
	}
	if (has_ctrl_char((u8 *) passphrase, len)) {
		fprintf(stderr, "Invalid passphrase character\n");
		return 1;
	}

	if (pbkdf2_sha1(passphrase, (u8 *) ssid, ssid_len, 4096, psk, 32)
	    != 0) {
		fprintf(stderr, "Error in pbkdf2_sha1()\n");
		return 1;
	}

	if (hex_ssid) {
		for (i = 0; i < 32; i++)
			printf("%02x", psk[i]);
		printf("\n");
		forced_memzero(psk, sizeof(psk));
		forced_memzero(buf, sizeof(buf));
		return 0;
	}

	printf("network={\n");
	printf("\tssid=\"%s\"\n", ssid);
	printf("\t#psk=\"%s\"\n", passphrase);
	printf("\tpsk=");
	for (i = 0; i < 32; i++)
		printf("%02x", psk[i]);
	printf("\n");
	printf("}\n");

	return 0;
}
