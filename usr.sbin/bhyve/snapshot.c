/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * Copyright (c) 2016 Flavius Anton
 * Copyright (c) 2016 Mihai Tiganus
 * Copyright (c) 2016-2019 Mihai Carabas
 * Copyright (c) 2017-2019 Darius Mihai
 * Copyright (c) 2017-2019 Elena Mihailescu
 * Copyright (c) 2018-2019 Sergiu Weisz
 * All rights reserved.
 * The bhyve-snapshot feature was developed under sponsorships
 * from Matthew Grooms.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions
 * are met:
 * 1. Redistributions of source code must retain the above copyright
 *    notice, this list of conditions and the following disclaimer.
 * 2. Redistributions in binary form must reproduce the above copyright
 *    notice, this list of conditions and the following disclaimer in the
 *    documentation and/or other materials provided with the distribution.
 *
 * THIS SOFTWARE IS PROVIDED BY NETAPP, INC ``AS IS'' AND
 * ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
 * ARE DISCLAIMED.  IN NO EVENT SHALL NETAPP, INC OR CONTRIBUTORS BE LIABLE
 * FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
 * DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS
 * OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
 * HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
 * LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY
 * OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF
 * SUCH DAMAGE.
 */

#include <sys/types.h>
#ifndef WITHOUT_CAPSICUM
#include <sys/capsicum.h>
#endif
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/un.h>

#ifndef WITHOUT_CAPSICUM
#include <capsicum_helpers.h>
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <err.h>
#include <errno.h>
#include <fcntl.h>
#include <libgen.h>
#include <signal.h>
#include <unistd.h>
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <pthread_np.h>
#include <sysexits.h>
#include <stdbool.h>
#include <sys/ioctl.h>

#include <machine/vmm.h>
#include <machine/vmm_dev.h>
#include <machine/vmm_snapshot.h>
#include <vmmapi.h>

#include "bhyverun.h"
#include "acpi.h"
#include "config.h"
#ifdef __amd64__
#include "amd64/atkbdc.h"
#endif
#include "debug.h"
#include "ipc.h"
#include "mem.h"
#include "pci_emul.h"
#include "snapshot.h"
#include "snapshot_precopy.h"
#include "tpm_device.h"

#include <libxo/xo.h>
#include <ucl.h>

struct spinner_info {
	const size_t *crtval;
	const size_t maxval;
	const size_t total;
};

extern int guest_ncpus;

static struct winsize winsize;
static sig_t old_winch_handler;

#define	KB		(1024UL)
#define	MB		(1024UL * KB)
#define	GB		(1024UL * MB)

#define	PROG_BUF_SZ	(8192)

#define	SNAPSHOT_BUFFER_SIZE (40 * MB)

#define	JSON_KERNEL_ARR_KEY		"kern_structs"
#define	JSON_DEV_ARR_KEY		"devices"
#define	JSON_BASIC_METADATA_KEY 	"basic metadata"
#define	JSON_SNAPSHOT_REQ_KEY		"device"
#define	JSON_SIZE_KEY			"size"
#define	JSON_FILE_OFFSET_KEY		"file_offset"
#define	JSON_TAP_MAC_OFFSET_KEY		"tap_mac_offset"

#define	JSON_NCPUS_KEY			"ncpus"
#define	JSON_VMNAME_KEY 		"vmname"
#define	JSON_MEMSIZE_KEY		"memsize"
#define	JSON_MEMFLAGS_KEY		"memflags"

#define min(a,b)		\
({				\
 __typeof__ (a) _a = (a);	\
 __typeof__ (b) _b = (b); 	\
 _a < _b ? _a : _b;       	\
 })

static const struct vm_snapshot_kern_info snapshot_kern_structs[] = {
	{ "vhpet",	STRUCT_VHPET	},
	{ "vm",		STRUCT_VM	},
	{ "vioapic",	STRUCT_VIOAPIC	},
	{ "vlapic",	STRUCT_VLAPIC	},
	{ "vmcx",	STRUCT_VMCX	},
	{ "vatpit",	STRUCT_VATPIT	},
	{ "vatpic",	STRUCT_VATPIC	},
	{ "vpmtmr",	STRUCT_VPMTMR	},
	{ "vrtc",	STRUCT_VRTC	},
};

static cpuset_t vcpus_active, vcpus_suspended;
static pthread_mutex_t vcpu_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t vcpus_idle = PTHREAD_COND_INITIALIZER;
static pthread_cond_t vcpus_can_run = PTHREAD_COND_INITIALIZER;
static bool checkpoint_active;
/* Only the serialized IPC thread accesses the most recent RAM seed. */
static struct stat precopy_stat;
static enum { SEED_NONE, SEED_READY, SEED_TRACKED } precopy_state;

/*
 * TODO: Harden this function and all of its callers since 'base_str' is a user
 * provided string.
 */
static char *
strcat_extension(const char *base_str, const char *ext)
{
	char *res;
	size_t base_len, ext_len;

	base_len = strnlen(base_str, NAME_MAX);
	ext_len = strnlen(ext, NAME_MAX);

	if (base_len + ext_len > NAME_MAX) {
		EPRINTLN("Filename exceeds maximum length.");
		return (NULL);
	}

	res = malloc(base_len + ext_len + 1);
	if (res == NULL) {
		EPRINTLN("Failed to allocate memory: %s", strerror(errno));
		return (NULL);
	}

	memcpy(res, base_str, base_len);
	memcpy(res + base_len, ext, ext_len);
	res[base_len + ext_len] = 0;

	return (res);
}

void
destroy_restore_state(struct restore_state *rstate)
{
	if (rstate == NULL) {
		EPRINTLN("Attempting to destroy NULL restore struct.");
		return;
	}

	if (rstate->kdata_map != MAP_FAILED)
		munmap(rstate->kdata_map, rstate->kdata_len);

	if (rstate->kdata_fd > 0)
		close(rstate->kdata_fd);
	if (rstate->vmmem_fd > 0)
		close(rstate->vmmem_fd);

	if (rstate->meta_root_obj != NULL)
		ucl_object_unref(rstate->meta_root_obj);
	if (rstate->meta_parser != NULL)
		ucl_parser_free(rstate->meta_parser);
}

static int
load_vmmem_file(const char *filename, struct restore_state *rstate)
{
	struct stat sb;
	int err;

	rstate->vmmem_fd = open(filename, O_RDONLY);
	if (rstate->vmmem_fd < 0) {
		perror("Failed to open restore file");
		return (-1);
	}

	err = fstat(rstate->vmmem_fd, &sb);
	if (err < 0) {
		perror("Failed to stat restore file");
		goto err_load_vmmem;
	}

	if (sb.st_size == 0) {
		fprintf(stderr, "Restore file is empty.\n");
		goto err_load_vmmem;
	}

	rstate->vmmem_len = sb.st_size;

	return (0);

err_load_vmmem:
	if (rstate->vmmem_fd > 0)
		close(rstate->vmmem_fd);
	return (-1);
}

static int
load_kdata_file(const char *filename, struct restore_state *rstate)
{
	struct stat sb;
	int err;

	rstate->kdata_fd = open(filename, O_RDONLY);
	if (rstate->kdata_fd < 0) {
		perror("Failed to open kernel data file");
		return (-1);
	}

	err = fstat(rstate->kdata_fd, &sb);
	if (err < 0) {
		perror("Failed to stat kernel data file");
		goto err_load_kdata;
	}

	if (sb.st_size == 0) {
		fprintf(stderr, "Kernel data file is empty.\n");
		goto err_load_kdata;
	}

	rstate->kdata_len = sb.st_size;
	rstate->kdata_map = mmap(NULL, rstate->kdata_len, PROT_READ,
				 MAP_SHARED, rstate->kdata_fd, 0);
	if (rstate->kdata_map == MAP_FAILED) {
		perror("Failed to map restore file");
		goto err_load_kdata;
	}

	return (0);

err_load_kdata:
	if (rstate->kdata_fd > 0)
		close(rstate->kdata_fd);
	return (-1);
}

