# SPDX-License-Identifier: BSD-2-Clause
#
# Copyright (c) 2026 The FreeBSD Foundation

check_list_sanity()
{
	local file="$1"

	# Output must be non-empty
	atf_check test -s "${file}"

	# Entry names must not contain whitespace
	atf_check -s ignore grep -E "[[:space:]]+" "${file}"

	# Entries must not be duplicated
	sort "${file}" > "${file}.sorted"
	sort -u "${file}" > "${file}.sorted-unique"
	atf_check diff -u "${file}.sorted-unique" "${file}.sorted"
}

atf_test_case check_s_list
check_s_list_head()
{
	atf_set "descr" "Check PCI device listing"
	atf_set "require.progs" "bhyve"
}

check_s_list_body()
{
	atf_check -o save:devices bhyve -s help
	check_list_sanity devices

	# Check some essential devices available on all arches
	for device in hostbridge nvme virtio-net; do
		atf_check grep -Fxq "${device}" devices
	done
}

atf_test_case check_l_list
check_l_list_head()
{
	atf_set "descr" "Check LPC device listing"
	atf_set "require.arch" "amd64"
	atf_set "require.progs" "bhyve"
}

check_l_list_body()
{
	cat >expected <<EOF
bootrom
com1
com2
com3
com4
tpm
pc-testdev
EOF
	atf_check -o file:expected bhyve -l help
}

atf_test_case check_o_list
check_o_list_head()
{
	atf_set "descr" "Check config option listing"
	atf_set "require.progs" "bhyve"
}

check_o_list_body()
{
	atf_check -o save:options bhyve -o help
	check_list_sanity options

	# Options are sorted
	atf_check env LC_ALL=C sort -c options
	if grep -Fxq migration.prepare options; then
		atf_check grep -Fxq migration.restore_bulk options
		atf_check grep -Fxq migration.restore_timing options
		atf_check -o inline:"prepare-v1\n" bhyve -o migration.prepare=probe
		atf_check -s not-exit:0 -e ignore bhyve -o migration.prepare=probe guest
	fi

	# Check the base schema, a linker-set extension,
	# and an option-set inheritance
	for option in memory.size memory.host_reserve memory.numa_local config.validate \
	    migration.early_announce \
	    migration.preserve_rx \
	    pci.B.S.F.maxq pci.B.S.F.path pci.B.S.F.modern \
	    pci.B.S.F.num_queues pci.B.S.F.io_threads; do
		atf_check grep -Fxq "${option}" options
	done

	# Arch-specific option
	case "$(uname -p)" in
	amd64)
		machdep_option="x86.strictmsr"
		;;
	aarch64|riscv64)
		machdep_option="console"
		;;
	*)
		atf_skip "unsupported architecture: $(uname -p)"
		;;
	esac

	atf_check grep -Fxq "${machdep_option}" options
}

atf_test_case check_config_dump_sanity
check_config_dump_sanity_head()
{
	atf_set "descr" "Check config.dump=1 sanity"
	atf_set "require.progs" "bhyve"
}

check_config_dump_sanity_body()
{
	atf_check -s exit:1 -o save:config \
		bhyve -o memory.size=123M -o config.dump=1 test-vm

	# Basic sanity
	for value in \
		"config.dump=1" \
		"memory.size=123M" \
		"name=test-vm"; do
		atf_check grep -Fxq "${value}" config
	done

	# Check that generated config could be fed back with -k
	atf_check -s exit:1 -o save:config.2 bhyve -k config

	atf_check -o save:config.sorted env LC_ALL=C sort config
	atf_check -o save:config.2.sorted env LC_ALL=C sort config.2

	atf_check diff -u config.sorted config.2.sorted
}

atf_test_case check_config_validate
check_config_validate_head()
{
	atf_set "descr" "Validate VM resource configuration without creating a guest"
	atf_set "require.progs" "bhyve"
}

check_config_validate_body()
{
	atf_check -s exit:1 -o save:config \
	    bhyve -o config.dump=true -o config.validate=true \
	    -o memory.size=128M -o memory.host_reserve=0 -o memory.numa_local=true \
	    -c sockets=1,cores=2,threads=1 test-validate
	atf_check grep -Fxq "name=test-validate" config
	atf_check -s exit:1 grep -q '^domains\.' config
	atf_check -s exit:4 -e match:"Invalid value" \
	    bhyve -o config.dump=true -o config.validate=true \
	    -o memory.numa_local=invalid test-validate
	atf_check -s exit:64 -e match:"Invalid host memory reserve" \
	    bhyve -o config.dump=true -o config.validate=true \
	    -o memory.host_reserve=invalid test-validate
}

atf_test_case check_bhyvectl_usage
check_bhyvectl_usage_head()
{
	atf_set "descr" "List control options used by feature probes without a VM"
	atf_set "require.progs" "bhyvectl"
}

check_bhyvectl_usage_body()
{
	atf_check -s exit:1 -e save:usage bhyvectl
	atf_check grep -Fq -- "--if-balloon-sample=<sample id>" usage
	atf_check grep -Fq -- "--rundir=<path>" usage
	if grep -Fq -- "--suspend=" usage; then
		atf_check grep -Fq -- "--check-snapshot" usage
		atf_check grep -Fq -- "--precopy=<filename>" usage
		atf_check grep -Fq -- "--suspend-delta=<filename>" usage
	fi
}

atf_init_test_cases()
{
	atf_add_test_case check_bhyvectl_usage
	atf_add_test_case check_s_list
	atf_add_test_case check_l_list
	atf_add_test_case check_o_list
	atf_add_test_case check_config_dump_sanity
	atf_add_test_case check_config_validate
}
