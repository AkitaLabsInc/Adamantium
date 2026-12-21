/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#ifndef _DEV_SDIO_SDIO_MORSE_H_
#define _DEV_SDIO_SDIO_MORSE_H_

#define SDIO_MORSE_VENDOR 0x325b

struct sdio_func;

/* Both SDIO functions must be claimed exclusively by the radio driver. */
struct sdio_morse {
	struct sdio_func *functions[2];
	uint32_t window[2];
	bool valid[2];
};

struct sdio_morse_region {
	uint32_t start, length;
};

int sdio_morse_init(struct sdio_morse *, struct sdio_func *, struct sdio_func *);
void sdio_morse_invalidate(struct sdio_morse *);
int sdio_morse_read(struct sdio_morse *, uint32_t, void *, size_t);
int sdio_morse_write(struct sdio_morse *, uint32_t, const void *, size_t);
int sdio_morse_stage_firmware(struct sdio_morse *, const void *, size_t,
    const struct sdio_morse_region *, size_t, uint32_t *);

#endif
