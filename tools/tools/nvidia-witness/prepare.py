#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Generate a local EXTRA_PATCHES file for the FreeBSD x11/nvidia-kmod port."""

import argparse
from difflib import unified_diff
import hashlib
from pathlib import Path
import tarfile


VERSION = "620.85.02"
ARCHIVE_SHA256 = "a42aa3095122a7e10ee63c210e9969f147ea54a352a95eca4c572c28460bc5f1"
SOURCES = {
    "nvidia_os.c": "d16938ed0c0e05fed87ea4142c0e11e77256748c7b8c390985cfd8a27d101745",
    "nvidia_subr.c": "93d445a6f0647cb7fd930d8eee84e03158c6597d57c19051e305c21864c706b6",
    "nvidia_sysctl.c": "8c5674e67e5bc8799b2ea2362d022a5342ce4b32ac659b981c7637a1eeee0cc3",
}


def sources(path):
    result = {}
    prefix = f"NVIDIA-FreeBSD-x86_64-{VERSION}/src/nvidia/"
    with path.open("rb") as archive:
        if hashlib.file_digest(archive, "sha256").hexdigest() != ARCHIVE_SHA256:
            raise ValueError(f"Expected the original FreeBSD amd64 {VERSION} archive")
        archive.seek(0)
        with tarfile.open(fileobj=archive, mode="r|xz") as stream:
            for entry in stream:
                name = entry.name.removeprefix(prefix)
                if name not in SOURCES or not entry.isfile():
                    continue
                data = stream.extractfile(entry).read()
                if hashlib.sha256(data).hexdigest() != SOURCES[name]:
                    raise ValueError(f"OS interface source mismatch for {name}")
                result[name] = data.decode()
                if result.keys() == SOURCES.keys():
                    return result
    raise ValueError("Missing OS interface sources")


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError("Unrecognized driver lifecycle")
    return text.replace(old, new)


def make_patch(original):
    header = Path(__file__).with_name("nv_rwclass.h").read_text()
    patched = original.copy()
    alloc = "void* NV_API_CALL os_alloc_rwlock(void)"
    os_if = replace_once(original["nvidia_os.c"], alloc, header + "\n" + alloc)
    os_if = replace_once(os_if, 'sx_init(sx, "os.rwlock_sx");',
                         'sx_init(sx, nv_rwclass_name());')
    # _mtx_destroy permits a free mutex or a sole uncontested owner.
    # Keep the ownership assertion for every non-free mutex.
    patched["nvidia_os.c"] = replace_once(
        os_if, "        mtx_assert(mtx, MA_OWNED);",
        "        if (MTX_READ_VALUE(mtx) != MTX_UNOWNED)\n"
        "            mtx_assert(mtx, MA_OWNED);")
    event = "int nvidia_modevent("
    subr = replace_once(original["nvidia_subr.c"], event,
                        "NvBool nv_classed_init_rm(nvidia_stack_t *);\n\n" + event)
    patched["nvidia_subr.c"] = replace_once(subr, "if (!rm_init_rm(sp))",
                                           "if (!nv_classed_init_rm(sp))")
    # Both writable strings are allocated in sysctl_init. Their handlers
    # must have drained before either buffer is released.
    cleanup = "    if (option_string != NULL)\n        free((void *)option_string, M_NVIDIA);"
    patched["nvidia_sysctl.c"] = replace_once(
        original["nvidia_sysctl.c"], cleanup,
        cleanup + "\n    if (rm_msg_string != NULL)\n        free(rm_msg_string, M_NVIDIA);")
    patch = []
    for name in SOURCES:
        path = "src/nvidia/" + name
        patch.extend(unified_diff(original[name].splitlines(True),
                                  patched[name].splitlines(True), path + ".orig", path))
    return "".join(patch)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path, help="new local patch file")
    args = parser.parse_args()
    try:
        patch = make_patch(sources(args.archive))
        with args.output.open("x") as output:
            output.write(patch)
    except (OSError, ValueError, tarfile.TarError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
