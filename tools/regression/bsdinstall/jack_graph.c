/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Six private JACK channels. No physical ports and no allocation or
 * blocking operations in either process callback.
 */
#include <jack/jack.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#define CHANNELS 6
static jack_port_t *src[CHANNELS], *dst[CHANNELS];
static jack_nframes_t period;
static atomic_uint streak, xruns;

static int
generate(jack_nframes_t n, void *arg)
{
	float *samples;

	(void)arg;
	for (unsigned int i = 0; i < CHANNELS; i++) {
		samples = jack_port_get_buffer(src[i], n);
		for (jack_nframes_t j = 0; j < n; j++)
			samples[j] = (j & 1 ? -1.0f : 1.0f) * (i + 1) / 16;
	}
	return (0);
}

static int
capture(jack_nframes_t n, void *arg)
{
	const float *samples;

	(void)arg;
	if (n != period)
		goto invalid;
	for (unsigned int i = 0; i < CHANNELS; i++) {
		samples = jack_port_get_buffer(dst[i], n);
		for (jack_nframes_t j = 0; j < n; j++) {
			if (samples[j] != (j & 1 ? -1.0f : 1.0f) * (i + 1) / 16)
				goto invalid;
		}
	}
	atomic_fetch_add(&streak, 1);
	return (0);
invalid:
	atomic_store(&streak, 0);
	return (0);
}

static int
xrun(void *arg)
{
	(void)arg;
	atomic_fetch_add(&xruns, 1);
	atomic_store(&streak, 0);
	return (0);
}

int
main(int argc, char **argv)
{
	jack_client_t *producer, *consumer;
	char name[32];
	int rc = 1;
	jack_status_t status = 0;

	if (argc != 2 || getenv("DESKTOP_TEST_GRAPH") == NULL)
		return (2);
	period = strtoul(argv[1], NULL, 10);
	producer = jack_client_open("desktop-generator", JackNoStartServer, &status);
	consumer = jack_client_open("desktop-capture", JackNoStartServer, &status);
	if (producer == NULL || consumer == NULL) {
		fprintf(stderr, "JACK client creation failed (%#x)\n", status);
		goto done;
	}
	for (unsigned int i = 0; i < CHANNELS; i++) {
		snprintf(name, sizeof(name), "channel_%u", i);
		src[i] = jack_port_register(producer, name,
		    JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
		dst[i] = jack_port_register(consumer, name,
		    JACK_DEFAULT_AUDIO_TYPE, JackPortIsInput, 0);
		if (src[i] == NULL || dst[i] == NULL) {
			fprintf(stderr, "JACK channel %u registration failed\n", i);
			goto done;
		}
	}
	if (jack_set_process_callback(producer, generate, NULL) != 0 ||
	    jack_set_process_callback(consumer, capture, NULL) != 0 ||
	    jack_set_xrun_callback(consumer, xrun, NULL) != 0 ||
	    jack_activate(producer) != 0 || jack_activate(consumer) != 0) {
		fprintf(stderr, "JACK callback activation failed\n");
		goto done;
	}
	for (unsigned int i = 0; i < CHANNELS; i++) {
		/* PipeWire announces ports to the other client asynchronously. */
		for (int retry = 0; retry < 200; retry++) {
			if (jack_port_by_name(producer, jack_port_name(dst[i])) != NULL)
				break;
			usleep(10000);
		}
		int error = jack_connect(producer, jack_port_name(src[i]),
		    jack_port_name(dst[i]));
		if (error != 0) {
			fprintf(stderr, "JACK channel %u connect failed (%d)\n", i, error);
			goto done;
		}
	}
	for (int i = 0; i < 500 && atomic_load(&streak) < 256; i++)
		usleep(10000);
	printf("JACK channels=%u rate=%u period=%u clean_periods=%u xruns=%u\n",
	    CHANNELS, jack_get_sample_rate(consumer), jack_get_buffer_size(consumer),
	    atomic_load(&streak), atomic_load(&xruns));
	if (atomic_load(&streak) >= 256 && jack_get_sample_rate(consumer) == 48000)
		rc = 0;
done:
	if (consumer != NULL)
		jack_client_close(consumer);
	if (producer != NULL)
		jack_client_close(producer);
	return (rc);
}
