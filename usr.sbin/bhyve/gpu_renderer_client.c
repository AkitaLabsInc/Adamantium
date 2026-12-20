/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/param.h>
#include <sys/capsicum.h>
#include <sys/mman.h>
#include <sys/procdesc.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/uio.h>
#include <dev/vmm/vmm_mem.h>

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <vmmapi.h>

#include "gpu_renderer.h"
#include "iov.h"

#define GPU_RENDER_TIMEOUT 10000

struct gpu_renderer {
	int socket;
	int procdesc;
	uint8_t *stage;
	uint64_t sequence;
	unsigned int capsets;
	unsigned int features;
};

int
gpu_renderer_reserve(int *fd, void **mapping)
{
	int error;

	*fd = shm_open(SHM_ANON, O_RDWR | O_CLOEXEC, 0600);
	if (*fd < 0)
		return (-1);
	if (ftruncate(*fd, GPU_RENDER_STAGE_SIZE) != 0)
		goto fail;
	*mapping = mmap(NULL, GPU_RENDER_STAGE_SIZE, PROT_READ | PROT_WRITE,
	    MAP_SHARED | MAP_NOCORE, *fd, 0);
	if (*mapping == MAP_FAILED)
		goto fail;
	memset(*mapping, 0, GPU_RENDER_STAGE_SIZE);
	return (0);
fail:
	error = errno;
	close(*fd);
	*fd = -1;
	errno = error;
	return (-1);
}

static int
render_limit_mmap(int fd)
{
	cap_rights_t rights;

	cap_rights_init(&rights, CAP_MMAP_RW, CAP_FSTAT);
	return (cap_rights_limit(fd, &rights));
}

/* Restrict the renderer's VM descriptor to system-memory mappings. */
static int
render_memory(struct vmctx *ctx, struct gpu_render_init *init)
{
	vm_paddr_t gpa = 0;
	vm_ooffset_t offset;
	size_t length;
	int segid, prot, flags;

	while (vm_mmap_getnext(ctx, &gpa, &segid, &offset, &length,
	    &prot, &flags) == 0) {
		if (segid >= VM_SYSMEM && segid < VM_MAXSYSMEM) {
			if (init->maps == GPU_RENDER_MAPS || length == 0 ||
			    gpa + length < gpa) {
				errno = EOVERFLOW;
				return (-1);
			}
			init->memory[init->maps++] = (struct gpu_render_mapping){
			    .gpa = gpa, .length = length };
		}
		if (length == 0 || gpa + length < gpa) {
			errno = EOVERFLOW;
			return (-1);
		}
		gpa += length;
	}
	if (errno != ENOENT || init->maps == 0) {
		if (init->maps == 0)
			errno = EINVAL;
		return (-1);
	}
	return (0);
}

static int
render_send(int fd, const void *data, size_t size)
{
	ssize_t sent;

	do {
		sent = send(fd, data, size, MSG_NOSIGNAL);
	} while (sent < 0 && errno == EINTR);
	if (sent != (ssize_t)size) {
		if (sent >= 0)
			errno = EIO;
		return (-1);
	}
	return (0);
}

static int
render_recv(int fd, struct gpu_render_reply *reply)
{
	struct pollfd pfd = { .fd = fd, .events = POLLIN };
	struct timespec start, now;
	struct iovec iov = { .iov_base = reply, .iov_len = sizeof(*reply) };
	struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1 };
	int remaining, n;
	ssize_t bytes;

	if (clock_gettime(CLOCK_MONOTONIC, &start) != 0)
		return (-1);
	remaining = GPU_RENDER_TIMEOUT;
	for (;;) {
		n = poll(&pfd, 1, remaining);
		if (n >= 0 || errno != EINTR)
			break;
		if (clock_gettime(CLOCK_MONOTONIC, &now) != 0)
			return (-1);
		remaining = GPU_RENDER_TIMEOUT - (int)((now.tv_sec - start.tv_sec) *
		    1000 + (now.tv_nsec - start.tv_nsec) / 1000000);
		if (remaining <= 0) {
			n = 0;
			break;
		}
	}
	if (n == 0) {
		errno = ETIMEDOUT;
		return (-1);
	}
	if (n < 0)
		return (-1);
	bytes = recvmsg(fd, &msg, MSG_DONTWAIT);
	if (bytes != sizeof(*reply) || (msg.msg_flags & MSG_TRUNC) != 0) {
		if (bytes >= 0)
			errno = EIO;
		return (-1);
	}
	return (0);
}

