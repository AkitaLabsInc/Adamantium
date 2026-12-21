/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */
#include <sys/types.h>
#include <sys/wait.h>

#include <assert.h>

/* Exercise the production ATT parser over record-oriented local sockets. */
#define main btgatt_main
int btgatt_main(int, char **);
#include "btgatt.c"
#undef main

static void
expect_packet(int fd, const uint8_t *expected, size_t size)
{
	uint8_t packet[ATT_MTU_MAX];
	ssize_t n;

	n = recv(fd, packet, sizeof(packet), 0);
	assert(n == (ssize_t)size);
	assert(memcmp(packet, expected, size) == 0);
}

static void
reply(int fd, const uint8_t *packet, size_t size)
{
	assert(send(fd, packet, size, MSG_EOR) == (ssize_t)size);
}

static void
peer(int fd)
{
	uint8_t long_value[23] = { 0x0b };
	const uint8_t services[] = { 0x11, 6, 1, 0, 5, 0, 0x00, 0x18,
	    6, 0, 0xff, 0xff, 0x0f, 0x18 };
	const uint8_t chars[] = { 0x09, 7, 2, 0, 0x12, 3, 0, 0x19, 0x2a };

	expect_packet(fd, (const uint8_t[]){0x10, 1, 0, 0xff, 0xff, 0, 0x28}, 7);
	reply(fd, services, sizeof(services));
	expect_packet(fd, (const uint8_t[]){0x08, 1, 0, 5, 0, 3, 0x28}, 7);
	reply(fd, chars, sizeof(chars));
	expect_packet(fd, (const uint8_t[]){0x08, 4, 0, 5, 0, 3, 0x28}, 7);
	reply(fd, (const uint8_t[]){0x01, 0x08, 4, 0, ATT_NOT_FOUND}, 5);
	expect_packet(fd, (const uint8_t[]){0x0a, 3, 0}, 3);
	reply(fd, (const uint8_t[]){0x1d, 3, 0, 0x11}, 4);
	expect_packet(fd, (const uint8_t[]){0x1e}, 1);
	for (size_t i = 1; i < sizeof(long_value); i++)
		long_value[i] = i;
	reply(fd, long_value, sizeof(long_value));
	expect_packet(fd, (const uint8_t[]){0x0c, 3, 0, 22, 0}, 5);
	reply(fd, (const uint8_t[]){0x0d, 23, 24}, 3);
	expect_packet(fd, (const uint8_t[]){0x12, 3, 0, 0xab, 0xcd}, 5);
	reply(fd, (const uint8_t[]){0x13}, 1);
	expect_packet(fd, (const uint8_t[]){0x04, 4, 0, 5, 0}, 5);
	reply(fd, (const uint8_t[]){0x05, 1, 4, 0, 1, 0x29, 5, 0, 2, 0x29}, 10);
	expect_packet(fd, (const uint8_t[]){0x08, 5, 0, 5, 0, 2, 0x29}, 7);
	reply(fd, (const uint8_t[]){0x09, 4, 5, 0, 2, 0}, 6);
	expect_packet(fd, (const uint8_t[]){0x12, 5, 0, 3, 0}, 5);
	reply(fd, (const uint8_t[]){0x1b, 3, 0, 0xab}, 4);
	reply(fd, (const uint8_t[]){0x13}, 1);
	reply(fd, (const uint8_t[]){0x23, 3, 0, 2, 0, 1, 2,
	    6, 0, 1, 0, 0x44}, 12);
	reply(fd, (const uint8_t[]){0x1d, 3, 0, 0x55}, 4);
	expect_packet(fd, (const uint8_t[]){0x1e}, 1);
	expect_packet(fd, (const uint8_t[]){0x12, 5, 0, 2, 0}, 5);
	reply(fd, (const uint8_t[]){0x13}, 1);
}

static void
malformed_response(const uint8_t *packet, size_t length)
{
	struct att_session session = { .mtu = 23, .timeout = 2 };
	int fd[2], status;
	pid_t pid;

	assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, fd) == 0);
	pid = fork();
	assert(pid >= 0);
	if (pid == 0) {
		close(fd[0]);
		session.fd = fd[1];
		read_value(&session, 3);
		_exit(0);
	}
	close(fd[1]);
	expect_packet(fd[0], (const uint8_t[]){0x0a, 3, 0}, 3);
	reply(fd[0], packet, length);
	assert(waitpid(pid, &status, 0) == pid);
	assert(WIFEXITED(status) && WEXITSTATUS(status) == 1);
	close(fd[0]);
}

int
main(void)
{
	struct att_session session = { .mtu = 23, .timeout = 2 };
	uint8_t value[ATT_VALUE_MAX], oversized[24] = { 0x0b };
	pid_t pid;
	int fd[2], status;

	alarm(20);
	assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, fd) == 0);
	pid = fork();
	assert(pid >= 0);
	if (pid == 0) {
		close(fd[0]);
		peer(fd[1]);
		_exit(0);
	}
	close(fd[1]);
	session.fd = fd[0];
	discover(&session, true, 1, UINT16_MAX);
	discover(&session, false, 1, 5);
	read_value(&session, 3);
	assert(parse_hex("aBcD", value) == 2);
	write_value(&session, 3, value, 2);
	discover_descriptors(&session, 4, 5);
	subscribe(&session, 3, 5, 1, 1);
	assert(session.subscribed_handle == 0);
	close(fd[0]);
	assert(waitpid(pid, &status, 0) == pid);
	assert(WIFEXITED(status) && WEXITSTATUS(status) == 0);
	fflush(stdout);
	malformed_response(oversized, sizeof(oversized));
	malformed_response((const uint8_t[]){0x01, 0x12, 3, 0, 1}, 5);
	malformed_response((const uint8_t[]){0x1d, 3}, 2);
	malformed_response((const uint8_t[]){0x23, 3, 0, 3, 0, 1}, 6);
	malformed_response((const uint8_t[]){0x1b, 0, 0, 1}, 4);
	puts("ATT discovery, read/write, subscription, indication and malformed packet checks passed");
	return (0);
}