static int
load_metadata_file(const char *filename, struct restore_state *rstate)
{
	ucl_object_t *obj;
	struct ucl_parser *parser;
	int err;

	parser = ucl_parser_new(UCL_PARSER_DEFAULT);
	if (parser == NULL) {
		fprintf(stderr, "Failed to initialize UCL parser.\n");
		err = -1;
		goto err_load_metadata;
	}

	err = ucl_parser_add_file(parser, filename);
	if (err == 0) {
		fprintf(stderr, "Failed to parse metadata file: '%s'\n",
			filename);
		err = -1;
		goto err_load_metadata;
	}

	obj = ucl_parser_get_object(parser);
	if (obj == NULL) {
		fprintf(stderr, "Failed to parse object.\n");
		err = -1;
		goto err_load_metadata;
	}

	rstate->meta_parser = parser;
	rstate->meta_root_obj = (ucl_object_t *)obj;

	return (0);

err_load_metadata:
	if (parser != NULL)
		ucl_parser_free(parser);
	return (err);
}

int
load_restore_file(const char *filename, struct restore_state *rstate)
{
	int err = 0;
	char *kdata_filename = NULL, *meta_filename = NULL;

	assert(filename != NULL);
	assert(rstate != NULL);

	memset(rstate, 0, sizeof(*rstate));
	rstate->kdata_map = MAP_FAILED;

	err = load_vmmem_file(filename, rstate);
	if (err != 0) {
		fprintf(stderr, "Failed to load guest RAM file.\n");
		goto err_restore;
	}

	kdata_filename = strcat_extension(filename, ".kern");
	if (kdata_filename == NULL) {
		fprintf(stderr, "Failed to construct kernel data filename.\n");
		goto err_restore;
	}

	err = load_kdata_file(kdata_filename, rstate);
	if (err != 0) {
		fprintf(stderr, "Failed to load guest kernel data file.\n");
		goto err_restore;
	}

	meta_filename = strcat_extension(filename, ".meta");
	if (meta_filename == NULL) {
		fprintf(stderr, "Failed to construct kernel metadata filename.\n");
		goto err_restore;
	}

	err = load_metadata_file(meta_filename, rstate);
	if (err != 0) {
		fprintf(stderr, "Failed to load guest metadata file.\n");
		goto err_restore;
	}

	return (0);

err_restore:
	destroy_restore_state(rstate);
	if (kdata_filename != NULL)
		free(kdata_filename);
	if (meta_filename != NULL)
		free(meta_filename);
	return (-1);
}

#define JSON_GET_INT_OR_RETURN(key, obj, result_ptr, ret)			\
do {										\
	const ucl_object_t *obj__;						\
	obj__ = ucl_object_lookup(obj, key);					\
	if (obj__ == NULL) {							\
		fprintf(stderr, "Missing key: '%s'", key);			\
		return (ret);							\
	}									\
	if (!ucl_object_toint_safe(obj__, result_ptr)) {			\
		fprintf(stderr, "Cannot convert '%s' value to int.", key);	\
		return (ret);							\
	}									\
} while(0)

#define JSON_GET_STRING_OR_RETURN(key, obj, result_ptr, ret)			\
do {										\
	const ucl_object_t *obj__;						\
	obj__ = ucl_object_lookup(obj, key);					\
	if (obj__ == NULL) {							\
		fprintf(stderr, "Missing key: '%s'", key);			\
		return (ret);							\
	}									\
	if (!ucl_object_tostring_safe(obj__, result_ptr)) {			\
		fprintf(stderr, "Cannot convert '%s' value to string.", key);	\
		return (ret);							\
	}									\
} while(0)

static void *
lookup_check_dev(const char *dev_name, struct restore_state *rstate,
		 const ucl_object_t *obj, size_t *data_size)
{
	const char *snapshot_req;
	int64_t size, file_offset;

	snapshot_req = NULL;
	JSON_GET_STRING_OR_RETURN(JSON_SNAPSHOT_REQ_KEY, obj,
				  &snapshot_req, NULL);
	assert(snapshot_req != NULL);
	if (!strcmp(snapshot_req, dev_name)) {
		JSON_GET_INT_OR_RETURN(JSON_SIZE_KEY, obj,
				       &size, NULL);
		JSON_GET_INT_OR_RETURN(JSON_FILE_OFFSET_KEY, obj,
				       &file_offset, NULL);
		if (size < 0 || file_offset < 0 ||
		    (uint64_t)file_offset > rstate->kdata_len ||
		    (uint64_t)size > rstate->kdata_len - file_offset)
			return (NULL);

		*data_size = (size_t)size;
		return ((uint8_t *)rstate->kdata_map + file_offset);
	}

	return (NULL);
}

static void *
lookup_dev(const char *dev_name, const char *key, struct restore_state *rstate,
    size_t *data_size, const ucl_object_t **record)
{
	const ucl_object_t *devs = NULL, *obj = NULL;
	ucl_object_iter_t it = NULL;
	void *ret;

	devs = ucl_object_lookup(rstate->meta_root_obj, key);
	if (devs == NULL) {
		fprintf(stderr, "Failed to find '%s' object.\n",
			JSON_DEV_ARR_KEY);
		return (NULL);
	}

	if (ucl_object_type(devs) != UCL_ARRAY) {
		fprintf(stderr, "Object '%s' is not an array.\n",
			JSON_DEV_ARR_KEY);
		return (NULL);
	}

	while ((obj = ucl_object_iterate(devs, &it, true)) != NULL) {
		ret = lookup_check_dev(dev_name, rstate, obj, data_size);
		if (ret != NULL) {
			if (record != NULL)
				*record = obj;
			return (ret);
		}
	}

	return (NULL);
}

static const ucl_object_t *
lookup_basic_metadata_object(struct restore_state *rstate)
{
	const ucl_object_t *basic_meta_obj = NULL;

	basic_meta_obj = ucl_object_lookup(rstate->meta_root_obj,
					   JSON_BASIC_METADATA_KEY);
	if (basic_meta_obj == NULL) {
		fprintf(stderr, "Failed to find '%s' object.\n",
			JSON_BASIC_METADATA_KEY);
		return (NULL);
	}

	if (ucl_object_type(basic_meta_obj) != UCL_OBJECT) {
		fprintf(stderr, "Object '%s' is not a JSON object.\n",
		JSON_BASIC_METADATA_KEY);
		return (NULL);
	}

	return (basic_meta_obj);
}

const char *
lookup_vmname(struct restore_state *rstate)
{
	const char *vmname;
	const ucl_object_t *obj;

	obj = lookup_basic_metadata_object(rstate);
	if (obj == NULL)
		return (NULL);

	JSON_GET_STRING_OR_RETURN(JSON_VMNAME_KEY, obj, &vmname, NULL);
	return (vmname);
}

int
lookup_memflags(struct restore_state *rstate)
{
	int64_t memflags;
	const ucl_object_t *obj;

	obj = lookup_basic_metadata_object(rstate);
	if (obj == NULL)
		return (0);

	JSON_GET_INT_OR_RETURN(JSON_MEMFLAGS_KEY, obj, &memflags, 0);

	return ((int)memflags);
}

size_t
lookup_memsize(struct restore_state *rstate)
{
	int64_t memsize;
	const ucl_object_t *obj;

	obj = lookup_basic_metadata_object(rstate);
	if (obj == NULL)
		return (0);

	JSON_GET_INT_OR_RETURN(JSON_MEMSIZE_KEY, obj, &memsize, 0);
	if (memsize < 0)
		memsize = 0;

	return ((size_t)memsize);
}


int
lookup_guest_ncpus(struct restore_state *rstate)
{
	int64_t ncpus;
	const ucl_object_t *obj;

	obj = lookup_basic_metadata_object(rstate);
	if (obj == NULL)
		return (0);

	JSON_GET_INT_OR_RETURN(JSON_NCPUS_KEY, obj, &ncpus, 0);
	return ((int)ncpus);
}

