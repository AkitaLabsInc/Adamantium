/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Play two distinguishable stereo channels on the test VM's USB device.
 */
#include <sys/types.h>
#include <sys/ioctl.h>
#include <sys/soundcard.h>

#include <err.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <unistd.h>

static void
setting(int fd, unsigned long request, int expected)
{
	int value = expected;

	if (ioctl(fd, request, &value) == -1)
		err(1, "PCM negotiation");
	if (value != expected)
		errx(1, "PCM parameter %d, expected %d", value, expected);
}

int
main(void)
{
	int16_t buffer[1024][2];
	int fd, fragment;
	ssize_t n;

	if (access("/root/workstation-iso-test", F_OK) == -1)
		errx(1, "requires a disposable workstation test VM");
	if ((fd = open("/dev/dsp0", O_WRONLY)) == -1)
		err(1, "dsp0");
	setting(fd, SNDCTL_DSP_SETFMT, AFMT_S16_LE);
	setting(fd, SNDCTL_DSP_CHANNELS, 2);
	setting(fd, SNDCTL_DSP_SPEED, 48000);
	if (ioctl(fd, SNDCTL_DSP_GETBLKSIZE, &fragment) == -1)
		err(1, "block size");
	printf("USB playback S16LE stereo 48 kHz, fragment %d bytes\n", fragment);
	for (unsigned int i = 0; i < 1024; i++) {
		buffer[i][0] = (i & 64) ? 12000 : -12000;
		buffer[i][1] = (i & 32) ? 12000 : -12000;
	}
	for (int i = 0; i < 96; i++) {
		for (size_t offset = 0; offset < sizeof(buffer); offset += n) {
			n = write(fd, (char *)buffer + offset, sizeof(buffer) - offset);
			if (n <= 0)
				err(1, "PCM write");
		}
	}
	if (ioctl(fd, SNDCTL_DSP_SYNC, NULL) == -1)
		err(1, "PCM drain");
	if (close(fd) == -1)
		err(1, "PCM close");
	return (0);
}
