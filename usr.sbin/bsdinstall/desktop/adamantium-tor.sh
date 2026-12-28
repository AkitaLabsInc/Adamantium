#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# PROVIDE: adamantium_tor
# REQUIRE: NETWORKING
# KEYWORD: shutdown

. /etc/rc.subr

name=adamantium_tor
rcvar=adamantium_tor_enable
start_cmd=adamantium_tor_start
stop_cmd=adamantium_tor_stop

adamantium_tor_start()
{
	/usr/local/bin/python3 -I /usr/local/libexec/freebsd-desktop/torsettings.py reapply
}

adamantium_tor_stop()
{
	/usr/local/bin/python3 -I /usr/local/libexec/freebsd-desktop/torsettings.py shutdown
}

load_rc_config "$name"
: ${adamantium_tor_enable:=NO}
run_rc_command "$1"