static void
winch_handler(int signal __unused)
{
#ifdef TIOCGWINSZ
	ioctl(STDOUT_FILENO, TIOCGWINSZ, &winsize);
#endif /* TIOCGWINSZ */
}

static int
print_progress(size_t crtval, const size_t maxval)
{
	size_t rc;
	double crtval_gb, maxval_gb;
	size_t i, win_width, prog_start, prog_done, prog_end;
	int mval_len;

	static char prog_buf[PROG_BUF_SZ];
	static const size_t len = sizeof(prog_buf);

	static size_t div;
	static const char *div_str;

	static char wip_bar[] = { '/', '-', '\\', '|' };
	static int wip_idx = 0;

	if (maxval == 0) {
		printf("[0B / 0B]\r\n");
		return (0);
	}

	if (crtval > maxval)
		crtval = maxval;

	if (maxval > 10 * GB) {
		div = GB;
		div_str = "GiB";
	} else if (maxval > 10 * MB) {
		div = MB;
		div_str = "MiB";
	} else {
		div = KB;
		div_str = "KiB";
	}

	crtval_gb = (double) crtval / div;
	maxval_gb = (double) maxval / div;

	rc = snprintf(prog_buf, len, "%.03lf", maxval_gb);
	if (rc == len) {
		fprintf(stderr, "Maxval too big\n");
		return (-1);
	}
	mval_len = rc;

	rc = snprintf(prog_buf, len, "\r[%*.03lf%s / %.03lf%s] |",
		mval_len, crtval_gb, div_str, maxval_gb, div_str);

	if (rc == len) {
		fprintf(stderr, "Buffer too small to print progress\n");
		return (-1);
	}

	win_width = min(winsize.ws_col, len);
	if (win_width < 3)
		return (0);
	prog_start = rc;

	if (prog_start < (win_width - 2)) {
		prog_end = win_width - prog_start - 2;
		prog_done = prog_end * (crtval_gb / maxval_gb);

		for (i = prog_start; i < prog_start + prog_done; i++)
			prog_buf[i] = '#';

		if (crtval != maxval) {
			prog_buf[i] = wip_bar[wip_idx];
			wip_idx = (wip_idx + 1) % sizeof(wip_bar);
			i++;
		} else {
			prog_buf[i++] = '#';
		}

		for (; i < win_width - 2; i++)
			prog_buf[i] = '_';

		prog_buf[win_width - 2] = '|';
	}

	prog_buf[win_width - 1] = '\0';
	write(STDOUT_FILENO, prog_buf, win_width);

	return (0);
}

static void *
snapshot_spinner_cb(void *arg)
{
	int rc;
	size_t crtval, maxval, total;
	struct spinner_info *si;
	struct timespec ts;

	si = arg;
	if (si == NULL)
		pthread_exit(NULL);

	ts.tv_sec = 0;
	ts.tv_nsec = 50 * 1000 * 1000; /* 50 ms sleep time */

	do {
		crtval = *si->crtval;
		maxval = si->maxval;
		total = si->total;

		rc = print_progress(crtval, total);
		if (rc < 0) {
			fprintf(stderr, "Failed to parse progress\n");
			break;
		}

		nanosleep(&ts, NULL);
	} while (crtval < maxval);

	pthread_exit(NULL);
	return NULL;
}

/* Each worker owns alternating, disjoint chunks and uses positional reads. */
struct restore_work {
	struct vmctx *ctx;
	uint8_t *dst, *buf;
	const uint8_t *holes;
	size_t len, offset;
	uint64_t gpa;
	int fd, error;
	bool bulk;
	struct restore_bulk stats;
};

static bool
vm_restore_reclaim(void *arg, uint64_t gpa, size_t len)
{
	struct restore_work *work = arg;
	size_t discarded;

	/* Rehearsal writes each range of a fresh anonymous mapping once. */
	if (work->ctx == NULL)
		return (true);
	return (vm_reclaim_memory(work->ctx, gpa, len, &discarded, NULL) == 0 &&
	    discarded == len);
}

/*
 * Only submit complete pages from the worker's private buffer. A failed
 * transfer can leave some pages changed. The caller copies the full run
 * again, and this worker uses the mapped path for the rest of the region.
 */
static bool
vm_restore_store(void *arg, uint64_t gpa, const void *src, size_t len)
{
	struct restore_work *work = arg;

#ifdef __amd64__
	if (work->stats.fallback == 0 && (gpa | len) % PAGE_SIZE == 0 &&
	    vm_restore_ram(work->ctx, gpa, src, len) == 0) {
		work->stats.copied += len;
		return (true);
	}
#else
	(void)gpa;
	(void)src;
#endif
	work->stats.fallback += len;
	return (false);
}

static void *
vm_restore_worker(void *arg)
{
	struct restore_work *work = arg;
	size_t off, len, got;
	ssize_t n;

	for (off = 0; off < work->len; off += 2 * SNAPSHOT_CHUNK) {
		len = min(work->len - off, SNAPSHOT_CHUNK);
		if (len == SNAPSHOT_CHUNK && work->holes != NULL &&
		    work->holes[off / SNAPSHOT_CHUNK] != 0 &&
		    vm_restore_reclaim(work, work->gpa + off, len))
			continue;
		got = 0;
		while (got < len) {
			n = pread(work->fd, work->buf + got, len - got,
			    work->offset + off + got);
			if (n < 0 && errno == EINTR)
				continue;
			if (n <= 0) {
				work->error = n == 0 ? EIO : errno;
				return (NULL);
			}
			got += n;
		}
		snapshot_restore_chunk(work->dst + off, work->buf, len,
		    work->gpa + off, vm_restore_reclaim,
		    work->bulk ? vm_restore_store : NULL, work);
	}
	return (NULL);
}

static int
vm_restore_part(struct vmctx *ctx, int fd, size_t offset, uint64_t gpa,
    void *dst, size_t len, uint8_t *buf, struct restore_bulk *bulk)
{
	uint8_t *holes = snapshot_holes(fd, offset, len, SNAPSHOT_CHUNK);
	struct restore_work first = {
		.ctx = ctx, .fd = fd, .offset = offset, .gpa = gpa,
		.dst = dst, .len = len, .buf = buf, .holes = holes,
	    .bulk = bulk != NULL && ctx != NULL
	};
	struct restore_work second = first;
	struct stat st;
	pthread_t thread;
	bool started;

	second.offset += SNAPSHOT_CHUNK;
	second.gpa += SNAPSHOT_CHUNK;
	second.dst += SNAPSHOT_CHUNK;
	second.len -= SNAPSHOT_CHUNK;
	second.buf += SNAPSHOT_CHUNK;
	if (holes != NULL)
		second.holes++;
	started = pthread_create(&thread, NULL, vm_restore_worker, &second) == 0;
	vm_restore_worker(&first);
	if (started) {
		if (pthread_join(thread, NULL) != 0)
			errx(EX_SOFTWARE, "Could not join RAM restore worker");
	} else if (first.error == 0)
		vm_restore_worker(&second);
	if (bulk != NULL) {
		bulk->copied += first.stats.copied + second.stats.copied;
		bulk->fallback += first.stats.fallback + second.stats.fallback;
	}
	if (holes != NULL) {
		if (fstat(fd, &st) != 0 || st.st_size < (off_t)(offset + len))
			first.error = EIO;
		free(holes);
	}
	if (first.error != 0 || second.error != 0) {
		errno = first.error != 0 ? first.error : second.error;
		perror("Failed to restore guest RAM");
		return (-1);
	}
	return (0);
}

/*
 * Rehearse the packed image using the same bounded restore workers, with
 * no device state, VM name, guest mappings or network announcements.
 * The zero-filled scratch area includes two chunks after the image.
 */
int
restore_seed(int fd, size_t len, uint8_t *scratch)
{
	struct restore_work work = {
		.fd = fd, .dst = scratch, .len = len, .buf = scratch + len
	};

	if (len > SNAPSHOT_CHUNK)
		return (vm_restore_part(NULL, fd, 0, 0, scratch, len, work.buf,
		    NULL));
	vm_restore_worker(&work);
	if (work.error != 0) {
		errno = work.error;
		return (-1);
	}
	return (0);
}

