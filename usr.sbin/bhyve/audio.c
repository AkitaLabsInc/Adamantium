/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2016 Alex Teaca <iateaca@FreeBSD.org>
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
 * THIS SOFTWARE IS PROVIDED BY THE AUTHOR ``AS IS'' AND
 * ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
 * ARE DISCLAIMED.  IN NO EVENT SHALL THE AUTHOR OR CONTRIBUTORS BE LIABLE
 * FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
 * DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS
 * OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
 * HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
 * LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY
 * OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF
 * SUCH DAMAGE.
 *
 */

#include <sys/cdefs.h>
#ifndef WITHOUT_CAPSICUM
#include <sys/capsicum.h>
#include <capsicum_helpers.h>
#endif

#include <stdio.h>
#include <stdlib.h>
#include <fcntl.h>
#include <poll.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <assert.h>
#include <errno.h>
#include <err.h>
#include <sysexits.h>

#include "audio.h"
#include "pci_hda.h"

/*
 * Audio Player internal data structures
 */

struct audio {
	int fd;
	uint8_t dir;
	uint8_t inited;
	unsigned period_frames;
	unsigned periods;
	char dev_name[64];
};

/*
 * Audio Player module function definitions
 */

/*
 * audio_init - initialize an instance of audio player
 * @dev_name - the backend sound device used to play / capture
 * @dir - dir = 1 for write mode, dir = 0 for read mode
 */
struct audio *
audio_init(const char *dev_name, uint8_t dir, unsigned period_frames,
    unsigned periods)
{
	struct audio *aud = NULL;
#ifndef WITHOUT_CAPSICUM
	cap_rights_t rights;
	cap_ioctl_t cmds[] = {
	    SNDCTL_DSP_RESET, SNDCTL_DSP_SETFMT, SNDCTL_DSP_CHANNELS,
	    SNDCTL_DSP_SPEED, SNDCTL_DSP_SETFRAGMENT,
	    SNDCTL_DSP_GETOSPACE, SNDCTL_DSP_GETISPACE,
	};
#endif
	size_t nlen;

	assert(dev_name);

	aud = calloc(1, sizeof(*aud));
	if (!aud)
		return NULL;

	nlen = strlen(dev_name);
	if (nlen < sizeof(aud->dev_name))
		memcpy(aud->dev_name, dev_name, nlen + 1);
	else {
		DPRINTF("dev_name too big");
		free(aud);
		return NULL;
	}

	aud->dir = dir;
	aud->period_frames = period_frames;
	aud->periods = periods;

	aud->fd = open(aud->dev_name,
	    (aud->dir ? O_WRONLY : O_RDONLY) | O_NONBLOCK | O_CLOEXEC, 0);
	if (aud->fd == -1) {
		DPRINTF("Failed to open dev: %s, errno: %d",
		    aud->dev_name, errno);
		free(aud);
		return (NULL);
	}

#ifndef WITHOUT_CAPSICUM
	cap_rights_init(&rights, CAP_IOCTL, CAP_READ, CAP_WRITE, CAP_EVENT);
	if (caph_rights_limit(aud->fd, &rights) == -1)
		errx(EX_OSERR, "Unable to apply rights for sandbox");
	if (caph_ioctls_limit(aud->fd, cmds, nitems(cmds)) == -1)
		errx(EX_OSERR, "Unable to limit ioctl rights for sandbox");
#endif

	return aud;
}

void
audio_destroy(struct audio *aud)
{
	if (aud != NULL) {
		close(aud->fd);
		free(aud);
	}
}

/*
 * audio_set_params - reset the sound device and set the audio params
 * @aud - the audio player to be configured
 * @params - the audio parameters to be set
 */
