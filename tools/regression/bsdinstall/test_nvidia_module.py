# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the NVIDIA OS interface changes without the proprietary driver."""

from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

import nvidia_module


SOURCE = Path(__file__).resolve().parents[2] / "tools/nvidia-witness"
prepare = runpy.run_path(str(SOURCE / "prepare.py"))


class DriverLifecycle(unittest.TestCase):
    def test_reject_unknown_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "other.tar.xz"
            path.write_bytes(b"unsupported")
            with self.assertRaisesRegex(ValueError, "original FreeBSD"):
                prepare["sources"](path)
        for text in ("", "twice twice"):
            with self.assertRaisesRegex(ValueError, "Unrecognized driver lifecycle"):
                prepare["replace_once"](text, "twice", "once")

    def test_witness_edges_required(self):
        load = '"os.rwlock_sx.init.8","os.rwlock_sx.init.11"'
        unload = '"os.rwlock_sx.init.8","os.rwlock_sx.init.9"'
        nvidia_module.check_graph([load, unload])
        reverse = ",".join(reversed(unload.split(",")))
        for graph in ([], [load], [unload], [load, reverse]):
            with self.assertRaisesRegex(RuntimeError, "Missing NVIDIA WITNESS edge"):
                nvidia_module.check_graph(graph)

    @unittest.skipUnless(shutil.which("cc"), "requires a C compiler")
    def test_class_names_scoped_to_initializer(self):
        # Simulate callbacks on the initializer and another thread. Ensure
        # order is stable across calls, including a failed initialization.
        source = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef unsigned int u_int;
typedef int NvBool;
typedef int nvidia_stack_t;
static uintptr_t curthread = 1;
#define nitems(a) (sizeof(a) / sizeof((a)[0]))
#define atomic_store_rel_ptr(p, v) (*(p) = (v))
#define atomic_load_acq_ptr(p) (*(p))
static NvBool rm_init_rm(nvidia_stack_t *);
#include "nv_rwclass.h"
static NvBool
rm_init_rm(nvidia_stack_t *result)
{
    char expected[32];
    for (int i = 0; i < 12; i++) {
        curthread = 2;
        assert(strcmp(nv_rwclass_name(), "os.rwlock_sx") == 0);
        curthread = 1;
        snprintf(expected, sizeof(expected), "os.rwlock_sx.init.%d", i);
        assert(strcmp(nv_rwclass_name(), expected) == 0);
    }
    assert(strcmp(nv_rwclass_name(), "os.rwlock_sx") == 0);
    return *result;
}
int main(void)
{
    for (int i = 0; i <= 1; i++) {
        assert(strcmp(nv_rwclass_name(), "os.rwlock_sx") == 0);
        assert(nv_classed_init_rm(&i) == i);
        assert(strcmp(nv_rwclass_name(), "os.rwlock_sx") == 0);
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "classes"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-I", SOURCE,
                            "-x", "c", "-", "-o", binary], check=True, text=True, input=source)
            subprocess.run([binary], check=True)


if __name__ == "__main__":
    unittest.main()
