/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Local LE bonds and controller encryption on the native SMP fixed CID.
 */
#include <sys/param.h>
#include <sys/endian.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define L2CAP_SOCKET_CHECKED
#include <bluetooth.h>

#include <openssl/crypto.h>

#include "smp.h"
#include "bond.h"

struct bond_record {
	uint8_t magic[8];
	uint8_t local[7], remote[7];
	uint8_t authenticated;
	uint8_t ltk[16];	/* HCI wire byte order */
	uint8_t irk[16];	/* SMP wire byte order; zero if not distributed */
};

#define BOND_V1_SIZE offsetof(struct bond_record, irk)

struct pairing_io {
	int fd;
	unsigned int timeout;
};

static int64_t
milliseconds(void)
{
	struct timespec ts;

	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		return (-1);
	return ((int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000);
}

static int
wait_fd(int fd, short events, int64_t deadline)
{
	struct pollfd pfd = { .fd = fd, .events = events };
	int64_t now;
	int n;

	while ((now = milliseconds()) >= 0 && now < deadline) {
		n = poll(&pfd, 1, (int)MIN(deadline - now, INT_MAX));
		if (n < 0 && errno == EINTR)
			continue;
		if (n < 0)
			return (-1);
		if (n == 0)
			break;
		if ((pfd.revents & events) != 0)
			return (0);
		errno = ENOTCONN;
		return (-1);
	}
	errno = ETIMEDOUT;
	return (-1);
}

static int
smp_send(void *arg, const uint8_t *data, size_t len)
{
	struct pairing_io *io = arg;
	int64_t deadline = milliseconds() + io->timeout * 1000;
	ssize_t n;

	if (wait_fd(io->fd, POLLOUT, deadline) != 0)
		return (-1);
	n = send(io->fd, data, len, MSG_NOSIGNAL);
	if (n != (ssize_t)len) {
		if (n >= 0)
			errno = EIO;
		return (-1);
	}
	return (0);
}

static ssize_t
smp_receive(void *arg, uint8_t *data, size_t len)
{
	struct pairing_io *io = arg;
	struct iovec iov = { data, len };
	struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1 };
	int64_t deadline = milliseconds() + io->timeout * 1000;
	ssize_t n;

	if (wait_fd(io->fd, POLLIN, deadline) != 0)
		return (-1);
	n = recvmsg(io->fd, &msg, 0);
	if (n == 0 || (n > 0 && (msg.msg_flags & MSG_TRUNC) != 0)) {
		errno = n == 0 ? ENOTCONN : EMSGSIZE;
		return (-1);
	}
	return (n);
}

static bool
confirm_number(void *arg __unused, uint32_t number)
{
	char answer[16];

	if (!isatty(STDIN_FILENO))
		return (false);
	fprintf(stderr, "Does the Bluetooth device show %06u? [y/N] ", number);
	fflush(stderr);
	if (wait_fd(STDIN_FILENO, POLLIN, milliseconds() + 30000) != 0)
		return (false);
	return (fgets(answer, sizeof(answer), stdin) != NULL &&
	    (strcmp(answer, "y\n") == 0 || strcmp(answer, "Y\n") == 0));
}

static int
connect_smp(const struct sockaddr_l2cap *remote, const bdaddr_t *local,
    unsigned int timeout)
{
	struct sockaddr_l2cap peer = *remote;
	struct sockaddr_l2cap src = { .l2cap_len = sizeof(src),
	    .l2cap_family = AF_BLUETOOTH, .l2cap_bdaddr = *local };
	int fd, error;
	socklen_t len = sizeof(error);

	peer.l2cap_cid = NG_L2CAP_SMP_CID;
	fd = socket(PF_BLUETOOTH, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK,
	    BLUETOOTH_PROTO_L2CAP);
	if (fd < 0)
		return (-1);
	if (bind(fd, (struct sockaddr *)&src, sizeof(src)) != 0)
		goto fail;
	if (connect(fd, (struct sockaddr *)&peer, sizeof(peer)) != 0) {
		if (errno != EINPROGRESS ||
		    wait_fd(fd, POLLOUT, milliseconds() + timeout * 1000) != 0 ||
		    getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &len) != 0)
			goto fail;
		if (error != 0) {
			errno = error;
			goto fail;
		}
	}
	return (fd);
