/*-
 * SPDX-License-Identifier: BSD-2-Clause
 */

#include <sys/param.h>
#include <sys/capsicum.h>
#include <sys/mman.h>
#include <sys/procdesc.h>
#include <sys/queue.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/uio.h>
#include <dev/virtio/gpu/virtio_gpu.h>
#include <dev/vmm/vmm_mem.h>

#include <errno.h>
#include <err.h>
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

struct gpu_blob_mapping {
	TAILQ_ENTRY(gpu_blob_mapping) link;
	uint32_t resource;
	uint64_t offset;
	size_t size;
	void *addr;
	int fd;
	bool installed;
};

struct gpu_renderer {
	int socket;
	int procdesc;
	uint8_t *stage;
	uint64_t sequence;
	unsigned int capsets;
	unsigned int features;
	struct vmctx *ctx;
	TAILQ_HEAD(, gpu_blob_mapping) mappings;
	uint64_t aperture;
	size_t aperture_size;
	bool aperture_enabled;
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
render_recv(int fd, struct gpu_render_reply *reply, int *received)
{
	union {
		struct cmsghdr align;
		char buf[CMSG_SPACE(4 * sizeof(int))];
	} control;
	struct pollfd pfd = { .fd = fd, .events = POLLIN };
	struct timespec start, now;
	struct iovec iov = { .iov_base = reply, .iov_len = sizeof(*reply) };
	struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1,
	    .msg_control = control.buf, .msg_controllen = sizeof(control.buf) };
	struct cmsghdr *cmsg;
	bool invalid = false;
	int remaining, n;
	ssize_t bytes;

	*received = -1;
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
	bytes = recvmsg(fd, &msg, MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
	if (bytes < 0)
		return (-1);
	for (cmsg = CMSG_FIRSTHDR(&msg); cmsg != NULL; cmsg = CMSG_NXTHDR(&msg, cmsg)) {
		if (cmsg->cmsg_level != SOL_SOCKET || cmsg->cmsg_type != SCM_RIGHTS ||
		    cmsg->cmsg_len < CMSG_LEN(sizeof(int))) {
			invalid = true;
			continue;
		}
		size_t count = (cmsg->cmsg_len - CMSG_LEN(0)) / sizeof(int);
		for (size_t i = 0; i < count; i++) {
			int passed;
			memcpy(&passed, CMSG_DATA(cmsg) + i * sizeof(passed), sizeof(passed));
			if (*received == -1)
				*received = passed;
			else {
				close(passed);
				invalid = true;
			}
		}
	}
	if (invalid || bytes != sizeof(*reply) ||
	    (msg.msg_flags & (MSG_TRUNC | MSG_CTRUNC)) != 0) {
		if (*received != -1)
			close(*received);
		*received = -1;
		errno = EIO;
		return (-1);
	}
	return (0);
}

static struct gpu_blob_mapping *
render_find_mapping(struct gpu_renderer *renderer, uint32_t resource)
{
	struct gpu_blob_mapping *mapping;

	TAILQ_FOREACH(mapping, &renderer->mappings, link)
		if (mapping->resource == resource)
			return (mapping);
	return (NULL);
}

static void
render_uninstall(struct gpu_renderer *renderer, struct gpu_blob_mapping *mapping)
{
	if (!mapping->installed)
		return;
	/* Never release the exporter while guest CPUs still have access. */
	if (vm_unmap_user_mem(renderer->ctx, renderer->aperture + mapping->offset,
	    mapping->size) != 0)
		err(1, "virtio-gpu: cannot remove host-visible resource %u", mapping->resource);
	mapping->installed = false;
}

static void
render_remove_mapping(struct gpu_renderer *renderer, struct gpu_blob_mapping *mapping)
{
	render_uninstall(renderer, mapping);
	TAILQ_REMOVE(&renderer->mappings, mapping, link);
	munmap(mapping->addr, mapping->size);
	close(mapping->fd);
	free(mapping);
}

static void
render_clear_mappings(struct gpu_renderer *renderer)
{
	struct gpu_blob_mapping *mapping;

	while ((mapping = TAILQ_FIRST(&renderer->mappings)) != NULL)
		render_remove_mapping(renderer, mapping);
}

int
gpu_renderer_baraddr(struct gpu_renderer *renderer, bool enabled, uint64_t address)
{
	struct gpu_blob_mapping *mapping;

	if (renderer == NULL || renderer->aperture_size == 0)
		return (0);
	TAILQ_FOREACH(mapping, &renderer->mappings, link)
		render_uninstall(renderer, mapping);
	renderer->aperture_enabled = false;
	if (!enabled)
		return (0);
	if (address > UINT64_MAX - renderer->aperture_size ||
	    (address & (renderer->aperture_size - 1)) != 0) {
		errno = EINVAL;
		return (-1);
	}
	renderer->aperture = address;
	TAILQ_FOREACH(mapping, &renderer->mappings, link) {
		if (vm_map_user_mem(renderer->ctx, address + mapping->offset,
		    mapping->addr, mapping->size) != 0) {
			int error = errno;
			TAILQ_FOREACH(mapping, &renderer->mappings, link)
				render_uninstall(renderer, mapping);
			errno = error;
			return (-1);
		}
		mapping->installed = true;
	}
	renderer->aperture_enabled = true;
	return (0);
}

static int
render_map_blob(struct gpu_renderer *renderer, const struct virtio_gpu_resource_map_blob *cmd,
    const struct gpu_render_reply *reply, int fd)
{
	struct gpu_blob_mapping *mapping, *other;
	struct stat st;
	long pagesize = sysconf(_SC_PAGESIZE);
	uint64_t size = reply->blob_size, offset = cmd->offset;

	if (pagesize <= 0 || !renderer->aperture_enabled || cmd->resource_id == 0 ||
	    size == 0 || size % pagesize != 0 || offset % pagesize != 0 ||
	    offset > renderer->aperture_size || size > renderer->aperture_size - offset) {
		errno = EINVAL;
		return (-1);
	}
	TAILQ_FOREACH(other, &renderer->mappings, link) {
		if (other->resource == cmd->resource_id || (offset < other->offset + other->size &&
		    other->offset < offset + size)) {
			errno = EEXIST;
			return (-1);
		}
	}
	if (render_limit_mmap(fd) != 0)
		return (-1);
	if (reply->fd_type == GPU_RENDER_FD_SHM &&
	    (fstat(fd, &st) != 0 || st.st_size < 0 || (uint64_t)st.st_size < size)) {
		errno = EINVAL;
		return (-1);
	}
	mapping = calloc(1, sizeof(*mapping));
	if (mapping == NULL)
		return (-1);
	mapping->addr = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_NOCORE, fd, 0);
	if (mapping->addr == MAP_FAILED) {
		free(mapping);
		return (-1);
	}
	if (vm_map_user_mem(renderer->ctx, renderer->aperture + offset, mapping->addr, size) != 0) {
		int error = errno;
		munmap(mapping->addr, size);
		free(mapping);
		errno = error;
		return (-1);
	}
	mapping->resource = cmd->resource_id;
	mapping->offset = offset;
	mapping->size = size;
	mapping->fd = fd;
	mapping->installed = true;
	TAILQ_INSERT_TAIL(&renderer->mappings, mapping, link);
	return (0);
}

