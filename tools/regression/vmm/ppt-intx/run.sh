#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run in user space with no VM, kernel build or physical device.
set -eu
cd "$(dirname "$0")"
sys=../../../../sys
io=$sys/amd64/vmm/io
bhyve=../../../../usr.sbin/bhyve
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM

# Include the production functions verbatim. FreeBSD C definitions start the
# function name and closing brace in column one, following the return type.
extract_c_functions()
{
    file=$1
    shift
    awk -v names="$*" '
        BEGIN {
            n = split(names, list, " ")
            for (i = 1; i <= n; i++)
                want[list[i]] = 1
        }
        /^[a-zA-Z_][a-zA-Z0-9_]*\(/ {
            name = substr($0, 1, index($0, "(") - 1)
            if (name in want) {
                print "#line " (NR - 1) " \"" FILENAME "\""
                print previous
                copying = 1
                delete want[name]
            }
        }
        copying { print }
        /^}/ { copying = 0 }
        { previous = $0 }
        END {
            for (name in want) {
                print "Missing function " name " in " FILENAME > "/dev/stderr"
                exit 1
            }
        }' "$file"
}

{
    sed -n '/^struct vioapic_source {/,/^};/p' "$io/vioapic.h"
    sed -n '/^#define[[:space:]]*REDIR_ENTRIES/,/^#define[[:space:]]*VIOAPIC_LOCKED/p' "$io/vioapic.c"
    sed -n '/^#define[[:space:]]*MAX_MSI/p; /^#define[[:space:]]*MAX_MMIO/p;
        /^struct pptintr_arg {/,/^};/p; /^struct pptseg {/,/^};/p;
        /^struct pptdev {/,/^};/p' "$io/ppt.c"
} > "$tmp/types.inc"
{
    extract_c_functions "$io/vioapic.c" vioapic_send_intr vioapic_set_pinstate \
        vioapic_assert_source vioapic_cancel_source vioapic_ack_sources \
        vioapic_write vioapic_process_eoi vioapic_pincount
    extract_c_functions "$io/ppt.c" ppt_intx_filter ppt_intx_rearm ppt_teardown_intx ppt_setup_intx
} > "$tmp/helpers.inc"

"${CC:-cc}" -std=gnu11 -Wall -Werror -iquote "$sys" -iquote "$tmp" \
    intx_test.c -o "$tmp/intx_test"
"$tmp/intx_test"

{
    sed -n '/^#define[[:space:]]*PCI_BARMAX/p;
        /^enum pcibar_type {/,/^struct msicap {/ { /^struct msicap {/!p; }' "$bhyve/pci_emul.h"
    sed -n '/^#define[[:space:]]*CAP_START_OFFSET/p' "$bhyve/pci_emul.c"
    sed -n '/^#define[[:space:]]*MSIX_CAPLEN/p; /^#define[[:space:]]*PASSTHRU_MMIO_MAX/p;
        /^struct passthru_softc {/,/^};/p;
        /^#define[[:space:]]*PASSTHRU_DEVCTL_VIRT/,/^$/p' "$bhyve/pci_passthru.c"
    extract_c_functions "$bhyve/pci_emul.h" pci_get_cfgdata8 pci_set_cfgdata8 \
        pci_get_cfgdata16 pci_set_cfgdata16 pci_get_cfgdata32 pci_set_cfgdata32
    extract_c_functions "$bhyve/pci_emul.c" CFGREAD CFGWRITE msixcap_cfgwrite msicap_cfgwrite \
        pciecap_cfgwrite pci_emul_capwrite pci_lintr_permitted pci_lintr_update \
        pci_lintr_deassert pci_lintr_route pci_emul_cmd_changed pci_emul_cmdsts_write
    extract_c_functions "$bhyve/pci_passthru.c" msi_caplen msicap_access msixcap_access \
        passthru_cfg_field_mask passthru_cfg_field_value passthru_cfg_overlay_field \
        passthru_cfg_update_field passthru_reset_interrupt_state passthru_reset_capability_state \
        passthru_update_intx passthru_reset passthru_cfgread_default passthru_cfgwrite_default
} > "$tmp/bhyve.inc"
"${CC:-cc}" -std=gnu11 -Wall -Werror -pthread -iquote "$sys" -iquote "$tmp" \
    bhyve_test.c -o "$tmp/bhyve_test"
"$tmp/bhyve_test"