static int
vm_snapshot_mem_part(struct vmctx *ctx, const int snapfd, const size_t foff,
    uint64_t gpa, void *src, const size_t len, const size_t totalmem,
    const bool op_wr, struct restore_bulk *bulk)
{
	uint8_t *scratch;
	int error, rc;
	size_t part_done, todo, rem;
	ssize_t done;
	bool show_progress;
	pthread_t spinner_th;
	struct spinner_info si = {
		.crtval = &part_done,
		.maxval = foff + len,
		.total = totalmem,
	};

	if (lseek(snapfd, foff, SEEK_SET) < 0) {
		perror("Failed to change file offset");
		return (-1);
	}

	show_progress = false;
	if (isatty(STDIN_FILENO) && (winsize.ws_col != 0))
		show_progress = true;

	/*
	 * Direct reads into cold guest mappings can trigger repeated
	 * filesystem fault retries. Use two bounded buffers on large
	 * unwired restores. Keep the direct path for progress reporting,
	 * short regions, wired memory and allocation failure.
	 */
	if (!op_wr && !show_progress && len >= 2 * SNAPSHOT_CHUNK &&
	    (vm_get_memflags(ctx) & VM_MEM_F_WIRED) == 0) {
		scratch = malloc(2 * SNAPSHOT_CHUNK);
		if (scratch != NULL) {
			error = vm_restore_part(ctx, snapfd, foff, gpa, src,
			    len, scratch, bulk);
			free(scratch);
			return (error);
		}
	}

	if (bulk != NULL)
		bulk->fallback += len;
	part_done = foff;
	rem = len;
	error = 0;

	if (show_progress) {
		rc = pthread_create(&spinner_th, 0, snapshot_spinner_cb, &si);
		if (rc) {
			perror("Unable to create spinner thread");
			show_progress = false;
		}
	}

	while (rem > 0) {
		if (show_progress)
			todo = min(SNAPSHOT_CHUNK, rem);
		else
			todo = rem;

		if (op_wr)
			done = write(snapfd, src, todo);
		else
			done = read(snapfd, src, todo);
		if (done <= 0) {
			if (done == 0)
				errno = EIO;
			if (op_wr)
				perror("Failed to write to file");
			else
				perror("Failed to read from file");
			error = -1;
			break;
		}

		src = (uint8_t *)src + done;
		part_done += done;
		rem -= done;
	}

	if (show_progress) {
		if (error != 0)
			pthread_cancel(spinner_th);
		rc = pthread_join(spinner_th, NULL);
		if (rc)
			perror("Unable to end spinner thread");
	}

	return (error);
}

static size_t
vm_snapshot_mem(struct vmctx *ctx, int snapfd, size_t memsz, const bool op_wr,
    struct restore_bulk *bulk)
{
	int ret;
	size_t lowmem, highmem, totalmem;
	char *baseaddr;

	ret = vm_get_guestmem_from_ctx(ctx, &baseaddr, &lowmem, &highmem);
	if (ret) {
		fprintf(stderr, "%s: unable to retrieve guest memory size\r\n",
			__func__);
		return (0);
	}
	totalmem = lowmem + highmem;

	if ((op_wr == false) && (totalmem != memsz)) {
		fprintf(stderr, "%s: mem size mismatch: %ld vs %ld\r\n",
			__func__, totalmem, memsz);
		return (0);
	}

	winsize.ws_col = 80;
#ifdef TIOCGWINSZ
	ioctl(STDOUT_FILENO, TIOCGWINSZ, &winsize);
#endif /* TIOCGWINSZ */
	old_winch_handler = signal(SIGWINCH, winch_handler);

	ret = vm_snapshot_mem_part(ctx, snapfd, 0, 0, baseaddr, lowmem,
	    totalmem, op_wr, bulk);
	if (ret) {
		fprintf(stderr, "%s: Could not %s lowmem\r\n",
			__func__, op_wr ? "write" : "read");
		totalmem = 0;
		goto done;
	}

	if (highmem == 0)
		goto done;

	ret = vm_snapshot_mem_part(ctx, snapfd, lowmem, vm_get_highmem_base(ctx),
	    baseaddr + vm_get_highmem_base(ctx), highmem, totalmem, op_wr,
	    bulk);
	if (ret) {
		fprintf(stderr, "%s: Could not %s highmem\r\n",
		        __func__, op_wr ? "write" : "read");
		totalmem = 0;
		goto done;
	}

done:
	printf("\r\n");
	signal(SIGWINCH, old_winch_handler);

	return (totalmem);
}

/*
 * The normal device serializer needs guest RAM, including the virtqueues.
 * Inspect only the saved address while all devices are still paused.
 * An absent or unusable hint leaves the normal resume path unchanged.
 */
static void
vm_announce_taps(struct restore_state *rstate)
{
	const ucl_object_t *obj, *hint;
	struct pci_devinst *pi;
	const uint8_t *data;
	int64_t offset;
	size_t size;

	pi = NULL;
	while ((pi = pci_next(pi)) != NULL) {
		if (strcmp(pi->pi_d->pe_emu, "virtio-net") != 0)
			continue;
		data = lookup_dev(pi->pi_name, JSON_DEV_ARR_KEY, rstate, &size,
		    &obj);
		if (data == NULL)
			continue;
		hint = ucl_object_lookup(obj, JSON_TAP_MAC_OFFSET_KEY);
		if (hint == NULL || ucl_object_type(hint) != UCL_INT ||
		    !ucl_object_toint_safe(hint, &offset) || offset <= 0 ||
		    (uint64_t)offset >= size)
			continue;
		pci_vtnet_early_announce(pi, data + offset, size - offset);
	}
}

int
restore_vm_mem(struct vmctx *ctx, struct restore_state *rstate,
    struct restore_bulk *bulk)
{
	size_t restored;

	if (get_config_bool_default("migration.early_announce", false) &&
	    lookup_memsize(rstate) == rstate->vmmem_len)
		vm_announce_taps(rstate);

	restored = vm_snapshot_mem(ctx, rstate->vmmem_fd, rstate->vmmem_len,
	    false, bulk);

	if (restored != rstate->vmmem_len)
		return (-1);

	return (0);
}

int
vm_restore_kern_structs(struct vmctx *ctx, struct restore_state *rstate)
{
	for (unsigned i = 0; i < nitems(snapshot_kern_structs); i++) {
		const struct vm_snapshot_kern_info *info;
		struct vm_snapshot_meta *meta;
		void *data;
		size_t size;

		info = &snapshot_kern_structs[i];
		data = lookup_dev(info->struct_name, JSON_KERNEL_ARR_KEY, rstate,
		    &size, NULL);
		if (data == NULL)
			errx(EX_DATAERR, "Cannot find kern struct %s",
			    info->struct_name);

		if (size == 0)
			errx(EX_DATAERR, "data with zero size for %s",
			    info->struct_name);

		meta = &(struct vm_snapshot_meta) {
			.dev_name = info->struct_name,
			.dev_req  = info->req,

			.buffer.buf_start = data,
			.buffer.buf_size = size,

			.buffer.buf = data,
			.buffer.buf_rem = size,

			.op = VM_SNAPSHOT_RESTORE,
		};

		if (vm_snapshot_req(ctx, meta))
			err(EX_DATAERR, "Failed to restore %s",
			    info->struct_name);
		/* Older modules can silently ignore pending VM-entry events. */
		if (info->req == STRUCT_VMCX && meta->buffer.buf_rem != 0)
			errx(EX_DATAERR, "VMM did not consume the full vCPU "
			    "checkpoint. Check the loaded vmm.ko version");
	}
	return (0);
}