static void
render_disconnect(struct gpu_renderer *renderer)
{
	if (renderer == NULL)
		return;
	if (renderer->socket != -1)
		close(renderer->socket);
	/* The process descriptor terminates a stuck or abandoned helper. */
	if (renderer->procdesc != -1)
		close(renderer->procdesc);
	renderer->socket = renderer->procdesc = -1;
}

void
gpu_renderer_stop(struct gpu_renderer *renderer)
{
	render_disconnect(renderer);
	free(renderer);
}

struct gpu_renderer *
gpu_renderer_start(struct vmctx *ctx, const char *rendernode, int stagefd,
    void *stage, size_t scanout_size, size_t resource_limit, uint32_t width,
    uint32_t height, uint32_t fps)
{
	struct gpu_render_init init = { .version = GPU_RENDER_PROTOCOL,
	    .width = width, .height = height, .fps = fps,
	    .scanout_size = scanout_size, .resource_limit = resource_limit };
	struct gpu_render_reply reply;
	struct gpu_renderer *renderer;
	struct stat st;
	int pair[2] = {-1, -1}, fds[5] = {-1, -1, -1, -1, -1};
	int pass[5] = {-1, -1, -1, -1, -1}, i, error;
	char path[MAXPATHLEN];
	char program[] = GPU_RENDERER_PATH;
	char env_path[] = "PATH=/usr/bin:/bin", env_home[] = "HOME=/var/empty";
	char env_cache[] = "MESA_SHADER_CACHE_DISABLE=true";
	char env_egl[] = "EGL_PLATFORM=surfaceless";
	char *const argv[] = { program, NULL };
	char *const env[] = { env_path, env_home, env_cache, env_egl, NULL };
	pid_t pid;

	renderer = calloc(1, sizeof(*renderer));
	if (renderer == NULL)
		return (NULL);
	renderer->socket = renderer->procdesc = -1;
	if (render_memory(ctx, &init) != 0 ||
	    socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair) != 0)
		goto fail;
	fds[0] = pair[1];
	fds[1] = vm_get_device_fd(ctx);
	fds[2] = stagefd;
	if (snprintf(path, sizeof(path), "/dev/vmm.io/%s.gpu", vm_get_name(ctx)) >=
	    (int)sizeof(path)) {
		errno = ENAMETOOLONG;
		goto fail;
	}
	fds[3] = open(path, O_RDWR | O_CLOEXEC | O_NOFOLLOW);
	fds[4] = open(rendernode, O_RDWR | O_CLOEXEC | O_NOFOLLOW);
	if (fds[3] < 0 || fds[4] < 0 || fstat(fds[4], &st) != 0)
		goto fail;
	if (!S_ISCHR(st.st_mode)) {
		errno = ENODEV;
		goto fail;
	}
	/* Duplicate above the fixed descriptor range before the fork. */
	for (i = 0; i < 5; i++) {
		pass[i] = fcntl(fds[i], F_DUPFD_CLOEXEC, GPU_RENDER_DRM + 1);
		if (pass[i] < 0)
			goto fail;
	}
	for (i = 1; i <= 3; i++)
		if (render_limit_mmap(pass[i]) != 0)
			goto fail;
	pid = pdfork(&renderer->procdesc, PD_CLOEXEC);
	if (pid < 0)
		goto fail;
	if (pid == 0) {
		/* A multithreaded bhyve child uses async-signal-safe operations only. */
		for (i = 0; i < 5; i++)
			if (dup2(pass[i], GPU_RENDER_SOCKET + i) < 0)
				_exit(127);
		closefrom(GPU_RENDER_DRM + 1);
		close(STDIN_FILENO);
		execve(GPU_RENDERER_PATH, argv, env);
		_exit(127);
	}
	close(pair[1]);
	pair[1] = -1;
	for (i = 0; i < 5; i++) {
		close(pass[i]);
		pass[i] = -1;
	}
	close(fds[3]);
	close(fds[4]);
	fds[3] = fds[4] = -1;
	renderer->socket = pair[0];
	pair[0] = -1;
	renderer->stage = stage;
	if (render_send(renderer->socket, &init, sizeof(init)) != 0 ||
	    render_recv(renderer->socket, &reply) != 0)
		goto fail;
	if (reply.error != 0 || reply.sequence != 0 || reply.length != 0 ||
	    reply.capsets == 0 || reply.capsets > 2) {
		errno = reply.error > 0 ? reply.error : EPROTO;
		goto fail;
	}
	renderer->capsets = reply.capsets;
	renderer->features = reply.features & GPU_RENDER_CONTEXT_INIT;
	return (renderer);
