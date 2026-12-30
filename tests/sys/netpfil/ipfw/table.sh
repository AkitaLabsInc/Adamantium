# SPDX-License-Identifier: BSD-2-Clause
#
# Copyright (c) 2026 Gleb Smirnoff <glebius@FreeBSD.org>
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions
# are met:
# 1. Redistributions of source code must retain the above copyright
#    notice, this list of conditions and the following disclaimer.
# 2. Redistributions in binary form must reproduce the above copyright
#    notice, this list of conditions and the following disclaimer in the
#    documentation and/or other materials provided with the distribution.
#
# THIS SOFTWARE IS PROVIDED BY THE AUTHOR AND CONTRIBUTORS ``AS IS'' AND
# ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED.  IN NO EVENT SHALL THE AUTHOR OR CONTRIBUTORS BE LIABLE
# FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
# DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS
# OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
# HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
# LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY
# OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF
# SUCH DAMAGE.

. $(atf_get_srcdir)/../common/utils.subr

atf_test_case "fuzz" "cleanup"
fuzz_head()
{
	atf_set descr 'Create couple tables and fuzzes them'
	atf_set require.user root
}

fuzz_body()
{
	firewall_init "ipfw"

	epair=$(vnet_mkepair)
	vnet_mkjail sender ${epair}a
	jexec sender ifconfig ${epair}a 192.0.2.0/31 up
	jexec sender route add 10.0.0.0/8 192.0.2.1

	vnet_mkjail receiver ${epair}b
	jexec receiver ifconfig lo0 127.0.0.1/8 up
	jexec receiver ifconfig ${epair}b 192.0.2.1/31 up
	jexec receiver route add 10.0.0.0/8 -blackhole -iface lo0

	jexec receiver ipfw add 100 count ip from any to table\(tb0\)
	jexec receiver ipfw add 200 count ip from any to table\(tb1\)

	( jexec sender sh -c \
	    'while true; do \
		oct=$(od -An -N1 -tu1 < /dev/urandom); \
		oct=$(echo $oct); \
		ping -c 5 -i .01 -W .01 10.0.0.${oct} >/dev/null; \
	    done' ) &
	pinger=$!

	( jexec receiver sh -c \
	    'while true; do \
		set -- $(od -An -N2 -tu1 < /dev/urandom); \
		ipfw -q table tb$(($1 % 2)) add 10.0.0.$2; \
	     done' ) &
	adder=$!

	( jexec receiver sh -c \
	    'while true; do \
		set -- $(od -An -N2 -tu1 < /dev/urandom); \
		ipfw -q table tb$(($1 % 2)) del 10.0.0.$2; \
	     done' ) &
	deleter=$!

	( jexec receiver sh -c \
	    'while true; do \
		ipfw table tb0 swap tb1; \
		sleep .25; \
	    done' ) &
	swapper=$!

	sleep 30
	kill $pinger
	kill $adder
	kill $deleter
	kill $swapper
}

fuzz_cleanup()
{
	firewall_cleanup $1
}

atf_test_case hash_resize cleanup
hash_resize_head()
{
	atf_set descr 'Match IPv4 and IPv6 packets after addr:hash grows to 65536 buckets'
	atf_set require.user root
}

hash_resize_body()
{
	local mask

	firewall_init ipfw
	vnet_mkjail grow
	atf_check jexec grow ifconfig lo0 inet 192.0.2.1/24 up
	atf_check jexec grow ifconfig lo0 inet6 2001:db8::1/64

	# Exercise the byte-aligned, /64 and non-aligned lookup functions.
	for mask in 128 64 73; do
		atf_check jexec grow ipfw -q table big create type addr \
		    algo "addr:hash masks=/24,/$mask"
		atf_check jexec grow ipfw -q table big add 192.0.2.0/24 1 \
		    2001:db8::1/$mask 1

		# Cross the 32768-entry threshold in both families. Batch
		# entries to stay within ipfw's input line limit.
		awk -v mask="$mask" 'BEGIN {
			for (i = 0; i < 32768; i++) {
				if (i % 32 == 0)
					printf "table big add"
				printf " 10.%d.%d.0/24 1 2001:db8:1:%x::/%d 1", \
				    int(i / 256), i % 256, i, mask
				if (i % 32 == 31)
					print ""
			}
		}' > entries
		atf_check jexec grow ipfw -q "$PWD/entries"
		atf_check jexec grow ipfw -q table big add 198.51.100.0/24 1 \
		    2001:db8:2::/$mask 1
		atf_check -o match:'items: 65540,' jexec grow ipfw table big info

		# Control-plane lookups alone do not exercise packet matching.
		atf_check jexec grow ipfw -q add 100 count ip4 from any to 'table(big)' out
		atf_check jexec grow ipfw -q add 200 count ip6 from any to 'table(big)' out
		atf_check -o ignore jexec grow ping -c 1 -t 2 192.0.2.1
		atf_check -o ignore jexec grow ping -c 1 -t 2 2001:db8::1
		atf_check -o match:'^00100 +[1-9]' jexec grow ipfw show 100
		atf_check -o match:'^00200 +[1-9]' jexec grow ipfw show 200
		atf_check jexec grow ipfw -q delete 100 200
		atf_check jexec grow ipfw -q table big destroy
	done
}

hash_resize_cleanup()
{
	firewall_cleanup ipfw
}

atf_init_test_cases()
{
	atf_add_test_case "fuzz"
	atf_add_test_case hash_resize
}