static int
vm_restore_device(struct restore_state *rstate, vm_snapshot_dev_cb func,
    const char *name, void *data)
{
	void *dev_ptr;
	size_t dev_size;
	int ret;
	struct vm_snapshot_meta *meta;

	dev_ptr = lookup_dev(name, JSON_DEV_ARR_KEY, rstate, &dev_size, NULL);

	if (dev_ptr == NULL) {
		EPRINTLN("Failed to lookup dev: %s", name);
		return (EINVAL);
	}

	if (dev_size == 0) {
		EPRINTLN("Restore device size is 0: %s", name);
		return (EINVAL);
	}

	meta = &(struct vm_snapshot_meta) {
		.dev_name = name,
		.dev_data = data,

		.buffer.buf_start = dev_ptr,
		.buffer.buf_size = dev_size,

		.buffer.buf = dev_ptr,
		.buffer.buf_rem = dev_size,

		.op = VM_SNAPSHOT_RESTORE,
	};

	ret = func(meta);
	if (ret != 0) {
		EPRINTLN("Failed to restore dev: %s %d", name, ret);
		return (ret);
	}

	return (0);
}

int
vm_restore_devices(struct restore_state *rstate)
{
	int ret;
	struct pci_devinst *pdi = NULL;

	pci_restore_prepare();

	while ((pdi = pci_next(pdi)) != NULL) {
		ret = vm_restore_device(rstate, pci_snapshot, pdi->pi_name, pdi);
		if (ret)
			return (ret);
	}

#ifdef __amd64__
	ret = vm_restore_device(rstate, atkbdc_snapshot, "atkbdc", NULL);
#else
	ret = 0;
#endif
	return (ret);
}

int
vm_pause_devices(void)
{
	int ret;
	struct pci_devinst *pdi = NULL;

	while ((pdi = pci_next(pdi)) != NULL) {
		ret = pci_pause(pdi);
		if (ret) {
			EPRINTLN("Cannot pause dev %s: %d", pdi->pi_name, ret);
			return (ret);
		}
	}

	return (0);
}

int
vm_resume_devices(void)
{
	int ret;
	struct pci_devinst *pdi = NULL;

	while ((pdi = pci_next(pdi)) != NULL) {
		ret = pci_resume(pdi);
		if (ret) {
			EPRINTLN("Cannot resume '%s': %d", pdi->pi_name, ret);
			return (ret);
		}
	}

	return (0);
}

static int
vm_save_kern_struct(struct vmctx *ctx, int data_fd, xo_handle_t *xop,
    const char *array_key, struct vm_snapshot_meta *meta, off_t *offset)
{
	int ret;
	size_t data_size;
	ssize_t write_cnt;

	ret = vm_snapshot_req(ctx, meta);
	if (ret != 0) {
		fprintf(stderr, "%s: Failed to snapshot struct %s\r\n",
			__func__, meta->dev_name);
		ret = -1;
		goto done;
	}

	data_size = vm_get_snapshot_size(meta);

	/* XXX-MJ no handling for short writes. */
	write_cnt = write(data_fd, meta->buffer.buf_start, data_size);
	if (write_cnt < 0 || (size_t)write_cnt != data_size) {
		perror("Failed to write all snapshotted data.");
		ret = -1;
		goto done;
	}

	/* Write metadata. */
	xo_open_instance_h(xop, array_key);
	xo_emit_h(xop, "{:" JSON_SNAPSHOT_REQ_KEY "/%s}\n",
	    meta->dev_name);
	xo_emit_h(xop, "{:" JSON_SIZE_KEY "/%lu}\n", data_size);
	xo_emit_h(xop, "{:" JSON_FILE_OFFSET_KEY "/%lu}\n", *offset);
	xo_close_instance_h(xop, JSON_KERNEL_ARR_KEY);

	*offset += data_size;

done:
	return (ret);
}

/*
 * Save buffers start zeroed and serializers append to a contiguous prefix.
 * A failed save aborts the loop, so only the previous successful record
 * needs clearing before the next serializer sees the buffer.
 */
static void
vm_reset_snapshot_buffer(struct vm_snapshot_meta *meta)
{
	struct vm_snapshot_buffer *buffer;

	buffer = &meta->buffer;
	memset(buffer->buf_start, 0, vm_get_snapshot_size(meta));
	buffer->buf = buffer->buf_start;
	buffer->buf_rem = buffer->buf_size;
}

static int
vm_save_kern_structs(struct vmctx *ctx, int data_fd, xo_handle_t *xop)
{
	int ret, error;
	size_t buf_size, i;
	off_t offset;
	uint8_t *buffer;
	struct vm_snapshot_meta *meta;

	error = 0;
	offset = 0;
	buf_size = SNAPSHOT_BUFFER_SIZE;

	buffer = calloc(1, buf_size);
	if (buffer == NULL) {
		error = ENOMEM;
		perror("Failed to allocate memory for snapshot buffer");
		goto err_vm_snapshot_kern_data;
	}

	meta = &(struct vm_snapshot_meta) {
		.buffer.buf_start = buffer,
		.buffer.buf_size = buf_size,
		.buffer.buf_rem = buf_size,

		.op = VM_SNAPSHOT_SAVE,
	};

	xo_open_list_h(xop, JSON_KERNEL_ARR_KEY);
	for (i = 0; i < nitems(snapshot_kern_structs); i++) {
		meta->dev_name = snapshot_kern_structs[i].struct_name;
		meta->dev_req  = snapshot_kern_structs[i].req;

		vm_reset_snapshot_buffer(meta);

		ret = vm_save_kern_struct(ctx, data_fd, xop,
		    JSON_KERNEL_ARR_KEY, meta, &offset);
		if (ret != 0) {
			error = -1;
			goto err_vm_snapshot_kern_data;
		}
	}
	xo_close_list_h(xop, JSON_KERNEL_ARR_KEY);

err_vm_snapshot_kern_data:
	if (buffer != NULL)
		free(buffer);
	return (error);
}

static int
vm_snapshot_basic_metadata(struct vmctx *ctx, xo_handle_t *xop, size_t memsz)
{

	xo_open_container_h(xop, JSON_BASIC_METADATA_KEY);
	xo_emit_h(xop, "{:" JSON_NCPUS_KEY "/%ld}\n", guest_ncpus);
	xo_emit_h(xop, "{:" JSON_VMNAME_KEY "/%s}\n", vm_get_name(ctx));
	xo_emit_h(xop, "{:" JSON_MEMSIZE_KEY "/%lu}\n", memsz);
	xo_emit_h(xop, "{:" JSON_MEMFLAGS_KEY "/%d}\n", vm_get_memflags(ctx));
	xo_close_container_h(xop, JSON_BASIC_METADATA_KEY);

	return (0);
}

static int
vm_snapshot_dev_write_data(int data_fd, xo_handle_t *xop, const char *array_key,
    struct vm_snapshot_meta *meta, off_t *offset, size_t mac_offset)
{
	ssize_t ret;
	size_t data_size;

	data_size = vm_get_snapshot_size(meta);

	/* XXX-MJ no handling for short writes. */
	ret = write(data_fd, meta->buffer.buf_start, data_size);
	if (ret < 0 || (size_t)ret != data_size) {
		perror("Failed to write all snapshotted data.");
		return (-1);
	}

	/* Write metadata. */
	xo_open_instance_h(xop, array_key);
	xo_emit_h(xop, "{:" JSON_SNAPSHOT_REQ_KEY "/%s}\n", meta->dev_name);
	xo_emit_h(xop, "{:" JSON_SIZE_KEY "/%lu}\n", data_size);
	xo_emit_h(xop, "{:" JSON_FILE_OFFSET_KEY "/%lu}\n", *offset);
	if (mac_offset != 0)
		xo_emit_h(xop, "{:" JSON_TAP_MAC_OFFSET_KEY "/%lu}\n",
		    mac_offset);
	xo_close_instance_h(xop, array_key);

	*offset += data_size;

	return (0);
}

static int
vm_snapshot_device(vm_snapshot_dev_cb func, const char *dev_name,
    void *devdata, int data_fd, xo_handle_t *xop,
    struct vm_snapshot_meta *meta, off_t *offset, bool migrating)
{
	size_t mac_offset;
	int ret;

