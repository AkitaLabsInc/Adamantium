/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Minimal Linux userspace for the bhyve CPU, memory, block and network test.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <cpuid.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/ethtool.h>
#include <linux/fs.h>
#include <linux/sockios.h>
#include <net/if.h>
#include <netinet/ip.h>
#include <netinet/ip_icmp.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <unistd.h>

static int migration;

static void
require(int okay, const char *operation)
{
	if (okay)
		return;
	if (migration) {
		fprintf(stderr, "BHYVE_LINUX_MIGRATION_FAIL %s (errno %d)\n",
		    operation, errno);
		for (;;)
			pause();
	}
	fprintf(stderr, "BHYVE_LINUX_SMOKE_FAIL %s (errno %d)\n", operation, errno);
	sync();
	reboot(RB_POWER_OFF);
	_exit(1);
}

static void
load_modules(void)
{
	char path[PATH_MAX], name[PATH_MAX];
	FILE *list;
	int fd;

	list = fopen("/modules/modules.list", "r");
	require(list != NULL, "open module list");
	while (fgets(name, sizeof(name), list) != NULL) {
		name[strcspn(name, "\n")] = '\0';
		require(snprintf(path, sizeof(path), "/modules/%s", name) < (int)sizeof(path),
		    "module path length");
		fd = open(path, O_RDONLY);
		require(fd >= 0, path);
		require(syscall(SYS_finit_module, fd, "", 0) == 0 || errno == EEXIST, path);
		close(fd);
	}
	require(!ferror(list), "read module list");
	fclose(list);
}

static void
test_cpu_memory(void)
{
	struct utsname info;
	unsigned int eax, ebx, ecx, edx;
	char vendor[13] = { 0 };
	const size_t length = 32 * 1024 * 1024;
	volatile unsigned char *memory;
	long cpus;

	require(uname(&info) == 0, "uname");
	__cpuid(0x40000000, eax, ebx, ecx, edx);
	memcpy(vendor, &ebx, 4);
	memcpy(vendor + 4, &ecx, 4);
	memcpy(vendor + 8, &edx, 4);
	cpus = sysconf(_SC_NPROCESSORS_ONLN);
	printf("Linux kernel %s, hypervisor %s, CPUs %ld\n", info.release, vendor, cpus);
	require(strstr(vendor, "bhyve") != NULL && cpus >= 2, "bhyve SMP identity");
	memory = malloc(length);
	require(memory != NULL, "guest memory allocation");
	for (size_t i = 0; i < length; i++)
		memory[i] = (unsigned char)(i * 31);
	for (size_t i = 0; i < length; i++)
		require(memory[i] == (unsigned char)(i * 31), "guest memory coherence");
	free((void *)memory);
	puts("Guest SMP and memory passed");
}

static int
open_scratch_disk(void)
{
	uint64_t size;
	int fd = -1;

	for (int i = 0; i < 100 && fd < 0; i++) {
		fd = open("/dev/vdb", O_RDWR | O_SYNC | O_DIRECT);
		if (fd < 0)
			usleep(100000);
	}
	require(fd >= 0, "open VirtIO scratch disk");
	/* Only the harness's dedicated 4 MiB scratch image may be written. */
	require(ioctl(fd, BLKGETSIZE64, &size) == 0 && size == 4 * 1024 * 1024,
	    "verify scratch disk size");
	return (fd);
}

static void
test_disk(void)
{
	void *buffer = NULL;
	int fd;

	fd = open_scratch_disk();
	require(posix_memalign(&buffer, 4096, 4096) == 0, "aligned disk buffer");
	memset(buffer, 0x6d, 4096);
	require(pwrite(fd, buffer, 4096, 0) == 4096 && fsync(fd) == 0,
	    "VirtIO disk write and flush");
	memset(buffer, 0, 4096);
	require(pread(fd, buffer, 4096, 0) == 4096, "VirtIO disk read");
	for (int i = 0; i < 4096; i++)
		require(((unsigned char *)buffer)[i] == 0x6d, "VirtIO disk coherence");
	close(fd);
	free(buffer);
	puts("VirtIO block read/write/flush passed");
}

static uint16_t
checksum(const void *data, size_t length)
{
	const uint16_t *words = data;
	uint32_t sum = 0;

	while (length >= 2) {
		sum += *words++;
		length -= 2;
	}
	if (length != 0)
		sum += *(const unsigned char *)words;
	while (sum >> 16)
		sum = (sum & 0xffff) + (sum >> 16);
	return ((uint16_t)~sum);
}

static void
ping_peer(void)
{
	struct sockaddr_in peer = { .sin_family = AF_INET };
	struct timeval timeout = { 2, 0 };
	unsigned char packet[2048];
	int fd, echoed = 0;
	ssize_t length;

	fd = socket(AF_INET, SOCK_RAW, IPPROTO_ICMP);
	require(fd >= 0, "ICMP socket");
	require(setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) == 0,
	    "ICMP receive timeout");
	inet_pton(AF_INET, "192.0.2.1", &peer.sin_addr);
	for (int i = 0; i < 5 && !echoed; i++) {
		struct icmphdr ping = { .type = ICMP_ECHO };

		ping.un.echo.id = htons(1234);
		ping.un.echo.sequence = htons(i + 1);
		ping.checksum = checksum(&ping, sizeof(ping));
		require(sendto(fd, &ping, sizeof(ping), 0, (void *)&peer, sizeof(peer)) ==
		    sizeof(ping), "VirtIO network send");
		while ((length = recv(fd, packet, sizeof(packet), 0)) > 0) {
			struct iphdr *ip = (void *)packet;
			struct icmphdr *reply;
			size_t offset = ip->ihl * 4;

			if (offset < sizeof(*ip) || length < (ssize_t)(offset + sizeof(*reply)))
				continue;
			reply = (void *)(packet + offset);
			if (ip->saddr == peer.sin_addr.s_addr && reply->type == ICMP_ECHOREPLY &&
			    reply->un.echo.id == ping.un.echo.id &&
			    reply->un.echo.sequence == ping.un.echo.sequence) {
				echoed = 1;
				break;
			}
		}
	}
	require(echoed, "VirtIO network peer response");
	close(fd);
	puts("VirtIO network ICMP exchange passed");
}