static void
render_disconnect(struct gpu_renderer *renderer)
{
	if (renderer == NULL)
		return;
	render_clear_mappings(renderer);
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
    uint32_t height, uint32_t fps, size_t aperture_size)
{
	struct gpu_render_init init = { .version = GPU_RENDER_PROTOCOL,
	    .width = width, .height = height, .fps = fps,
	    .scanout_size = scanout_size, .resource_limit = resource_limit,
	    .features = aperture_size != 0 ? GPU_RENDER_VENUS : 0 };
	struct gpu_render_reply reply;
	struct gpu_renderer *renderer;
	struct stat st;
	int pair[2] = {-1, -1}, fds[5] = {-1, -1, -1, -1, -1};
	int pass[5] = {-1, -1, -1, -1, -1}, i, error, received;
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
	renderer->ctx = ctx;
	renderer->aperture_size = aperture_size;
	TAILQ_INIT(&renderer->mappings);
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
	    render_recv(renderer->socket, &reply, &received) != 0)
		goto fail;
	if (received != -1) {
		close(received);
		errno = EPROTO;
		goto fail;
	}
	if (reply.error != 0 || reply.sequence != 0 || reply.length != 0 ||
	    reply.reserved != 0 || reply.blob_size != 0 || reply.fd_type != 0 ||
	    reply.capsets == 0 || reply.capsets > (aperture_size != 0 ? 3U : 2U) ||
	    (aperture_size != 0 && (reply.features & (GPU_RENDER_VENUS | GPU_RENDER_BLOB |
	    GPU_RENDER_CONTEXT_INIT)) != (GPU_RENDER_VENUS | GPU_RENDER_BLOB | GPU_RENDER_CONTEXT_INIT))) {
		errno = reply.error > 0 ? reply.error : EPROTO;
		goto fail;
	}
	renderer->capsets = reply.capsets;
	renderer->features = reply.features & (GPU_RENDER_CONTEXT_INIT |
	    (aperture_size != 0 ? GPU_RENDER_BLOB | GPU_RENDER_VENUS : 0));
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
    struct gpu_render_reply *reply, int *received)
{
	*received = -1;
	if (renderer->socket < 0) {
		errno = EIO;
		return (-1);
	}
	message->sequence = ++renderer->sequence;
	if (render_send(renderer->socket, message, sizeof(*message)) != 0 ||
	    render_recv(renderer->socket, reply, received) != 0 ||
	    reply->sequence != message->sequence || reply->error != 0 ||
	    reply->capsets != 0 || reply->features != 0 || reply->reserved != 0 ||
	    reply->length > message->writable || reply->length > GPU_RENDER_OUTPUT_SIZE ||
	    (*received == -1 && (reply->blob_size != 0 || reply->fd_type != 0)) ||
	    (*received != -1 && (reply->blob_size == 0 ||
	    (reply->fd_type != GPU_RENDER_FD_DMABUF && reply->fd_type != GPU_RENDER_FD_SHM)))) {
		if (*received != -1)
			close(*received);
		*received = -1;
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
	struct gpu_blob_mapping *mapping;
	struct virtio_gpu_ctrl_hdr *out;
	struct virtio_gpu_resource_map_blob command = {0};
	uint32_t flags = VIRTIO_GPU_FLAG_FENCE;
	size_t length, offset;
	unsigned int i;
	int received, error;

	length = count_iov(iov, readable);
	if (length < sizeof(command.hdr) || length > GPU_RENDER_INPUT_SIZE) {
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
	/* Keep a private command header for all guest aperture operations. */
	memcpy(&command, renderer->stage, MIN(length, sizeof(command)));
	if ((message.features & GPU_RENDER_CONTEXT_INIT) != 0 && command.hdr.ring_idx < 64)
		flags |= VIRTIO_GPU_FLAG_INFO_RING_IDX;
	if (queue == 0 && (command.hdr.flags & ~flags) == 0 &&
	    command.hdr.type == VIRTIO_GPU_CMD_RESOURCE_UNREF &&
	    length >= sizeof(struct virtio_gpu_resource_unref) &&
	    (mapping = render_find_mapping(renderer, command.resource_id)) != NULL)
		render_remove_mapping(renderer, mapping);
	if (render_exchange(renderer, &message, &reply, &received) != 0)
		return (-1);
	out = (void *)(renderer->stage + GPU_RENDER_INPUT_SIZE);
	if (received != -1) {
		const struct virtio_gpu_resp_map_info *info = (const void *)out;
		if (queue != 0 || (message.features & GPU_RENDER_BLOB) == 0 ||
		    (command.hdr.flags & ~flags) != 0 ||
		    command.hdr.type != VIRTIO_GPU_CMD_RESOURCE_MAP_BLOB ||
		    length < sizeof(command) || reply.length != sizeof(struct virtio_gpu_resp_map_info) ||
		    out->type != VIRTIO_GPU_RESP_OK_MAP_INFO ||
		    info->map_info < VIRTIO_GPU_MAP_CACHE_CACHED || info->map_info > VIRTIO_GPU_MAP_CACHE_WC) {
			close(received);
			render_disconnect(renderer);
			errno = EPROTO;
			return (-1);
		}
		if (render_map_blob(renderer, &command, &reply, received) != 0) {
			error = errno;
			close(received);
			out->type = error == ENOMEM || error == ENOSPC ? VIRTIO_GPU_RESP_ERR_OUT_OF_MEMORY :
			    error == EINVAL || error == EEXIST ? VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER :
			    VIRTIO_GPU_RESP_ERR_UNSPEC;
			reply.length = sizeof(*out);
		}
	} else if (reply.length >= sizeof(*out)) {
		if (out->type == VIRTIO_GPU_RESP_OK_MAP_INFO) {
			render_disconnect(renderer);
			errno = EPROTO;
			return (-1);
		}
		if (queue == 0 && (message.features & GPU_RENDER_BLOB) != 0 &&
		    (command.hdr.flags & ~flags) == 0 &&
		    command.hdr.type == VIRTIO_GPU_CMD_RESOURCE_UNMAP_BLOB &&
		    length >= sizeof(struct virtio_gpu_resource_unmap_blob) &&
		    out->type == VIRTIO_GPU_RESP_OK_NODATA) {
			mapping = render_find_mapping(renderer, command.resource_id);
			if (mapping == NULL)
				out->type = VIRTIO_GPU_RESP_ERR_INVALID_PARAMETER;
			else
				render_remove_mapping(renderer, mapping);
		}
	}
	*used = buf_to_iov(renderer->stage + GPU_RENDER_INPUT_SIZE, reply.length,
	    iov + readable, writable);
	return (0);
}

int
gpu_renderer_reset(struct gpu_renderer *renderer)
{
	struct gpu_render_message message = { .operation = GPU_RENDER_RESET };
	struct gpu_render_reply reply;
	int received;

	render_clear_mappings(renderer);
	if (render_exchange(renderer, &message, &reply, &received) != 0)
		return (-1);
	if (received != -1) {
		close(received);
		render_disconnect(renderer);
		errno = EPROTO;
		return (-1);
	}
	return (0);
}