fail:
	error = errno;
	for (i = 0; i < 5; i++)
		if (pass[i] >= 0)
			close(pass[i]);
	for (i = 0; i < 2; i++)
		if (pair[i] >= 0)
			close(pair[i]);
	for (i = 3; i < 5; i++)
		if (fds[i] >= 0)
			close(fds[i]);
	gpu_renderer_stop(renderer);
	errno = error;
	return (NULL);
}

unsigned int
gpu_renderer_capsets(const struct gpu_renderer *renderer)
{
	return (renderer->capsets);
}

unsigned int
gpu_renderer_features(const struct gpu_renderer *renderer)
{
	return (renderer->features);
}

static int
render_exchange(struct gpu_renderer *renderer, struct gpu_render_message *message,
    struct gpu_render_reply *reply)
{
	if (renderer->socket < 0) {
		errno = EIO;
		return (-1);
	}
	message->sequence = ++renderer->sequence;
	if (render_send(renderer->socket, message, sizeof(*message)) != 0 ||
	    render_recv(renderer->socket, reply) != 0 ||
	    reply->sequence != message->sequence || reply->error != 0 ||
	    reply->length > message->writable || reply->length > GPU_RENDER_OUTPUT_SIZE) {
		render_disconnect(renderer);
		errno = EIO;
		return (-1);
	}
	return (0);
}

int
gpu_renderer_command(struct gpu_renderer *renderer, unsigned int queue, unsigned int features,
    const struct iovec *iov, unsigned int readable, unsigned int writable, size_t *used)
{
	struct gpu_render_message message = { .operation = GPU_RENDER_REQUEST,
	    .queue = queue, .features = features & renderer->features };
	struct gpu_render_reply reply;
	size_t length, offset;
	unsigned int i;

	length = count_iov(iov, readable);
	if (length > GPU_RENDER_INPUT_SIZE) {
		errno = EMSGSIZE;
		return (-1);
	}
	message.length = length;
	message.writable = MIN(count_iov(iov + readable, writable), GPU_RENDER_OUTPUT_SIZE);
	offset = 0;
	for (i = 0; i < readable; i++) {
		memcpy(renderer->stage + offset, iov[i].iov_base, iov[i].iov_len);
		offset += iov[i].iov_len;
	}
	if (render_exchange(renderer, &message, &reply) != 0)
		return (-1);
	*used = buf_to_iov(renderer->stage + GPU_RENDER_INPUT_SIZE, reply.length,
	    iov + readable, writable);
	return (0);
}

int
gpu_renderer_reset(struct gpu_renderer *renderer)
{
	struct gpu_render_message message = { .operation = GPU_RENDER_RESET };
	struct gpu_render_reply reply;

	return (render_exchange(renderer, &message, &reply));
}
