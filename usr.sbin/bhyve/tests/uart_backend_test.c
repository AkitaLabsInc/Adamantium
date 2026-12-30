/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#undef NDEBUG
#include <assert.h>
#include "../mevent.c"
#include "../uart_backend.c"

int raw_stdio;

static void
drain(int fd __unused, enum ev_type type __unused, void *arg)
{
	uart_rxfifo_drain(arg, false);
}

/* Apply pending changes and poll without starting a dispatcher thread. */
static int
poll_uart(void)
{
	struct kevent changes[MEVENT_MAX], event;
	struct timespec timeout = { 0 };
	int n;

	n = mevent_build(changes);
	n = kevent(mfd, changes, n, &event, 1, &timeout);
	assert(n >= 0);
	if (n == 1) {
		assert((event.flags & EV_ERROR) == 0);
		mevent_handle(&event, 1);
	}
	return (n);
}

int
main(void)
{
	struct uart_softc sc = { 0 };
	int pair[2];

	/* A reconnect installs a fresh read event on an already full FIFO. */
	uart_rxfifo_reset(&sc, 1);
	assert(uart_rxfifo_putchar(&sc, 'A', true) == 0);
	assert(socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0, pair) == 0);
	sc.tty.opened = sc.tty.is_socket = true;
	sc.tty.rfd = sc.tty.wfd = pair[0];
	sc.mev = mevent_add(pair[0], EVF_READ, drain, &sc);
	assert(sc.mev != NULL);
	assert(write(pair[1], "B", 1) == 1);
	assert(poll_uart() == 1);
	assert(poll_uart() == 0);

	/* The pending byte must be delivered once the guest makes room. */
	assert(uart_rxfifo_getchar(&sc) == 'A');
	assert(poll_uart() == 1);
	assert(uart_rxfifo_getchar(&sc) == 'B');
	assert(uart_rxfifo_getchar(&sc) == -1);
	uart_tcp_disconnect(&sc);
	assert(poll_uart() == 0);
	close(pair[1]);
	close(mfd);
	return (0);
}
