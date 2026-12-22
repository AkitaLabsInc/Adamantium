#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# PROVIDE: desktop_pressure
# REQUIRE: LOGIN
# KEYWORD: nojail shutdown

. /etc/rc.subr

name=desktop_pressure
rcvar=desktop_pressure_enable
command=/usr/sbin/daemon
pidfile=/var/run/${name}.pid
controller=/usr/local/libexec/freebsd-desktop/vmpressure.py
required_files="/etc/bhyve/balloon.json $controller"
start_precmd="$controller check"
command_args="-P $pidfile -S -T $name $controller run"

load_rc_config "$name"
: ${desktop_pressure_enable:=NO}
run_rc_command "$1"