static int
configure_network(const char *ip)
{
	struct ifreq request = { 0 };
	struct sockaddr_in *address = (void *)&request.ifr_addr;
	int fd;

	fd = socket(AF_INET, SOCK_DGRAM, 0);
	require(fd >= 0, "network socket");
	strcpy(request.ifr_name, "eth0");
	address->sin_family = AF_INET;
	inet_pton(AF_INET, ip, &address->sin_addr);
	require(ioctl(fd, SIOCSIFADDR, &request) == 0, "VirtIO network address");
	inet_pton(AF_INET, "255.255.255.0", &address->sin_addr);
	require(ioctl(fd, SIOCSIFNETMASK, &request) == 0, "VirtIO network mask");
	require(ioctl(fd, SIOCGIFFLAGS, &request) == 0, "VirtIO network flags");
	request.ifr_flags |= IFF_UP;
	require(ioctl(fd, SIOCSIFFLAGS, &request) == 0, "VirtIO network up");
	return (fd);
}

static void
test_network(void)
{
	struct ifreq request = { 0 };
	struct ethtool_channels channels = { .cmd = ETHTOOL_GCHANNELS };
	int fd;

	fd = configure_network("192.0.2.2");
	ping_peer();

	/* Legacy single-queue guests can still run the original smoke test. */
	strcpy(request.ifr_name, "eth0");
	request.ifr_data = (void *)&channels;
	if (ioctl(fd, SIOCETHTOOL, &request) == 0 && channels.max_combined >= 2) {
		for (unsigned int count = 1; count <= 2; count++) {
			channels.cmd = ETHTOOL_SCHANNELS;
			channels.combined_count = count;
			require(ioctl(fd, SIOCETHTOOL, &request) == 0, "set VirtIO channels");
			memset(&channels, 0, sizeof(channels));
			channels.cmd = ETHTOOL_GCHANNELS;
			require(ioctl(fd, SIOCETHTOOL, &request) == 0 &&
			    channels.combined_count == count, "read back VirtIO channels");
			printf("VirtIO net active queue pairs: %u/%u\n",
			    channels.combined_count, channels.max_combined);
			ping_peer();
		}
		puts("BHYVE_LINUX_MQ_PASS");
	}
	close(fd);
}

static void
test_wakeup(void)
{
	cpu_set_t cpus;
	pid_t worker;
	int status;

	worker = fork();
	require(worker != -1, "start vmwake");
	if (worker == 0) {
		CPU_ZERO(&cpus);
		CPU_SET(1, &cpus);
		if (sched_setaffinity(0, sizeof(cpus), &cpus) < 0)
			_exit(1);
		puts("BHYVE_LINUX_WAKEUP");
		execl("/vmwake", "vmwake", "10000", "1000", NULL);
		_exit(1);
	}
	require(waitpid(worker, &status, 0) == worker && WIFEXITED(status) &&
	    WEXITSTATUS(status) == 0, "wake-up probe on vCPU 1");
}

static void
run_migration(void)
{
	pid_t worker;
	int status;

	/* Leave the scratch image untouched for the migration workload. */
	close(open_scratch_disk());
	close(configure_network("192.0.2.3"));
	worker = fork();
	require(worker != -1, "start migration guest");
	if (worker == 0) {
		execl("/migration", "migration", "guest", NULL);
		perror("exec /migration");
		_exit(1);
	}
	require(waitpid(worker, &status, 0) == worker, "wait for migration guest");
	if (!WIFEXITED(status) || WEXITSTATUS(status) != 0)
		fprintf(stderr, "BHYVE_LINUX_MIGRATION_FAIL guest status %#x\n", status);
	/* The lab controls both hosts and decides when to stop this VM. */
	for (;;)
		pause();
}

int
main(void)
{
	const char *mode = getenv("bhyve_migration");

	migration = mode != NULL && strcmp(mode, "1") == 0;
	setvbuf(stdout, NULL, _IONBF, 0);
	require(mount("proc", "/proc", "proc", 0, NULL) == 0, "mount proc");
	require(mount("sysfs", "/sys", "sysfs", 0, NULL) == 0, "mount sysfs");
	require(mount("devtmpfs", "/dev", "devtmpfs", 0, NULL) == 0, "mount devtmpfs");
	if (migration) {
		load_modules();
		run_migration();
	}
	test_cpu_memory();
	load_modules();
	test_disk();
	test_network();
	if (getenv("bhyve_wakeup") != NULL)
		test_wakeup();
	/* Allow time for the host to request and verify live balloon changes. */
	if (getenv("bhyve_balloon") != NULL) {
		puts("BHYVE_LINUX_BALLOON_READY");
		sleep(20);
	}
	puts("BHYVE_LINUX_SMOKE_PASS");
	sync();
	reboot(RB_POWER_OFF);
	for (;;)
		pause();
}
