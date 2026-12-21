/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Host LC3 codec bridge for an established LE isochronous data path.
 */
#include <sys/param.h>
#include <sys/endian.h>
#include <sys/procctl.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <lc3.h>
#include <err.h>
#include <errno.h>
#include <netgraph.h>
#include <netgraph/ng_message.h>
#include <netgraph/bluetooth/include/ng_hci_iso.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#define LC3_CHANNELS 2
#define LC3_SAMPLES 480
#define LC3_OCTETS 400

struct codec {
	lc3_encoder_t encoder[LC3_CHANNELS];
	lc3_decoder_t decoder[LC3_CHANNELS];
	int channels, samples_per_frame, octets;
};

struct iso_endpoint {
	int control, data;
	uint16_t handle;
	char path[NG_PATHSIZ];
};

static volatile sig_atomic_t stopped;

static void
stop(int signal __unused)
{
	stopped = 1;
}

static unsigned int
number(const char *arg, unsigned int min, unsigned int max)
{
	char *end;
	unsigned long value;

	errno = 0;
	value = strtoul(arg, &end, 0);
	if (arg[0] == '-' || end == arg || *end != '\0' || errno != 0 ||
	    value < min || value > max)
		errx(1, "Invalid numeric argument: %s", arg);
	return (value);
}

static void
codec_open(struct codec *codec, bool tx, int rate, int interval, int octets, int channels)
{
	unsigned int bytes;

	codec->samples_per_frame = lc3_frame_samples(interval, rate);
	codec->channels = channels;
	codec->octets = octets;
	bytes = tx ? lc3_encoder_size(interval, rate) : lc3_decoder_size(interval, rate);
	if (bytes == 0 || codec->samples_per_frame <= 0 ||
	    codec->samples_per_frame > LC3_SAMPLES)
		errx(1, "Unsupported LC3 rate or duration");
	for (int i = 0; i < channels; i++) {
		void *memory = calloc(1, bytes);
		if (memory == NULL)
			err(1, "LC3 context");
		if (tx) {
			codec->encoder[i] = lc3_setup_encoder(interval, rate, 0, memory);
			if (codec->encoder[i] == NULL)
				errx(1, "LC3 encoder setup failed");
		} else {
			codec->decoder[i] = lc3_setup_decoder(interval, rate, 0, memory);
			if (codec->decoder[i] == NULL)
				errx(1, "LC3 decoder setup failed");
		}
	}
}

static void
codec_close(struct codec *codec)
{
	for (int i = 0; i < codec->channels; i++) {
		free(codec->encoder[i]);
		free(codec->decoder[i]);
	}
}

static int
endpoint_info(struct iso_endpoint *endpoint, struct ng_hci_iso_info *info)
{
	struct ng_mesg *msg;
	int token;

	token = NgSendMsg(endpoint->control, endpoint->path, NGM_HCI_COOKIE,
	    NGM_HCI_NODE_GET_ISO_INFO, &endpoint->handle, sizeof(endpoint->handle));
	if (token < 0)
		return (-1);
	if (NgAllocRecvMsg(endpoint->control, &msg, NULL) < 0)
		return (-1);
	if (msg->header.token != (uint32_t)token ||
	    msg->header.arglen != sizeof(*info)) {
		free(msg);
		errno = EPROTO;
		return (-1);
	}
	memcpy(info, msg->data, sizeof(*info));
	free(msg);
	if (info->handle != endpoint->handle) {
		errno = EPROTO;
		return (-1);
	}
	return (0);
}