fail:
	error = errno;
	close(fd);
	errno = error;
	return (-1);
}

static int
connection_handle(int hci, const struct sockaddr_l2cap *remote, uint16_t *handle)
{
	ng_hci_node_con_ep connections[64];
	struct ng_btsocket_hci_raw_con_list list = {
	    .num_connections = nitems(connections), .connections = connections };
	int found = 0;
	uint8_t type = remote->l2cap_bdaddr_type == BDADDR_LE_PUBLIC ?
	    NG_HCI_LINK_LE_PUBLIC : NG_HCI_LINK_LE_RANDOM;

	if (ioctl(hci, SIOC_HCI_RAW_NODE_GET_CON_LIST, &list) != 0)
		return (-1);
	if (list.num_connections > nitems(connections)) {
		errno = EOVERFLOW;
		return (-1);
	}
	for (unsigned int i = 0; i < list.num_connections; i++) {
		const ng_hci_node_con_ep *con = &connections[i];
		if (con->link_type != type || bacmp(&con->bdaddr, &remote->l2cap_bdaddr) != 0 ||
		    con->state != NG_HCI_CON_OPEN || con->role != NG_HCI_ROLE_MASTER)
			continue;
		if (con->encryption_mode != NG_HCI_ENCRYPTION_MODE_NONE) {
			errno = EBUSY;
			return (-1);
		}
		*handle = con->con_handle;
		found++;
	}
	if (found != 1 || *handle > 0x0eff) {
		errno = found == 0 ? ENOTCONN : EBUSY;
		return (-1);
	}
	return (0);
}

static int
start_encryption(int hci, const struct sockaddr_l2cap *remote,
    const uint8_t ltk[16], unsigned int timeout, uint16_t *acl_handle)
{
	struct ng_btsocket_hci_raw_filter filter = {0};
	ng_hci_le_start_encryption_cp command = {0};
	uint16_t handle, opcode = NG_HCI_OPCODE(NG_HCI_OGF_LE, NG_HCI_OCF_LE_START_ENCRYPTION);
	uint8_t event[258];
	int64_t deadline;
	ssize_t n;
	bool accepted = false;

	if (connection_handle(hci, remote, &handle) != 0)
		return (-1);
	bit_set(filter.packet_mask, NG_HCI_EVENT_PKT - 1);
	bit_set(filter.event_mask, NG_HCI_EVENT_COMMAND_STATUS - 1);
	bit_set(filter.event_mask, NG_HCI_EVENT_DISCON_COMPL - 1);
	bit_set(filter.event_mask, NG_HCI_EVENT_ENCRYPTION_CHANGE - 1);
	bit_set(filter.event_mask, NG_HCI_EVENT_ENCRYPTION_CHANGE_V2 - 1);
	bit_set(filter.event_mask, NG_HCI_EVENT_ENCRYPTION_CHANGE_V3 - 1);
	if (setsockopt(hci, SOL_HCI_RAW, SO_HCI_RAW_FILTER, &filter, sizeof(filter)) != 0)
		return (-1);
	command.connection_handle = htole16(handle);
	memcpy(command.long_term_key, ltk, sizeof(command.long_term_key));
	int sent = bt_devsend(hci, opcode, &command, sizeof(command));
	OPENSSL_cleanse(&command, sizeof(command));
	if (sent != 0)
		return (-1);
	deadline = milliseconds() + timeout * 1000;
	while (wait_fd(hci, POLLIN, deadline) == 0) {
		n = read(hci, event, sizeof(event));
		if (n < 0 && errno == EINTR)
			continue;
		if (n < 3 || event[0] != NG_HCI_EVENT_PKT || n != 3 + event[2])
			continue;
		if (event[1] == NG_HCI_EVENT_COMMAND_STATUS && n == 7 &&
		    le16dec(event + 5) == opcode) {
			if (event[3] != 0) {
				errno = EACCES;
				return (-1);
			}
			accepted = true;
		} else if (event[1] == NG_HCI_EVENT_DISCON_COMPL && n == 7 &&
		    le16dec(event + 4) == handle) {
			errno = ENOTCONN;
			return (-1);
		} else if (accepted && n >= 7 && le16dec(event + 4) == handle &&
		    ((event[1] == NG_HCI_EVENT_ENCRYPTION_CHANGE && n == 7) ||
		    (event[1] == NG_HCI_EVENT_ENCRYPTION_CHANGE_V2 && n == 8) ||
		    (event[1] == NG_HCI_EVENT_ENCRYPTION_CHANGE_V3 && n == 11))) {
			if (event[3] != 0 || event[6] != 1 ||
			    (event[1] == NG_HCI_EVENT_ENCRYPTION_CHANGE_V3 && event[10] != 0)) {
				errno = EACCES;
				return (-1);
			}
			if (acl_handle != NULL)
				*acl_handle = handle;
			return (0);
		}
	}
	return (-1);
}

