/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Manual comparison of two RFB scanners on amd64.  From usr.sbin/bhyve
 * with BASE set to the reference commit, build with the same compiler
 * and options for both revisions:
 *
 *   d=$(mktemp -d)
 *   git show "${BASE}:usr.sbin/bhyve/rfb.c" > "$d/before.c"
 *   flags="-O2 -I. -I../../sys -DWITHOUT_CAPSICUM"
 *   cc $flags -DRFB_BEFORE="\"$d/before.c\"" -c tests/rfb_bench.c -o "$d/old.o"
 *   cc $flags tests/rfb_bench.c "$d/old.o" -lpthread -lz -o "$d/bench"
 *   "$d/bench" 100
 *   "$d/bench" 100 rotate
 *
 * This measures CPU time in rfb_send_screen(), including writes to
 * /dev/null.  It excludes guest drawing, transport and presentation.
 * Both sources must implement the same RFB test fixture interface.
 */

#undef NDEBUG
#include <assert.h>

#ifdef RFB_BEFORE
#define NO_OPENSSL
#define rfb_init rfb_before_init
#include RFB_BEFORE
#else
/* Reuse the console fixture and its image for both implementations. */
#define main rfb_test_main
#include "rfb_test.c"
#undef main
#endif

/* Use a separate translation unit and private state for each revision. */
struct scanner {
	void (*init)(int, int, int);
	int (*scan)(int);
	uint32_t **pixels;
	void (*destroy)(void);
};

static struct rfb_softc state;

static void
init(int fd, int width, int height)
{
	size_t cells;

	memset(&state, 0, sizeof(state));
	state.width = width;
	state.height = height;
	state.hw_crc = sse42_supported();
	cells = howmany(width, PIX_PER_CELL) * howmany(height, PIX_PER_CELL);
	state.crc = calloc(cells, sizeof(*state.crc));
	state.crc_tmp = calloc(cells, sizeof(*state.crc_tmp));
	assert(state.crc != NULL && state.crc_tmp != NULL);
	assert(rfb_send_screen(&state, fd, true) == 1);
}

static int
scan(int fd)
{
	return (rfb_send_screen(&state, fd, false));
}

static void
destroy(void)
{
	free(state.crc);
	free(state.crc_tmp);
	free(state.framebuf);
	free(state.rectbuf);
}

#ifdef RFB_BEFORE
const struct scanner before = {init, scan, &state.framebuf, destroy};
#else
extern const struct scanner before;
static const struct scanner after = {init, scan, &state.framebuf, destroy};

static double
cpu_us(void)
{
	struct timespec ts;

	assert(clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts) == 0);
	return (ts.tv_sec * 1e6 + ts.tv_nsec / 1e3);
}

static int
compare(const void *a, const void *b)
{
	double x = *(const double *)a, y = *(const double *)b;

	return ((x > y) - (x < y));
}

enum workload { IDLE, CURSOR, TERMINAL, EDGE, DENSE, PIXELS };

static void
draw(enum workload mode, int w, int h)
{
	int x, y;

	switch (mode) {
	case IDLE:
		break;
	case CURSOR:
		image.data[w * (h / 2) + w / 2]++;
		break;
	case TERMINAL:
	case DENSE:
		for (y = 0; y < (mode == TERMINAL ? 128 : h); y += 32)
			for (x = 0; x < w; x += 32)
				image.data[y * w + x]++;
		break;
	case EDGE:
		for (y = 31; y < h; y += 32)
			image.data[(y + 1) * w - 1]++;
		break;
	case PIXELS:
		for (x = 0; x < w * h; x++)
			image.data[x]++;
		break;
	}
}

static void
run(int fd, int w, int h, int count, bool rotate)
{
	const struct scanner *pair[] = { &before, &after };
	const char *names[] = { "idle", "cursor", "terminal", "edge", "dense",
	    "pixels" };
	double samples[3][512], elapsed[2], start;
	uint32_t *tmp, seed = 0x23df78;
	size_t size = (size_t)w * h * sizeof(*image.data);
	int i, j, k, rc;
	enum workload mode;

	image.width = w;
	image.height = h;
	image.data = malloc(size);
	assert(image.data != NULL);
	for (i = 0; i < w * h; i++) {
		seed ^= seed << 13;
		seed ^= seed >> 17;
		seed ^= seed << 5;
		image.data[i] = seed;
	}
	after.init(fd, w, h);
	before.init(fd, w, h);
	for (mode = IDLE; mode <= PIXELS; mode++) {
		for (i = -3; i < count; i++) {
			draw(mode, w, h);
			/* Balance allocation placement independently of order. */
			if (rotate && i % 2 == 0) {
				tmp = *before.pixels;
				*before.pixels = *after.pixels;
				*after.pixels = tmp;
			}
			for (j = 0; j < 2; j++) {
				k = (i ^ j) & 1;
				start = cpu_us();
				rc = pair[k]->scan(fd);
				elapsed[k] = cpu_us() - start;
				assert(rc == (mode != IDLE));
			}
			if (i >= 0) {
				samples[0][i] = elapsed[0];
				samples[1][i] = elapsed[1];
				samples[2][i] = elapsed[1] / elapsed[0];
			}
		}
		assert(memcmp(*before.pixels, image.data, size) == 0);
		assert(memcmp(*after.pixels, image.data, size) == 0);
		for (j = 0; j < 3; j++)
			qsort(samples[j], count, sizeof(double), compare);
		printf("w=%d %s p50=%.1f-%.1f p90=%.1f-%.1f ratio=%.1f%%\n",
		    w, names[mode], samples[0][count / 2],
		    samples[1][count / 2], samples[0][count * 9 / 10],
		    samples[1][count * 9 / 10], samples[2][count / 2] * 100);
		fflush(stdout);
	}
	before.destroy();
	after.destroy();
	free(image.data);
}

int
main(int argc, char **argv)
{
	char *end;
	long count;
	int fd;

	if ((argc != 2 && argc != 3) ||
	    (argc == 3 && strcmp(argv[2], "rotate") != 0))
		errx(1, "usage: bench samples [rotate]");
	count = strtol(argv[1], &end, 10);
	if (*end != '\0' || count < 1 || count > 512)
		errx(1, "choose 1 to 512 samples per workload");
	fd = open("/dev/null", O_WRONLY);
	assert(fd >= 0);
	printf("CPU microseconds before-after, %ld pairs, rotate=%d, SSE4.2=%d\n",
	    count, argc == 3, sse42_supported());
	run(fd, 1920, 1080, count, argc == 3);
	run(fd, 3840, 2160, count, argc == 3);
	close(fd);
	return (0);
}
#endif
