#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Launch as the desktop user inside a CachyOS gaming guest.
set -eu

usage()
{
	cat <<'EOF'
Usage
  adamantium-game check
  adamantium-game [--performance] [--fps FPS] [--render-height HEIGHT]
                  [--output-height HEIGHT] [--benchmark SECONDS]
                  [--umu GAMEID [--proton DIRECTORY]] -- COMMAND [ARG ...]
EOF
}

fail()
{
	printf 'adamantium-game: %s\n' "$*" >&2
	exit 1
}

need()
{
	command -v "$1" >/dev/null 2>&1 || fail "$1 is required for this option"
}

positive()
{
	case "$2" in
	''|0*|*[!0-9]*) fail "$1 needs a positive integer" ;;
	esac
}

if [ "${1:-}" = check ] && [ "$#" -eq 1 ]; then
	if [ -r /dev/ntsync ] && [ -w /dev/ntsync ]; then
		echo 'NTSync device accessible'
	else
		echo 'NTSync device unavailable for this user'
	fi
	for tool in game-performance gamescope mangohud mangoapp umu-run; do
		command -v "$tool" || printf '%s unavailable\n' "$tool"
	done
	if command -v pacman >/dev/null 2>&1; then
		for package in steam proton-cachyos-slr vulkan-icd-loader lib32-vulkan-icd-loader; do
			pacman -Q "$package" 2>/dev/null || :
		done
	fi
	need vulkaninfo
	exec vulkaninfo --summary
fi

performance=no
fps= render_height= output_height= benchmark= game= proton=
while [ "$#" -gt 0 ]; do
	case "$1" in
	--help|-h) usage; exit 0 ;;
	--performance) performance=yes; shift; continue ;;
	--) shift; break ;;
	--fps|--render-height|--output-height|--benchmark)
		positive "$1" "${2:-}"
		case "$1" in
		--fps) fps=$2 ;;
		--render-height) render_height=$2 ;;
		--output-height) output_height=$2 ;;
		--benchmark) benchmark=$2 ;;
		esac
		;;
	--umu)
		case "${2:-}" in
		''|.|..|-*|*[!a-zA-Z0-9_.-]*) fail 'Expected a UMU game ID' ;;
		esac
		game=$2
		;;
	--proton)
		case "${2:-}" in
		/*) proton=$2 ;;
		*) fail 'Use an absolute Proton runner directory' ;;
		esac
		;;
	*) fail "Unknown option $1. Place -- before the game command." ;;
	esac
	shift 2
done
[ "$#" -gt 0 ] || fail 'Specify a game command after --'
[ "$(id -u)" -ne 0 ] || fail 'Start games as the desktop user'
[ -z "$proton" ] || [ -n "$game" ] || fail '--proton requires --umu'

if [ -n "$game" ]; then
	need umu-run
	: "${PROTONPATH:=/usr/share/steam/compatibilitytools.d/proton-cachyos-slr}"
	PROTONPATH=${proton:-$PROTONPATH}
	case "$PROTONPATH" in
	/*) [ -x "$PROTONPATH/proton" ] || fail "Proton runner unavailable at $PROTONPATH" ;;
	*) fail 'Set PROTONPATH to an installed Proton runner directory' ;;
	esac
	if [ -z "${WINEPREFIX:-}" ]; then
		prefix_id=$game
		if [ "$game" = umu-0 ]; then
			# UMU uses the same ID for every unlisted title.
			executable=$(realpath -m -- "$1")
			key=$(printf '%s' "$executable" | sha256sum)
			prefix_id=$game-${key%% *}
		fi
		WINEPREFIX=${XDG_DATA_HOME:-$HOME/.local/share}/adamantium/games/$prefix_id/prefix
	fi
	case "$WINEPREFIX" in
	/*) ;;
	*) fail 'Use an absolute Wine prefix directory' ;;
	esac
	(umask 077; mkdir -p -- "$WINEPREFIX")
	GAMEID=$game
	export GAMEID PROTONPATH WINEPREFIX
	set -- umu-run "$@"
fi

gamescope=no
if [ -n "$fps$render_height$output_height" ]; then
	need gamescope
	gamescope=yes
	set -- -- "$@"
	[ -z "$output_height" ] || set -- -H "$output_height" "$@"
	[ -z "$render_height" ] || set -- -h "$render_height" "$@"
	[ -z "$fps" ] || set -- -r "$fps" "$@"
fi
if [ -n "$benchmark" ]; then
	if [ "$gamescope" = yes ]; then
		need mangoapp
		set -- --mangoapp "$@"
	else
		need mangohud
		set -- mangohud "$@"
	fi
	state="${XDG_STATE_HOME:-$HOME/.local/state}/adamantium/benchmarks"
	(umask 077; mkdir -p -- "$state")
	logs=$(mktemp -d "$state/run.XXXXXXXX")
	MANGOHUD_CONFIGFILE="$logs/MangoHud.conf"
	export MANGOHUD_CONFIGFILE
	unset MANGOHUD_CONFIG
	printf 'autostart_log=1\nlog_interval=0\nlog_duration=%s\noutput_folder=%s\n' \
	    "$benchmark" "$logs" > "$MANGOHUD_CONFIGFILE"
	printf 'Frame-time logs in %s\n' "$logs" >&2
fi
[ "$gamescope" = no ] || set -- gamescope "$@"
if [ "$performance" = yes ]; then
	need game-performance
	set -- game-performance "$@"
fi
exec "$@"