static int
bond_directory(void)
{
	struct stat st;
	int fd, error;

	if (geteuid() != 0) {
		errno = EPERM;
		return (-1);
	}
	if (mkdir("/var/db/bluetooth", 0755) != 0 && errno != EEXIST)
		return (-1);
	/* Both the parent and the bond store must be administrator-controlled. */
	fd = open("/var/db/bluetooth", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0)
		return (-1);
	if (fstat(fd, &st) != 0 || st.st_uid != 0 || (st.st_mode & 022) != 0) {
		close(fd);
		errno = EPERM;
		return (-1);
	}
	if (mkdirat(fd, "le-bonds", 0700) != 0 && errno != EEXIST) {
		error = errno;
		close(fd);
		errno = error;
		return (-1);
	}
	int dir = openat(fd, "le-bonds", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
	error = errno;
	close(fd);
	errno = error;
	if (dir < 0)
		return (-1);
	if (fstat(dir, &st) != 0 || st.st_uid != 0 || (st.st_mode & 077) != 0) {
		close(dir);
		errno = EPERM;
		return (-1);
	}
	return (dir);
}

static void
bond_name(char name[48], const struct bond_record *record)
{
	snprintf(name, 48, "%02x%02x%02x%02x%02x%02x-%u-%02x%02x%02x%02x%02x%02x",
	    record->local[1], record->local[2], record->local[3],
	    record->local[4], record->local[5], record->local[6],
	    record->remote[0], record->remote[1], record->remote[2],
	    record->remote[3], record->remote[4], record->remote[5], record->remote[6]);
}

static int
read_bond(int dir, const char *name, struct bond_record *record)
{
	struct bond_record stored = {0};
	struct stat st;
	char expected[48];
	int fd, error = 0;
	ssize_t n;

	fd = openat(dir, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
	if (fd < 0)
		return (-1);
	if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) ||
	    st.st_uid != 0 || (st.st_mode & 077) != 0 ||
	    (st.st_size != BOND_V1_SIZE && st.st_size != sizeof(stored)))
		error = EPERM;
	else {
		n = read(fd, &stored, sizeof(stored));
		bond_name(expected, &stored);
		if (n != st.st_size ||
		    (n == BOND_V1_SIZE ? memcmp(stored.magic, "FBLESC1", 8) != 0 :
		    memcmp(stored.magic, "FBLESC2", 8) != 0) ||
		    strcmp(expected, name) != 0 || stored.local[0] != 0 ||
		    !smp_identity_address_valid(stored.local) ||
		    !smp_identity_address_valid(stored.remote) || stored.authenticated > 1)
			error = EACCES;
		else
			*record = stored;
	}
	OPENSSL_cleanse(&stored, sizeof(stored));
	close(fd);
	errno = error;
	return (error == 0 ? 0 : -1);
}

static int
load_bond(int dir, const char *name, struct bond_record *record,
    bool allow_unauthenticated)
{
	struct bond_record saved = {0};
	int error;

	error = read_bond(dir, name, &saved) == 0 ? 0 : errno;
	if (error == 0 && (memcmp(saved.local, record->local, 7) != 0 ||
	    memcmp(saved.remote, record->remote, 7) != 0 ||
	    (!allow_unauthenticated && !saved.authenticated)))
		error = EACCES;
	if (error == 0)
		*record = saved;
	OPENSSL_cleanse(&saved, sizeof(saved));
	errno = error;
	return (error == 0 ? 0 : -1);
}