	vm_reset_snapshot_buffer(meta);
	meta->dev_name = dev_name;
	meta->dev_data = devdata;

	ret = func(meta);
	if (ret != 0) {
		EPRINTLN("Failed to snapshot %s; ret=%d", dev_name, ret);
		return (ret);
	}

	mac_offset = migrating && func == pci_snapshot ?
	    pci_vtnet_saved_mac_offset(devdata) : 0;
	if (mac_offset != 0 &&
	    get_config_bool_default("migration.preserve_rx", false)) {
		ret = pci_vtnet_save_rx(meta);
		if (ret != 0)
			return (ret);
	}
	ret = vm_snapshot_dev_write_data(data_fd, xop, JSON_DEV_ARR_KEY, meta,
	    offset, mac_offset);
	if (ret != 0)
		return (ret);

	return (0);
}

static bool
vm_can_snapshot_devices(bool migrating)
{
	const char *name;
	struct pci_devinst *pdi;

	pdi = NULL;
	while ((pdi = pci_next(pdi)) != NULL) {
		if (!pci_can_snapshot(pdi)) {
			EPRINTLN("%s does not support checkpointing",
			    pdi->pi_name);
			return (false);
		}
		/* A serializer alone does not quiesce asynchronous DMA. */
		name = pdi->pi_d->pe_emu;
		if (migrating && strcmp(name, "hostbridge") != 0 &&
		    strcmp(name, "amd_hostbridge") != 0 &&
		    strcmp(name, "lpc") != 0 &&
		    strcmp(name, "virtio-rnd") != 0 &&
		    (pdi->pi_d->pe_pause == NULL ||
		    pdi->pi_d->pe_resume == NULL)) {
			EPRINTLN("%s cannot be quiesced for migration",
			    pdi->pi_name);
			return (false);
		}
	}

	if (!tpm_can_snapshot()) {
		EPRINTLN("tpm does not support checkpointing");
		return (false);
	}

	return (true);
}

static int
vm_snapshot_devices(int data_fd, xo_handle_t *xop, bool migrating)
{
	int ret;
	off_t offset;
	void *buffer;
	size_t buf_size;
	struct vm_snapshot_meta *meta;
	struct pci_devinst *pdi;

	buf_size = SNAPSHOT_BUFFER_SIZE;

	offset = lseek(data_fd, 0, SEEK_CUR);
	if (offset < 0) {
		perror("Failed to get data file current offset.");
		return (-1);
	}

	buffer = calloc(1, buf_size);
	if (buffer == NULL) {
		perror("Failed to allocate memory for snapshot buffer");
		ret = ENOMEM;
		goto snapshot_err;
	}

	meta = &(struct vm_snapshot_meta) {
		.buffer.buf_start = buffer,
		.buffer.buf_size = buf_size,
		.buffer.buf_rem = buf_size,

		.op = VM_SNAPSHOT_SAVE,
	};

	xo_open_list_h(xop, JSON_DEV_ARR_KEY);

	/* Save PCI devices */
	pdi = NULL;
	while ((pdi = pci_next(pdi)) != NULL) {
		ret = vm_snapshot_device(pci_snapshot, pdi->pi_name, pdi,
		    data_fd, xop, meta, &offset, migrating);
		if (ret != 0)
			goto snapshot_err;
	}

#ifdef __amd64__
	ret = vm_snapshot_device(atkbdc_snapshot, "atkbdc", NULL,
	    data_fd, xop, meta, &offset, false);
#else
	ret = 0;
#endif

	xo_close_list_h(xop, JSON_DEV_ARR_KEY);

snapshot_err:
	if (buffer != NULL)
		free(buffer);
	return (ret);
}

/*
 * A suspended vCPU can still enter VM_RUN and poll for debug exits.
 * Park the new threads at registration while the restore ioctls replace
 * interrupt and CPU state. IPC is still disabled during this interval.
 */
void
checkpoint_restore_hold(bool hold)
{
	pthread_mutex_lock(&vcpu_lock);
	assert(checkpoint_active != hold);
	checkpoint_active = hold;
	if (!hold)
		pthread_cond_broadcast(&vcpus_can_run);
	pthread_mutex_unlock(&vcpu_lock);
}

void
checkpoint_cpu_add(int vcpu)
{

	pthread_mutex_lock(&vcpu_lock);
	CPU_SET(vcpu, &vcpus_active);

	if (checkpoint_active) {
		CPU_SET(vcpu, &vcpus_suspended);
		while (checkpoint_active)
			pthread_cond_wait(&vcpus_can_run, &vcpu_lock);
		CPU_CLR(vcpu, &vcpus_suspended);
	}
	pthread_mutex_unlock(&vcpu_lock);
}

/*
 * When a vCPU is suspended for any reason, it calls
 * checkpoint_cpu_suspend().  This records that the vCPU is idle.
 * Before returning from suspension, checkpoint_cpu_resume() is
 * called.  In suspend we note that the vCPU is idle.  In resume we
 * pause the vCPU thread until the checkpoint is complete.  The reason
 * for the two-step process is that vCPUs might already be stopped in
 * the debug server when a checkpoint is requested.  This approach
 * allows us to account for and handle those vCPUs.
 */
void
checkpoint_cpu_suspend(int vcpu)
{

	pthread_mutex_lock(&vcpu_lock);
	CPU_SET(vcpu, &vcpus_suspended);
	if (checkpoint_active && CPU_CMP(&vcpus_active, &vcpus_suspended) == 0)
		pthread_cond_signal(&vcpus_idle);
	pthread_mutex_unlock(&vcpu_lock);
}

void
checkpoint_cpu_resume(int vcpu)
{

	pthread_mutex_lock(&vcpu_lock);
	while (checkpoint_active)
		pthread_cond_wait(&vcpus_can_run, &vcpu_lock);
	CPU_CLR(vcpu, &vcpus_suspended);
	pthread_mutex_unlock(&vcpu_lock);
}

static int
vm_vcpu_pause(struct vmctx *ctx)
{
	int error;

	pthread_mutex_lock(&vcpu_lock);
	checkpoint_active = true;
	if (vm_suspend_all_cpus(ctx) != 0) {
		error = errno;
		checkpoint_active = false;
		pthread_mutex_unlock(&vcpu_lock);
		return (error);
	}
	while (CPU_CMP(&vcpus_active, &vcpus_suspended) != 0)
		pthread_cond_wait(&vcpus_idle, &vcpu_lock);
	pthread_mutex_unlock(&vcpu_lock);
	return (0);
}

static void
vm_vcpu_resume(struct vmctx *ctx)
{

	pthread_mutex_lock(&vcpu_lock);
	checkpoint_active = false;
	pthread_mutex_unlock(&vcpu_lock);
	vm_resume_all_cpus(ctx);
	pthread_cond_broadcast(&vcpus_can_run);
}

static int
vm_probe_dirty(struct vmctx *ctx)
{
	struct vm_ram_dirty req = { .operation = VM_RAM_DIRTY_PROBE };

	if (vm_ram_dirty(ctx, &req) != 0)
		return (errno);
	return (0);
}

static int
vm_reset_dirty(struct vmctx *ctx, uint64_t gpa, size_t len)
{
	struct vm_ram_dirty req = { .operation = VM_RAM_DIRTY_RESET };

	while (len != 0) {
		req.gpa = gpa;
		req.len = MIN(len, VM_RAM_DIRTY_MAX);
		if (vm_ram_dirty(ctx, &req) != 0)
			return (errno);
		gpa += req.len;
		len -= req.len;
	}
	return (0);
}

static int
vm_query_dirty(void *arg, uint64_t gpa, size_t len, uint8_t *bits)
{
	struct vm_ram_dirty req = {
		.operation = VM_RAM_DIRTY_QUERY,
		.gpa = gpa,
	};

	if (len > VM_RAM_DIRTY_MAX)
		return (EINVAL);
	req.len = len;
	if (vm_ram_dirty(arg, &req) != 0)
		return (errno);
	memcpy(bits, req.bitmap, howmany(len / PAGE_SIZE, NBBY));
	return (0);
}

