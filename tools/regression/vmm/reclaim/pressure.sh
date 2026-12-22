#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Run inside the disposable workstation test VM, alongside linux-smoke.
set -eu
ctl()
{
	bhyvectl --vm=linux-smoke "$@"
}

wait_for()
{
	for i in $(jot 90); do
		stats=$(ctl --get-balloon 2>/dev/null || :)
		if printf '%s\n' "$stats" | grep -Eq "^$1$"; then
			printf '%s\n' "$stats"
			return 0
		fi
		sleep 0.5
	done
	printf 'Missing %s\n%s\n' "$1" "$stats" >&2
	exit 1
}

# A new statistics buffer can legitimately arrive between GET and SET.
changed=no
for attempt in 1 2 3; do
	wait_for 'balloon_guest_available=[1-9][0-9]*'
	sample=$(printf '%s\n' "$stats" | sed -n 's/^balloon_sample=//p')
	[ -n "$sample" ]
	if ctl --set-balloon=32M --if-balloon-sample="$sample"; then
		changed=yes
		break
	fi
	sleep 0.1
done
[ "$changed" = yes ]
if ctl --set-balloon=16M --if-balloon-sample="$sample"; then
	echo 'Reused a stale memory report' >&2
	exit 1
fi
wait_for 'balloon_actual_bytes=33554432'
ctl --set-balloon=0
wait_for 'balloon_actual_bytes=0'
echo 'Guest pressure, live inflation, stale report rejection and deflation passed'