/*
 * Resolve only administrator-owned records for this controller. The hash
 * is a candidate identity lookup; subsequent link encryption with the
 * record's LTK still authenticates the selected peer.
 */
static int
find_private_bond(int dir, char name[48], struct bond_record *record,
    const uint8_t address[7])
{
	struct bond_record stored = {0};
	struct dirent *entry;
	DIR *entries;
	int fd, error = ENOENT;

	/* A separate open file description keeps directory offsets independent. */
	fd = openat(dir, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
	if (fd < 0)
		return (-1);
	entries = fdopendir(fd);
	if (entries == NULL) {
		error = errno;
		close(fd);
		errno = error;
		return (-1);
	}
	for (;;) {
		errno = 0;
		entry = readdir(entries);
		if (entry == NULL) {
			if (errno != 0)
				error = errno;
			break;
		}
		if (strlen(entry->d_name) != 27 || strncmp(entry->d_name, name, 13) != 0 ||
		    read_bond(dir, entry->d_name, &stored) != 0 ||
		    memcmp(stored.local, record->local, sizeof(stored.local)) != 0 ||
		    !smp_resolve_private(stored.irk, address))
			continue;
		if (error == 0) {
			error = EEXIST;
			break;
		}
		*record = stored;
		bond_name(name, record);
		error = 0;
	}
	OPENSSL_cleanse(&stored, sizeof(stored));
	closedir(entries);
	errno = error;
	return (error == 0 ? 0 : -1);
}

static int
save_bond(int dir, const char *name, const struct bond_record *record)
{
	char tmp[32];
	int fd, error = 0;
	bool published = false;

	snprintf(tmp, sizeof(tmp), ".bond-%08x%08x", arc4random(), arc4random());
	fd = openat(dir, tmp, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
	if (fd < 0)
		return (-1);
	if (write(fd, record, sizeof(*record)) != sizeof(*record) || fsync(fd) != 0)
		error = errno != 0 ? errno : EIO;
	if (close(fd) != 0 && error == 0)
		error = errno;
	/* Publishing by link preserves an existing bond on a failed re-pair. */
	if (error == 0) {
		if (linkat(dir, tmp, dir, name, 0) != 0)
			error = errno;
		else
			published = true;
	}
	unlinkat(dir, tmp, 0);
	if (published && fsync(dir) != 0) {
		error = errno;
		(void)unlinkat(dir, name, 0);
		(void)fsync(dir);
	}
	errno = error;
	return (error == 0 ? 0 : -1);
}

int
btgatt_audio_lock(const char *node)
{
	bdaddr_t adapter;
	char name[48];
	int dir, fd, error;

	if (!bt_devaddr(node, &adapter)) {
		errno = ENXIO;
		return (-1);
	}
	dir = bond_directory();
	if (dir < 0)
		return (-1);
	snprintf(name, sizeof(name), "audio-%02x%02x%02x%02x%02x%02x.lock",
	    adapter.b[0], adapter.b[1], adapter.b[2], adapter.b[3], adapter.b[4], adapter.b[5]);
	fd = openat(dir, name, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
	error = errno;
	close(dir);
	if (fd < 0) {
		errno = error;
		return (-1);
	}
	if (flock(fd, LOCK_EX | LOCK_NB) != 0) {
		error = errno;
		close(fd);
		errno = error;
		return (-1);
	}
	return (fd);
}

typedef int (*controller_request)(int, struct bt_devreq *, time_t);

static int
resolution_command(int fd, uint16_t ocf, void *data, size_t size,
    unsigned int timeout, controller_request request)
{
	uint8_t reply[256] = { 0xff };
	struct bt_devreq r = {
		.opcode = NG_HCI_OPCODE(NG_HCI_OGF_LE, ocf),
		.cparam = data, .clen = size, .rparam = reply, .rlen = sizeof(reply)
	};

	if (request(fd, &r, timeout) < 0)
		return (-1);
	if (r.rlen != 1) {
		errno = EPROTO;
		return (-1);
	}
	switch (reply[0]) {
	case 0:
		return (0);
	case 0x02:
		/* A controller reset already removed the volatile entry. */
		if (ocf == NG_HCI_OCF_LE_REMOVE_DEVICE_FROM_RESOLVING_LIST)
			return (0);
		errno = ENOENT;
		break;
	case 0x01: errno = EOPNOTSUPP; break;
	case 0x07: errno = ENOSPC; break;
	case 0x0c: errno = EBUSY; break;
	case 0x12: errno = EINVAL; break;
	default: errno = EIO; break;
	}
	return (-1);
}

/* Use the peer IRK from SMP in wire order. The local IRK is zero because
 * the host uses its public identity and did not distribute a local IRK. */
static int
controller_bond(int fd, int dir, const char *marker,
    const struct bond_record *record, bool add, unsigned int timeout,
    controller_request request)
{
	uint8_t params[39] = {0}, enable = 1;
	const uint16_t remove_peer = NG_HCI_OCF_LE_REMOVE_DEVICE_FROM_RESOLVING_LIST;
	int saved, tag, result;

	params[0] = record->remote[0];
	smp_reverse(params + 1, record->remote + 1, 6);
	if (!add) {
		if (resolution_command(fd, remove_peer, params, 7, timeout, request) != 0)
			return (-1);
		return (unlinkat(dir, marker, 0));
	}
	if (memcmp(record->irk, params + 7, 16) == 0) {
		errno = ENOATTR;
		return (-1);
	}
	/* Retain ownership across errors so forget never silently leaves
	 * a managed IRK in the controller. Never flush unrelated entries. */
	tag = openat(dir, marker, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC |
	    O_NOFOLLOW, 0600);
	if (tag < 0)
		return (-1);
	close(tag);
	memcpy(params + 7, record->irk, 16);
	result = resolution_command(fd, NG_HCI_OCF_LE_ADD_DEVICE_TO_RESOLVING_LIST,
	    params, sizeof(params), timeout, request);
	saved = errno;
	OPENSSL_cleanse(params + 7, 16);
	if (result != 0) {
		/* A definite controller rejection cannot have installed the key.
		 * On transport failure leave a record for explicit recovery. */
		if (saved == EBUSY || saved == ENOSPC || saved == EINVAL ||
		    saved == EOPNOTSUPP)
			(void)unlinkat(dir, marker, 0);
		errno = saved;
		return (-1);
	}
	if (resolution_command(fd, NG_HCI_OCF_LE_SET_ADDRESS_RESOLUTION_ENABLE,
	    &enable, sizeof(enable), timeout, request) == 0)
		return (0);
	saved = errno;
	if (resolution_command(fd, remove_peer, params, 7, timeout, request) == 0)
		(void)unlinkat(dir, marker, 0);
	errno = saved;
	return (-1);
}

int
btgatt_bond(const char *node, const struct sockaddr_l2cap *remote,
    const bdaddr_t *requested_local, enum bond_operation op, bool just_works,
    unsigned int timeout, uint16_t *acl_handle, char identity_name[48])
{
	struct bond_record record = { .magic = "FBLESC2" };
	struct smp_identity identity = {0};
	bdaddr_t local;
	struct pairing_io context;
	struct smp_transport io = { &context, smp_send, smp_receive, confirm_number };
	struct stat existing;
	char name[48], lock_name[56], marker[64];
	int hci = -1, dir = -1, fd = -1, lock = -1, result = -1, error;
	uint8_t reason, connected[7];
	bool private_address, peer_id = false;

	if (node == NULL || !bt_devaddr(node, &local) ||
	    (requested_local != NULL && bacmp(&local, requested_local) != 0)) {
		errno = EADDRNOTAVAIL;
		goto out;
	}
	if (remote->l2cap_bdaddr_type != BDADDR_LE_PUBLIC &&
	    remote->l2cap_bdaddr_type != BDADDR_LE_RANDOM) {
		errno = EOPNOTSUPP;
		goto out;
	}
	record.remote[0] = remote->l2cap_bdaddr_type == BDADDR_LE_RANDOM ? 1 : 0;
	smp_reverse(record.local + 1, local.b, 6);
	smp_reverse(record.remote + 1, remote->l2cap_bdaddr.b, 6);
	memcpy(connected, record.remote, sizeof(connected));
	private_address = connected[0] == 1 && (connected[1] & 0xc0) == 0x40;
	if (!private_address && !smp_identity_address_valid(connected)) {
		errno = EOPNOTSUPP;
		goto out;
	}
	bond_name(name, &record);
	dir = bond_directory();
	if (dir < 0)
		goto out;
	/* Pairing can discover an identity different from the current address.
	 * Serialize identity lookup and publication per adapter. */
	snprintf(lock_name, sizeof(lock_name), "%.12s.lock", name);
	lock = openat(dir, lock_name, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
	if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB) != 0)
		goto out;
	if (private_address) {
		if (find_private_bond(dir, name, &record, connected) == 0) {
			if (op == BOND_PAIR) {
				errno = EEXIST;
				goto out;
			}
		} else if (op != BOND_PAIR || errno != ENOENT) {
			goto out;
		}
	}
	snprintf(marker, sizeof(marker), "%s.controller", name);
	if (op == BOND_FORGET || op == BOND_CONTROLLER_REMOVE) {
		if (fstatat(dir, marker, &existing, AT_SYMLINK_NOFOLLOW) == 0) {
			if (op == BOND_CONTROLLER_REMOVE && !private_address &&
			    load_bond(dir, name, &record, just_works) != 0)
				goto out;
			if (op == BOND_CONTROLLER_REMOVE && !just_works &&
			    !record.authenticated) {
				errno = EACCES;
				goto out;
			}
			hci = bt_devopen(node);
			if (hci < 0 || controller_bond(hci, dir, marker, &record,
			    false, timeout, bt_devreq) != 0)
				goto out;
		} else if (op == BOND_CONTROLLER_REMOVE || errno != ENOENT)
			goto out;
		if (op == BOND_CONTROLLER_REMOVE) {
			result = 0;
			goto out;
		}
		result = unlinkat(dir, name, 0);
		if (result == 0)
			result = fsync(dir);
		goto out;
	}
	if (op == BOND_PAIR) {
		if (fstatat(dir, name, &existing, AT_SYMLINK_NOFOLLOW) == 0) {
			errno = EEXIST;
			goto out;
		}
		if (errno != ENOENT)
			goto out;
	} else {
		if (!private_address && load_bond(dir, name, &record, just_works) != 0)
			goto out;
		if (!just_works && !record.authenticated) {
			errno = EACCES;
			goto out;
		}
	}
	if (op == BOND_LOOKUP) {
		if (identity_name != NULL)
			strlcpy(identity_name, name, 48);
		result = 0;
		goto out;
	}
	hci = bt_devopen(node);
	if (hci < 0)
		goto out;
	if (op == BOND_CONTROLLER_ADD) {
		result = controller_bond(hci, dir, marker, &record, true,
		    timeout, bt_devreq);
		goto out;
	}
	fd = connect_smp(remote, &local, timeout);
	if (fd < 0)
		goto out;
	context = (struct pairing_io){ .fd = fd, .timeout = MAX(timeout, 30) };
	if (op == BOND_PAIR) {
		reason = smp_pair_initiator(&io, record.local, connected,
		    !just_works, record.ltk, &peer_id);
		if (reason != 0) {
			fprintf(stderr, "LE Secure Connections pairing failed (SMP 0x%02x)\n", reason);
			errno = EACCES;
			goto out;
		}
		record.authenticated = !just_works;
	}
	if (start_encryption(hci, remote, record.ltk, MAX(timeout, 30), acl_handle) != 0)
		goto out;
	if (op == BOND_PAIR) {
		if (peer_id) {
			reason = smp_receive_identity(&io, connected, &identity);
			if (reason != 0) {
				errno = EACCES;
				goto out;
			}
			memcpy(record.remote, identity.address, sizeof(record.remote));
			memcpy(record.irk, identity.irk, sizeof(record.irk));
		} else if (private_address) {
			errno = EOPNOTSUPP;
			goto out;
		}
		bond_name(name, &record);
		if (save_bond(dir, name, &record) != 0)
			goto out;
	}
	if (identity_name != NULL)
		strlcpy(identity_name, name, 48);
	result = fd;
	fd = -1;
out:
	error = errno;
	OPENSSL_cleanse(&record, sizeof(record));
	OPENSSL_cleanse(&identity, sizeof(identity));
	if (fd >= 0)
		close(fd);
	if (lock >= 0)
		close(lock);
	if (dir >= 0)
		close(dir);
	if (hci >= 0)
		bt_devclose(hci);
	errno = error;
	return (result);
}