/* Consume the seed only after matching the original file identity. */
static int
vm_open_seed(int fddir, const char *file, int *fdp)
{
	struct stat st;
	int error, fd;

	if (precopy_state == SEED_NONE)
		return (ENOENT);
	fd = openat(fddir, file, O_RDWR | O_NOFOLLOW | O_NONBLOCK);
	if (fd == -1)
		return (errno);
	if (fstat(fd, &st) != 0)
		error = errno;
	else if (st.st_dev != precopy_stat.st_dev ||
	    st.st_ino != precopy_stat.st_ino ||
	    st.st_gen != precopy_stat.st_gen ||
	    st.st_size != precopy_stat.st_size)
		error = ESTALE;
	else {
		precopy_state = SEED_NONE;
		*fdp = fd;
		return (0);
	}
	close(fd);
	return (error);
}

static int
vm_copy_ram(struct vmctx *ctx, int fd, bool final, size_t *memsz,
    size_t *written)
{
	char *base, *high;
	size_t lowlen, highlen;
	int error;

	error = vm_get_guestmem_from_ctx(ctx, &base, &lowlen, &highlen);
	if (error != 0)
		return (error);
	high = highlen == 0 ? NULL : base + vm_get_highmem_base(ctx);
	error = snapshot_precopy(fd, base, lowlen, high, highlen, final,
	    written);
	if (error == 0)
		*memsz = lowlen + highlen;
	return (error);
}

static int
vm_checkpoint(struct vmctx *ctx, int fddir, const char *checkpoint_file,
    bool stop_vm, bool delta, size_t *written)
{
	int fd_checkpoint = -1, kdata_fd = -1, fd_meta, flags;
	int ret = 0;
	int error = 0;
	size_t memsz;
	xo_handle_t *xop = NULL;
	char *meta_filename = NULL;
	char *kdata_filename = NULL;
	FILE *meta_file = NULL;
	bool vcpus_paused = false;

	/* Reject unsupported devices before creating files or touching RAM. */
	if (!vm_can_snapshot_devices(delta))
		return (ENOTSUP);

	/* Never update an unrelated file supplied as a delta target. */
	if (delta) {
		error = vm_open_seed(fddir, checkpoint_file, &fd_checkpoint);
		if (error != 0)
			return (error);
	}

	kdata_filename = strcat_extension(checkpoint_file, ".kern");
	if (kdata_filename == NULL) {
		error = ENOMEM;
		goto done;
	}

	flags = O_WRONLY | O_CREAT | (delta ? O_EXCL : O_TRUNC);
	kdata_fd = openat(fddir, kdata_filename, flags, 0600);
	if (kdata_fd < 0) {
		perror("Failed to open kernel data snapshot file.");
		error = -1;
		goto done;
	}

	if (!delta)
		fd_checkpoint = openat(fddir, checkpoint_file,
		    O_RDWR | O_CREAT | O_TRUNC, 0600);

	if (fd_checkpoint < 0) {
		perror("Failed to create checkpoint file");
		error = -1;
		goto done;
	}

	meta_filename = strcat_extension(checkpoint_file, ".meta");
	if (meta_filename == NULL) {
		error = errno;
		fprintf(stderr, "Failed to construct vm metadata filename.\n");
		goto done;
	}

	fd_meta = openat(fddir, meta_filename, flags, 0600);
	if (fd_meta == -1) {
		error = errno;
		perror("Failed to open vm metadata snapshot file.");
		goto done;
	}
	meta_file = fdopen(fd_meta, "w");
	if (meta_file == NULL) {
		error = errno;
		perror("Failed to open vm metadata snapshot file.");
		close(fd_meta);
		goto done;
	}

	xop = xo_create_to_file(meta_file, XO_STYLE_JSON, XOF_PRETTY);
	if (xop == NULL) {
		error = errno;
		perror("Failed to get libxo handle on metadata file.");
		goto done;
	}

	error = vm_vcpu_pause(ctx);
	if (error != 0)
		goto done;
	vcpus_paused = true;

	ret = vm_pause_devices();
	if (ret != 0) {
		fprintf(stderr, "Could not pause devices\r\n");
		error = ret;
		goto done;
	}

	if (delta) {
		error = vm_copy_ram(ctx, fd_checkpoint, true, &memsz, written);
		if (error != 0)
			goto done;
	} else
		memsz = vm_snapshot_mem(ctx, fd_checkpoint, 0, true, NULL);
	if (memsz == 0) {
		perror("Could not write guest memory to file");
		error = -1;
		goto done;
	}

	ret = vm_snapshot_basic_metadata(ctx, xop, memsz);
	if (ret != 0) {
		fprintf(stderr, "Failed to snapshot vm basic metadata.\n");
		error = -1;
		goto done;
	}

	ret = vm_save_kern_structs(ctx, kdata_fd, xop);
	if (ret != 0) {
		fprintf(stderr, "Failed to snapshot vm kernel data.\n");
		error = -1;
		goto done;
	}

	ret = vm_snapshot_devices(kdata_fd, xop, delta);
	if (ret != 0) {
		fprintf(stderr, "Failed to snapshot device state.\n");
		error = -1;
		goto done;
	}

	if (xo_finish_h(xop) < 0 || ferror(meta_file)) {
		fprintf(stderr, "Failed to write metadata file.\n");
		error = -1;
		goto done;
	}

	xo_destroy(xop);
	xop = NULL;

	if (delta && (fflush(meta_file) != 0 || fsync(fd_meta) != 0 ||
	    fsync(kdata_fd) != 0)) {
		error = errno;
		goto done;
	}

	ret = fclose(meta_file);
	meta_file = NULL;
	if (ret != 0) {
		perror("Failed to close metadata file");
		error = -1;
		goto done;
	}

	ret = close(kdata_fd);
	kdata_fd = -1;
	if (ret != 0) {
		perror("Failed to close kernel data snapshot file");
		error = -1;
		goto done;
	}

	ret = close(fd_checkpoint);
	fd_checkpoint = -1;
	if (ret != 0) {
		perror("Failed to close checkpoint file");
		error = -1;
		goto done;
	}

	if (stop_vm)
		goto out;

done:
	if (vcpus_paused) {
		ret = vm_resume_devices();
		if (ret != 0)
			fprintf(stderr, "Could not resume devices\r\n");
		vm_vcpu_resume(ctx);
	}
out:
	if (fd_checkpoint >= 0)
		close(fd_checkpoint);
	if (meta_filename != NULL)
		free(meta_filename);
	if (kdata_filename != NULL)
		free(kdata_filename);
	if (xop != NULL)
		xo_destroy(xop);
	if (meta_file != NULL)
		fclose(meta_file);
	if (kdata_fd >= 0)
		close(kdata_fd);
	return (error < 0 ? EIO : error);
}

/* A live seed has no device or kernel sidecars and cannot be restored. */
static int
vm_create_seed(struct vmctx *ctx, int fddir, const char *file, bool track,
    size_t *written)
{
	size_t memsz;
	int error, fd;

	error = track ? vm_probe_dirty(ctx) : 0;
	if (error != 0)
		return (error);
	fd = openat(fddir, file, O_WRONLY | O_CREAT | O_EXCL, 0600);
	if (fd == -1)
		return (errno);
	precopy_state = SEED_NONE;
	if (track) {
		/* Start sampling before the first (possibly torn) RAM read. */
		error = vm_reset_dirty(ctx, 0, vm_get_lowmem_size(ctx));
		if (error == 0)
			error = vm_reset_dirty(ctx, vm_get_highmem_base(ctx),
			    vm_get_highmem_size(ctx));
	}
	if (error == 0)
		error = vm_copy_ram(ctx, fd, false, &memsz, written);
	if (error == 0 && fstat(fd, &precopy_stat) == -1)
		error = errno;
	if (close(fd) == -1 && error == 0)
		error = errno;
	if (error == 0)
		precopy_state = track ? SEED_TRACKED : SEED_READY;
	return (error);
}