int
audio_set_params(struct audio *aud, struct audio_params *params)
{
	int audio_fd;
	int format, channels, rate;
	int err;
	audio_buf_info info;
	unsigned bytes, shift;
	int fragment;

	assert(aud);
	assert(params);

	if ((audio_fd = aud->fd) < 0) {
		DPRINTF("Incorrect audio device descriptor for %s",
		    aud->dev_name);
		return (-1);
	}

	/* Reset the device if it was previously opened */
	if (aud->inited) {
		err = ioctl(audio_fd, SNDCTL_DSP_RESET, NULL);
		if (err == -1) {
			DPRINTF("Failed to reset fd: %d, errno: %d",
			    aud->fd, errno);
			return (-1);
		}
	} else
		aud->inited = 1;

	/* Set the Format (Bits per Sample) */
	format = params->format;
	err = ioctl(audio_fd, SNDCTL_DSP_SETFMT, &format);
	if (err == -1) {
		DPRINTF("Fail to set fmt: 0x%x errno: %d",
		    params->format, errno);
		return -1;
	}

	/* The device does not support the requested audio format */
	if (format != params->format) {
		DPRINTF("Mismatch format: 0x%x params->format: 0x%x",
		    format, params->format);
		return -1;
	}

	/* Set the Number of Channels */
	channels = params->channels;
	err = ioctl(audio_fd, SNDCTL_DSP_CHANNELS, &channels);
	if (err == -1) {
		DPRINTF("Fail to set channels: %d errno: %d",
		    params->channels, errno);
		return -1;
	}

	/* The device does not support the requested no. of channels */
	if (channels != params->channels) {
		DPRINTF("Mismatch channels: %d params->channels: %d",
		    channels, params->channels);
		return -1;
	}

	/* Set the Sample Rate / Speed */
	rate = params->rate;
	err = ioctl(audio_fd, SNDCTL_DSP_SPEED, &rate);
	if (err == -1) {
		DPRINTF("Fail to set speed: %d errno: %d",
		    params->rate, errno);
		return -1;
	}

	/* The device does not support the requested rate / speed */
	if (rate != params->rate) {
		DPRINTF("Mismatch rate: %d params->rate: %d",
		    rate, params->rate);
		return -1;
	}

	if (aud->period_frames != 0) {
		bytes = aud->period_frames * params->frame_size;
		for (shift = 4; shift < 16 && (1U << shift) < bytes; shift++)
			;
		fragment = (aud->periods << 16) | shift;
		if (ioctl(audio_fd, SNDCTL_DSP_SETFRAGMENT, &fragment) == -1)
			warn("HDA %s: cannot set requested OSS fragments", aud->dev_name);
		if (ioctl(audio_fd, aud->dir ? SNDCTL_DSP_GETOSPACE :
		    SNDCTL_DSP_GETISPACE, &info) == 0)
			fprintf(stderr, "HDA %s: %d fragments of %d bytes (%.2f ms total at %d Hz)\n",
			    aud->dev_name, info.fragstotal, info.fragsize,
			    1000.0 * info.fragstotal * info.fragsize /
			    (params->rate * params->frame_size), params->rate);
	}
	return 0;
}

/*
 * OSS may return partial I/O or EAGAIN. Poll in short intervals so a
 * guest stream stop/reset can cancel the transfer without waiting for a
 * stalled sound device. A dead backend cannot spin or terminate the VM.
 */
static int
audio_wait(struct audio *aud, const _Atomic uint64_t *active,
    uint64_t generation)
{
	struct pollfd pfd = { .fd = aud->fd,
	    .events = aud->dir ? POLLOUT : POLLIN };
	int i, ready;

	for (i = 0; i < 100; i++) {
		if (atomic_load_explicit(active, memory_order_acquire) != generation) {
			errno = ECANCELED;
			return (-1);
		}
		ready = poll(&pfd, 1, 10);
		if (ready > 0) {
			if (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)) {
				errno = EIO;
				return (-1);
			}
			if (pfd.revents & pfd.events)
				return (0);
		} else if (ready < 0 && errno != EINTR) {
			return (-1);
		}
	}
	errno = ETIMEDOUT;
	return (-1);
}

/*
 * audio_playback - plays samples to the sound device using blocking operations
 * @aud - the audio player used to play the samples
 * @buf - the buffer containing the samples
 * @count - the number of bytes in buffer
 */
int
audio_playback(struct audio *aud, const uint8_t *buf, size_t count,
    const _Atomic uint64_t *active, uint64_t generation)
{
	ssize_t len;
	size_t total;
	int audio_fd;

	assert(aud);
	assert(aud->dir);
	assert(buf);

	audio_fd = aud->fd;
	assert(audio_fd != -1);

	for (total = 0; total < count;) {
		if (atomic_load_explicit(active, memory_order_acquire) != generation) {
			errno = ECANCELED;
			return (-1);
		}
		len = write(audio_fd, buf + total, count - total);
		if (len < 0 && errno == EINTR)
			continue;
		if (len < 0 && errno == EAGAIN) {
			if (audio_wait(aud, active, generation) != 0)
				return (-1);
			continue;
		}
		if (len <= 0) {
			if (len == 0)
				errno = EIO;
			return (-1);
		}
		total += len;
	}

	return 0;
}

/*
 * audio_record - records samples from the sound device using
 * blocking operations.
 * @aud - the audio player used to capture the samples
 * @buf - the buffer to receive the samples
 * @count - the number of bytes to capture in buffer
 * Returns -1 on error and 0 on success
 */
int
audio_record(struct audio *aud, uint8_t *buf, size_t count,
    const _Atomic uint64_t *active, uint64_t generation)
{
	ssize_t len;
	size_t total;
	int audio_fd;

	assert(aud);
	assert(!aud->dir);
	assert(buf);

	audio_fd = aud->fd;
	assert(audio_fd != -1);

	for (total = 0; total < count;) {
		if (atomic_load_explicit(active, memory_order_acquire) != generation) {
			errno = ECANCELED;
			return (-1);
		}
		len = read(audio_fd, buf + total, count - total);
		if (len < 0 && errno == EINTR)
			continue;
		if (len < 0 && errno == EAGAIN) {
			if (audio_wait(aud, active, generation) != 0)
				return (-1);
			continue;
		}
		if (len <= 0) {
			if (len == 0)
				errno = EIO;
			return (-1);
		}
		total += len;
	}

	return 0;
}