static void
node_path(char *path, size_t size, const char *node)
{
	size_t len = strlen(node);

	if (len == 0 || len >= NG_NODESIZ || strspn(node,
	    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") != len)
		errx(1, "Invalid HCI node name");
	snprintf(path, size, "%s:", node);
}

static void
list_cigs(const char *node)
{
	struct ng_hci_iso_cigs cigs;
	struct ng_mesg *msg;
	struct timeval timeout = { .tv_sec = 2 };
	char path[NG_PATHSIZ];
	int control, token;

	node_path(path, sizeof(path), node);
	if (NgMkSockNode(NULL, &control, NULL) < 0 ||
	    setsockopt(control, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) < 0)
		err(1, "Netgraph control socket");
	token = NgSendMsg(control, path, NGM_HCI_COOKIE, NGM_HCI_NODE_GET_ISO_CIGS, NULL, 0);
	if (token < 0 || NgAllocRecvMsg(control, &msg, NULL) < 0)
		err(1, "Query configured CIGs");
	if (msg->header.token != (uint32_t)token || msg->header.arglen != sizeof(cigs))
		errx(1, "Invalid configured CIG reply");
	memcpy(&cigs, msg->data, sizeof(cigs));
	free(msg);
	close(control);
	for (unsigned int id = 0; id < NG_HCI_ISO_CIG_COUNT; id++)
		if ((cigs.allocated[id / 8] & (1U << (id % 8))) != 0)
			printf("%u\n", id);
}

static void
endpoint_open(struct iso_endpoint *endpoint, const char *node, uint16_t handle,
    unsigned int directions)
{
	struct ngm_connect connect = { .ourhook = "audio", .peerhook = NG_HCI_HOOK_ISO };
	struct ng_hci_iso_info info;
	struct timeval timeout = { .tv_sec = 2 };
	node_path(endpoint->path, sizeof(endpoint->path), node);
	endpoint->handle = handle;
	if (NgMkSockNode(NULL, &endpoint->control, &endpoint->data) < 0)
		err(1, "Netgraph socket");
	if (setsockopt(endpoint->control, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) < 0 ||
	    setsockopt(endpoint->data, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) < 0)
		err(1, "Socket timeout");
	if (endpoint_info(endpoint, &info) < 0 ||
	    (info.paths & directions) != directions ||
	    ((directions & NG_HCI_ISO_TX) && (info.packet_length <= 4 || info.fragmented))) {
		errx(1, "The requested CIS data path must be set up first");
	}
	strlcpy(connect.path, endpoint->path, sizeof(connect.path));
	if (NgSendMsg(endpoint->control, ".", NGM_GENERIC_COOKIE,
	    NGM_CONNECT, &connect, sizeof(connect)) < 0)
		err(1, "Connect ISO hook");
}

static bool
read_pcm(void *buf, size_t len)
{
	uint8_t *p = buf;

	while (len != 0 && !stopped) {
		ssize_t n = read(STDIN_FILENO, p, len);

		if (n == 0)
			return (false);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			err(1, "Read PCM");
		}
		p += n;
		len -= n;
	}
	return (len == 0);
}

static void
write_pcm(const int16_t *pcm, size_t samples)
{
	uint8_t buf[LC3_CHANNELS * LC3_SAMPLES * 2], *p = buf;
	size_t len = samples * 2;

	for (size_t i = 0; i < samples; i++)
		le16enc(buf + 2 * i, pcm[i]);
	while (len != 0 && !stopped) {
		ssize_t n = write(STDOUT_FILENO, p, len);

		if (n < 0 && errno == EINTR)
			continue;
		if (n <= 0)
			err(1, "Write PCM");
		p += n;
		len -= n;
	}
}

static unsigned int
iso_fragments(size_t len, size_t capacity)
{
	if (capacity <= 4)
		return (UINT_MAX);
	return (len + 4 <= capacity ? 1 :
	    1 + howmany(len - (capacity - 4), capacity));
}

static void
iso_send(struct iso_endpoint *endpoint, const uint8_t *encoded, size_t len,
    unsigned int capacity, uint16_t sequence)
{
	uint8_t packet[NG_HCI_ISO_MAX_HEADER + LC3_CHANNELS * LC3_OCTETS];
	size_t remaining = len;
	bool first = true;

	while (remaining != 0) {
		unsigned int overhead = first ? 4 : 0;
		size_t bytes = MIN(remaining, capacity - overhead);
		uint16_t pb = first ? (bytes == remaining ? NG_HCI_ISO_COMPLETE :
		    NG_HCI_ISO_FIRST) : (bytes == remaining ? NG_HCI_ISO_LAST : NG_HCI_ISO_CONT);

		packet[0] = NG_HCI_ISO_DATA_PKT;
		le16enc(packet + 1, endpoint->handle | (pb << 12));
		le16enc(packet + 3, bytes + overhead);
		if (first) {
			le16enc(packet + 5, sequence);
			le16enc(packet + 7, len);
		}
		memcpy(packet + 5 + overhead, encoded + len - remaining, bytes);
		if (NgSendData(endpoint->data, "audio", packet, 5 + overhead + bytes) < 0)
			err(1, "Send HCI ISO fragment");
		first = false;
		remaining -= bytes;
	}
}

static void
transmit(struct iso_endpoint *endpoint, struct codec *codec, int interval)
{
	uint8_t pcm_le[LC3_CHANNELS * LC3_SAMPLES * 2], encoded[LC3_CHANNELS * LC3_OCTETS];
	int16_t pcm[LC3_CHANNELS * LC3_SAMPLES];
	struct ng_hci_iso_info info;
	struct timespec next, now;
	const size_t samples = codec->channels * codec->samples_per_frame;
	const size_t bytes = codec->channels * codec->octets;
	uint16_t sequence = 0;
	unsigned int dropped = 0;

	if (clock_gettime(CLOCK_MONOTONIC, &next) != 0)
		err(1, "Clock");
	while (read_pcm(pcm_le, samples * 2)) {
		unsigned int needed;
		int error;

		for (size_t i = 0; i < samples; i++)
			pcm[i] = le16dec(pcm_le + i * 2);
		for (int i = 0; i < codec->channels; i++)
			if (lc3_encode(codec->encoder[i], LC3_PCM_FORMAT_S16, pcm + i, codec->channels,
			    codec->octets, encoded + i * codec->octets) != 0)
				errx(1, "LC3 encode failed");
		error = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
		if (error != 0 && error != EINTR)
			errc(1, error, "Audio clock");
		if (stopped)
			break;
		if (clock_gettime(CLOCK_MONOTONIC, &now) != 0)
			err(1, "Clock");
		/* Avoid sending a burst of stale SDUs after a scheduling delay. */
		if (now.tv_sec > next.tv_sec + 1 ||
		    (now.tv_sec - next.tv_sec) * 1000000000L + now.tv_nsec - next.tv_nsec >
		    interval * 1000L)
			next = now;
		next.tv_nsec += interval * 1000;
		if (next.tv_nsec >= 1000000000) {
			next.tv_sec++;
			next.tv_nsec -= 1000000000;
		}
		if (endpoint_info(endpoint, &info) < 0 || !(info.paths & NG_HCI_ISO_TX))
			errx(1, "ISO stream disconnected");
		if (info.fragmented)
			errx(1, "Incomplete prior ISO SDU");
		needed = iso_fragments(bytes, info.packet_length);
		if (needed > info.total)
			errx(1, "Controller cannot buffer one complete audio SDU");
		/* Leave the stream sequence discontinuity visible on overload. */
		if (needed <= info.free && info.pending < 2 * needed)
			iso_send(endpoint, encoded, bytes, info.packet_length, sequence);
		else
			dropped++;
		sequence++;
	}
	fprintf(stderr, "ISO transmit dropped %u SDUs\n", dropped);
}

static void
decode_sdu(struct codec *codec, const uint8_t *data)
{
	int16_t samples[LC3_CHANNELS * LC3_SAMPLES];

	for (int i = 0; i < codec->channels; i++)
		if (lc3_decode(codec->decoder[i], data != NULL ? data + i * codec->octets : NULL,
		    codec->octets, LC3_PCM_FORMAT_S16, samples + i, codec->channels) < 0)
			errx(1, "LC3 decode failed");
	write_pcm(samples, codec->channels * codec->samples_per_frame);
}

static void
receive(struct iso_endpoint *endpoint, struct codec *codec)
{
	uint8_t packet[NG_HCI_ISO_MAX_HEADER + NG_HCI_ISO_PKT_SIZE];
	uint8_t sdu[LC3_CHANNELS * LC3_OCTETS];
	struct ng_hci_iso_packet p;
	char hook[NG_HOOKSIZ];
	const size_t bytes = codec->channels * codec->octets;
	size_t received = 0;
	uint16_t sequence = 0, next = 0;
	bool fragmented = false, have_next = false, good = false;

	while (!stopped) {
		int n = NgRecvData(endpoint->data, packet, sizeof(packet), hook);

		if (n < 0) {
			struct ng_hci_iso_info info;

			if (errno == EINTR)
				continue;
			if (errno != EAGAIN && errno != EWOULDBLOCK)
				err(1, "Read ISO");
			if (endpoint_info(endpoint, &info) < 0 || !(info.paths & NG_HCI_ISO_RX))
				break;
			continue;
		}
		if (strcmp(hook, "audio") != 0 ||
		    ng_hci_iso_decode(packet, n, n, false, &p) != 0 ||
		    p.handle != endpoint->handle)
			continue;
		const uint8_t *fragment = packet + n - p.fragment_length;
		if (p.boundary == NG_HCI_ISO_FIRST || p.boundary == NG_HCI_ISO_COMPLETE) {
			sequence = p.sequence;
			received = 0;
			good = p.status == 0 && p.sdu_length == bytes;
			fragmented = p.boundary == NG_HCI_ISO_FIRST;
		} else if (!fragmented)
			continue;
		if (p.fragment_length > sizeof(sdu) - received) {
			good = false;
		} else {
			memcpy(sdu + received, fragment, p.fragment_length);
			received += p.fragment_length;
		}
		if (p.boundary == NG_HCI_ISO_FIRST || p.boundary == NG_HCI_ISO_CONT)
			continue;
		fragmented = false;
		if (have_next) {
			uint16_t gap = sequence - next;

			if (gap >= 0x8000)
				continue; /* Duplicate or older SDU. */
			for (unsigned int i = 0; i < MIN(gap, 4); i++)
				decode_sdu(codec, NULL);
		}
		decode_sdu(codec, good && received == bytes ? sdu : NULL);
		next = sequence + 1;
		have_next = true;
	}
}

/* Both directions share the one controller ISO hook. Each process has its
 * own Netgraph control socket so credit and stream-state replies cannot be
 * consumed by the wrong direction. The data socket is full duplex. */
static int
duplex(struct iso_endpoint *endpoint, struct codec *tx, int tx_interval,
    struct codec *rx)
{
	struct iso_endpoint receiver = *endpoint;
	struct timeval timeout = { .tv_sec = 2 };
	struct sigaction action = { .sa_handler = stop };
	pid_t parent = getpid(), child, result;
	int status, death_signal = SIGTERM;

	if (NgMkSockNode(NULL, &receiver.control, NULL) < 0 ||
	    setsockopt(receiver.control, SOL_SOCKET, SO_RCVTIMEO, &timeout,
	    sizeof(timeout)) < 0)
		err(1, "Duplex control socket");
	sigemptyset(&action.sa_mask);
	if (sigaction(SIGCHLD, &action, NULL) < 0)
		err(1, "Duplex signal handler");
	child = fork();
	if (child < 0)
		err(1, "Duplex transmit process");
	if (child == 0) {
		close(receiver.control);
		if (procctl(P_PID, getpid(), PROC_PDEATHSIG_CTL, &death_signal) < 0)
			err(1, "Duplex parent notification");
		if (getppid() != parent)
			_exit(1);
		transmit(endpoint, tx, tx_interval);
		close(endpoint->data);
		close(endpoint->control);
		_exit(0);
	}
	/* The transmitter retains the original socket node's control endpoint. */
	receive(&receiver, rx);
	result = waitpid(child, &status, WNOHANG);
	if (result == 0) {
		(void)kill(child, SIGTERM);
		do {
			result = waitpid(child, &status, 0);
		} while (result < 0 && errno == EINTR);
	}
	close(receiver.control);
	return (result == child && WIFEXITED(status) ? WEXITSTATUS(status) : 1);
}

/* Exercise the linked encoder, decoder and packet-loss concealment. */
static void
codec_selftest(void)
{
	const int rates[] = {8000, 16000, 24000, 32000, 48000};
	const int intervals[] = {7500, 10000};
	int16_t pcm[LC3_SAMPLES * LC3_CHANNELS], decoded[LC3_SAMPLES * LC3_CHANNELS];
	uint8_t encoded[LC3_OCTETS * LC3_CHANNELS];

	for (unsigned int r = 0; r < nitems(rates); r++) {
		for (unsigned int d = 0; d < nitems(intervals); d++) {
			struct codec tx = {0}, rx = {0};
			uint64_t energy = 0;

			codec_open(&tx, true, rates[r], intervals[d], 80, 2);
			codec_open(&rx, false, rates[r], intervals[d], 80, 2);
			for (int frame = 0; frame < 8; frame++) {
				for (int i = 0; i < tx.samples_per_frame * 2; i++)
					pcm[i] = ((i + frame * tx.samples_per_frame * 2) % 97) * 400 - 19200;
				for (int ch = 0; ch < 2; ch++) {
					if (lc3_encode(tx.encoder[ch], LC3_PCM_FORMAT_S16, pcm + ch,
					    2, 80, encoded + 80 * ch) != 0 ||
					    lc3_decode(rx.decoder[ch], frame == 4 ? NULL : encoded + 80 * ch,
					    80, LC3_PCM_FORMAT_S16, decoded + ch, 2) != (frame == 4 ? 1 : 0))
						errx(1, "LC3 codec self-test failed");
				}
				for (int i = 0; i < tx.samples_per_frame * 2; i++)
					energy += (int64_t)decoded[i] * decoded[i];
			}
			if (energy == 0)
				errx(1, "LC3 decoder produced no signal");
			codec_close(&tx);
			codec_close(&rx);
		}
	}
	puts("LC3 encoding, decoding and loss concealment passed at five rates and both durations");
}

int
main(int argc, char **argv)
{
	struct iso_endpoint endpoint;
	struct codec codec = {0}, rx_codec = {0};
	struct sigaction sa = { .sa_handler = stop };
	unsigned int rate, interval, octets, channels;
	bool tx, both;
	int result = 0;

	if (argc == 2 && strcmp(argv[1], "selftest") == 0) {
		codec_selftest();
		return (0);
	}
	if (argc == 3 && strcmp(argv[1], "cigs") == 0) {
		list_cigs(argv[2]);
		return (0);
	}
	both = argc == 12 && strcmp(argv[3], "duplex") == 0;
	if (!both && argc != 7 && argc != 8)
		errx(1, "usage: btiso cigs node | btiso node handle tx|rx rate interval octets [channels] | btiso node handle duplex tx-rate tx-interval tx-octets tx-channels rx-rate rx-interval rx-octets rx-channels");
	tx = strcmp(argv[3], "tx") == 0;
	if (!tx && !both && strcmp(argv[3], "rx") != 0)
		errx(1, "Direction must be tx, rx or duplex");
	rate = number(argv[4], 8000, 48000);
	interval = number(argv[5], 7500, 10000);
	octets = number(argv[6], 20, LC3_OCTETS);
	channels = argc >= 8 ? number(argv[7], 1, LC3_CHANNELS) : 1;
	if ((rate != 8000 && rate != 16000 && rate != 24000 && rate != 32000 && rate != 48000) ||
	    (interval != 7500 && interval != 10000))
		errx(1, "Unsupported LC3 sample rate or frame duration");
	sigemptyset(&sa.sa_mask);
	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGTERM, &sa, NULL);
	codec_open(&codec, tx || both, rate, interval, octets, channels);
	if (both) {
		unsigned int rx_rate = number(argv[8], 8000, 48000);
		unsigned int rx_interval = number(argv[9], 7500, 10000);

		if ((rx_rate != 8000 && rx_rate != 16000 && rx_rate != 24000 &&
		    rx_rate != 32000 && rx_rate != 48000) ||
		    (rx_interval != 7500 && rx_interval != 10000))
			errx(1, "Unsupported receive LC3 rate or duration");
		codec_open(&rx_codec, false, rx_rate, rx_interval,
		    number(argv[10], 20, LC3_OCTETS), number(argv[11], 1, LC3_CHANNELS));
	}
	endpoint_open(&endpoint, argv[1], number(argv[2], 0, 0x0eff),
	    both ? NG_HCI_ISO_TX | NG_HCI_ISO_RX : tx ? NG_HCI_ISO_TX : NG_HCI_ISO_RX);
	if (both)
		result = duplex(&endpoint, &codec, interval, &rx_codec);
	else if (tx)
		transmit(&endpoint, &codec, interval);
	else
		receive(&endpoint, &codec);
	close(endpoint.data);
	close(endpoint.control);
	codec_close(&codec);
	if (both)
		codec_close(&rx_codec);
	return (result);
}
