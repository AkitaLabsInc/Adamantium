# SPDX-License-Identifier: BSD-2-Clause
# Sourced by rc.subr for SDDM. A direct poweroff can close X while the
# Plasma shell is still drawing, then KCrash tries to restart it without X.
# Let the X11 shell save state and its authorization agent exit while
# the display and the session still exist, as on a normal Plasma logout.
adamantium_plasma_shutdown()
{
	local pids

	# Match only the host's non-root X11 session tree. Verify the
	# executable paths as well as their process names before signalling.
	pids=$(ps -ax -o pid,ppid,uid,jid,ucomm | awk '
	    NF == 5 && $1 ~ /^[1-9][0-9]*$/ && $2 ~ /^[1-9][0-9]*$/ &&
	        $1 > 1 && $3 > 0 && $4 == 0 {
		parent[$1] = $2; uid[$1] = $3; cmd[$1] = $5
	    }
	    END {
		for (p in cmd) {
		    d = ""
		    if (cmd[p] == "plasmashell")
			path = "/usr/local/bin/plasmashell"
		    else if (cmd[p] == "polkit-kde-authenti")
			# ucomm is limited to MAXCOMLEN. Check the full path below.
			path = "/usr/local/lib/libexec/polkit-kde-authentication-agent-1"
		    else if (cmd[p] == "kconf_update") {
			path = "/usr/local/lib/libexec/kf6/kconf_update"
			d = parent[p]
			if (cmd[d] != "kded6" || uid[p] != uid[d])
			    continue
		    } else
			continue
		    s = parent[d ? d : p]; x = parent[s]
		    if (cmd[s] == "plasma_session" && cmd[x] == "startplasma-x11" &&
		        uid[p] == uid[s] && uid[s] == uid[x])
			print p, s, x, path, d
		}
	    }' | while read -r pid session login path daemon; do
		procstat -b "$pid" "$session" "$login" ${daemon:+"$daemon"} 2>/dev/null | awk \
		    -v pid="$pid" -v path="$path" -v session="$session" \
		    -v login="$login" -v daemon="$daemon" '
		    NF == 4 && $1 == pid && $4 == path { p = 1 }
		    NF == 4 && $1 == daemon && $4 == "/usr/local/bin/kded6" { d = 1 }
		    NF == 4 && $1 == session && $4 == "/usr/local/bin/plasma_session" { s = 1 }
		    NF == 4 && $1 == login && $4 == "/usr/local/bin/startplasma-x11" { x = 1 }
		    END { exit !(p && s && x && (!daemon || d)) }' || continue
		# First-login configuration migrations may still need X. Wait
		# for their coordinator without interrupting its writes.
		if [ -n "$daemon" ] || kill -TERM "$pid" 2>/dev/null; then
			echo "$pid"
		fi
	done)
	if [ -n "$pids" ]; then
		echo 'Stopping Plasma before SDDM.'
		# One bounded wait for all sessions. Never hold up shutdown on a
		# hung desktop or escalate to a forced kill.
		pwait -t 4 $pids 2>/dev/null || :
	fi
	return 0
}

# init passes reboot for shutdown, poweroff and reboot. Leave service
# restarts, administrator hooks and ordinary Plasma logouts alone.
if [ "${rc_shutdown:-}" = reboot ] && [ -z "${stop_precmd:-}" ]; then
	stop_precmd=adamantium_plasma_shutdown
fi
