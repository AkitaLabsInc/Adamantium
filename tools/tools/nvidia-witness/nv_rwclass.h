/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * The 620.85.02 RM constructs twelve distinct global locks on the
 * module initialization thread. It nests 8 -> 11 during startup and
 * 8 -> 9 during shutdown. Give these persistent objects distinct, stable
 * WITNESS types. The allocator has no caller-supplied name. Never infer
 * type from acquisition order or store an address as a lock name.
 */
static uintptr_t nv_rm_initializer;
static u_int nv_rm_next_lock;

NvBool nv_classed_init_rm(nvidia_stack_t *);

NvBool
nv_classed_init_rm(nvidia_stack_t *sp)
{
	NvBool result;

	/* MOD_LOAD is serialized. Other threads always use the default type. */
	nv_rm_next_lock = 0;
	atomic_store_rel_ptr(&nv_rm_initializer, (uintptr_t)curthread);
	result = rm_init_rm(sp);
	atomic_store_rel_ptr(&nv_rm_initializer, 0);
	return (result);
}

static const char *
nv_rwclass_name(void)
{
	static const char *const names[] = {
		"os.rwlock_sx.init.0", "os.rwlock_sx.init.1",
		"os.rwlock_sx.init.2", "os.rwlock_sx.init.3",
		"os.rwlock_sx.init.4", "os.rwlock_sx.init.5",
		"os.rwlock_sx.init.6", "os.rwlock_sx.init.7",
		"os.rwlock_sx.init.8", "os.rwlock_sx.init.9",
		"os.rwlock_sx.init.10", "os.rwlock_sx.init.11",
	};

	if (atomic_load_acq_ptr(&nv_rm_initializer) == (uintptr_t)curthread &&
	    nv_rm_next_lock < nitems(names))
		return (names[nv_rm_next_lock++]);
	return ("os.rwlock_sx");
}