static int
vm_refresh_seed(struct vmctx *ctx, int fddir, const char *file,
    size_t *candidates, size_t *written)
{
	char *base, *high;
	size_t lowlen, highlen;
	uint64_t highbase;
	int error, fd;

	if (precopy_state != SEED_TRACKED)
		return (ENOENT);
	error = vm_open_seed(fddir, file, &fd);
	if (error != 0)
		return (error);
	error = vm_get_guestmem_from_ctx(ctx, &base, &lowlen, &highlen);
	if (error == 0) {
		highbase = vm_get_highmem_base(ctx);
		high = highlen == 0 ? NULL : base + highbase;
		error = snapshot_precopy_refresh(fd, base, lowlen, high,
		    highlen, highbase, vm_query_dirty, ctx, candidates, written);
	}
	if (close(fd) == -1 && error == 0)
		error = errno;
	if (error == 0)
		precopy_state = SEED_READY;
	return (error);
}

static nvlist_t *
vm_do_precopy(struct vmctx *ctx, const nvlist_t *nvl)
{
	const char *cmd, *file;
	nvlist_t *reply;
	size_t candidates, written;
	int error, fddir;
	bool refresh;

	reply = nvlist_create(0);
	cmd = nvlist_get_string(nvl, "cmd");
	refresh = strcmp(cmd, "precopy_refresh") == 0;
	if (!vm_can_snapshot_devices(true))
		error = ENOTSUP;
	else if (!nvlist_exists_string(nvl, "filename") ||
	    !nvlist_exists_descriptor(nvl, "fddir"))
		error = EINVAL;
	else {
		fddir = nvlist_get_descriptor(nvl, "fddir");
		file = nvlist_get_string(nvl, "filename");
		if (refresh)
			error = vm_refresh_seed(ctx, fddir, file, &candidates,
			    &written);
		else
			error = vm_create_seed(ctx, fddir, file,
			    strcmp(cmd, "precopy_track") == 0, &written);
	}
	if (error != 0)
		nvlist_add_string(reply, "error", strerror(error));
	else {
		nvlist_add_number(reply, "written", written);
		if (refresh)
			nvlist_add_number(reply, "candidates", candidates);
	}
	return (reply);
}
IPC_COMMAND(precopy, vm_do_precopy);
IPC_COMMAND(precopy_track, vm_do_precopy);
IPC_COMMAND(precopy_refresh, vm_do_precopy);

static nvlist_t *
vm_check_snapshot(struct vmctx *ctx, const nvlist_t *nvl)
{
	const char *cmd;
	nvlist_t *reply;
	int error;

	reply = nvlist_create(0);
	cmd = nvlist_get_string(nvl, "cmd");
	if (!vm_can_snapshot_devices(true))
		nvlist_add_string(reply, "error",
		    "device cannot be checkpointed (see bhyve log)");
	else if (strcmp(cmd, "check_precopy_track") == 0) {
		error = vm_probe_dirty(ctx);
		if (error != 0)
			nvlist_add_stringf(reply, "error",
			    "RAM dirty tracking: %s", strerror(error));
	}
	return (reply);
}
IPC_COMMAND(check_snapshot, vm_check_snapshot);
IPC_COMMAND(check_precopy_track, vm_check_snapshot);

static nvlist_t *
vm_do_checkpoint(struct vmctx *ctx, const nvlist_t *nvl)
{
	int error;
	nvlist_t *reply;
	size_t written;
	bool delta, suspend = false;

	reply = nvlist_create(0);
	delta = strcmp(nvlist_get_string(nvl, "cmd"), "suspend_delta") == 0;
	if (!nvlist_exists_string(nvl, "filename") ||
	    !nvlist_exists_bool(nvl, "suspend") ||
	    !nvlist_exists_descriptor(nvl, "fddir"))
		error = EINVAL;
	else {
		suspend = delta || nvlist_get_bool(nvl, "suspend");
		error = vm_checkpoint(ctx,
		    nvlist_get_descriptor(nvl, "fddir"),
		    nvlist_get_string(nvl, "filename"),
		    suspend, delta, &written);
	}
	if (error != 0)
		nvlist_add_string(reply, "error", strerror(error));
	else if (suspend) {
		if (delta)
			nvlist_add_number(reply, "written", written);
		nvlist_add_string(reply, "status", "suspended");
	}

	return (reply);
}
IPC_COMMAND(checkpoint, vm_do_checkpoint);
IPC_COMMAND(suspend_delta, vm_do_checkpoint);

void
vm_snapshot_buf_err(const char *bufname, const enum vm_snapshot_op op)
{
	const char *__op;

	if (op == VM_SNAPSHOT_SAVE)
		__op = "save";
	else if (op == VM_SNAPSHOT_RESTORE)
		__op = "restore";
	else
		__op = "unknown";

	fprintf(stderr, "%s: snapshot-%s failed for %s\r\n",
		__func__, __op, bufname);
}

int
vm_snapshot_buf(void *data, size_t data_size, struct vm_snapshot_meta *meta)
{
	struct vm_snapshot_buffer *buffer;
	int op;

	buffer = &meta->buffer;
	op = meta->op;

	if (buffer->buf_rem < data_size) {
		fprintf(stderr, "%s: buffer too small\r\n", __func__);
		return (E2BIG);
	}

	if (op == VM_SNAPSHOT_SAVE)
		memcpy(buffer->buf, data, data_size);
	else if (op == VM_SNAPSHOT_RESTORE)
		memcpy(data, buffer->buf, data_size);
	else
		return (EINVAL);

	buffer->buf += data_size;
	buffer->buf_rem -= data_size;

	return (0);
}

size_t
vm_get_snapshot_size(struct vm_snapshot_meta *meta)
{
	size_t length;
	struct vm_snapshot_buffer *buffer;

	buffer = &meta->buffer;

	if (buffer->buf_size < buffer->buf_rem) {
		fprintf(stderr, "%s: Invalid buffer: size = %zu, rem = %zu\r\n",
			__func__, buffer->buf_size, buffer->buf_rem);
		length = 0;
	} else {
		length = buffer->buf_size - buffer->buf_rem;
	}

	return (length);
}

int
vm_snapshot_guest2host_addr(struct vmctx *ctx, void **addrp, size_t len,
    bool restore_null, struct vm_snapshot_meta *meta)
{
	int ret;
	vm_paddr_t gaddr;

	if (meta->op == VM_SNAPSHOT_SAVE) {
		gaddr = paddr_host2guest(ctx, *addrp);
		if (gaddr == (vm_paddr_t) -1) {
			if (!restore_null ||
			    (restore_null && (*addrp != NULL))) {
				ret = EFAULT;
				goto done;
			}
		}

		SNAPSHOT_VAR_OR_LEAVE(gaddr, meta, ret, done);
	} else if (meta->op == VM_SNAPSHOT_RESTORE) {
		SNAPSHOT_VAR_OR_LEAVE(gaddr, meta, ret, done);
		if (gaddr == (vm_paddr_t) -1) {
			if (!restore_null) {
				ret = EFAULT;
				goto done;
			}
		}

		*addrp = paddr_guest2host(ctx, gaddr, len);
	} else {
		ret = EINVAL;
	}

done:
	return (ret);
}

int
vm_snapshot_buf_cmp(void *data, size_t data_size, struct vm_snapshot_meta *meta)
{
	struct vm_snapshot_buffer *buffer;
	int op;
	int ret;

	buffer = &meta->buffer;
	op = meta->op;

	if (buffer->buf_rem < data_size) {
		fprintf(stderr, "%s: buffer too small\r\n", __func__);
		ret = E2BIG;
		goto done;
	}

	if (op == VM_SNAPSHOT_SAVE) {
		ret = 0;
		memcpy(buffer->buf, data, data_size);
	} else if (op == VM_SNAPSHOT_RESTORE) {
		ret = memcmp(data, buffer->buf, data_size);
	} else {
		ret = EINVAL;
		goto done;
	}

	buffer->buf += data_size;
	buffer->buf_rem -= data_size;

done:
	return (ret);
}
