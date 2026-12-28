#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Launch as the desktop user inside a CachyOS gaming guest.
set -eu

usage()
{
	cat <<'EOF'
Usage
  adamantium-game check [--require-gpu] [--require-proton] [--proton DIRECTORY]
  adamantium-game [--performance] [--fps FPS] [--render-height HEIGHT]
                  [--output-height HEIGHT] [--benchmark SECONDS]
                  [--umu GAMEID [--proton DIRECTORY]] -- COMMAND [ARG ...]

  --require-gpu checks for a Vulkan GPU, including a virtual GPU.
  --require-proton checks for umu-run and the selected Proton executable.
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

probe()
{
	if command -v timeout >/dev/null 2>&1; then
		timeout -k 2 "$@"
	else
		shift
		"$@"
	fi
}

runner=${PROTONPATH:-/usr/share/steam/compatibilitytools.d/proton-cachyos-slr}
runner_available()
{
	case "$runner" in
	/*) [ -f "$runner/proton" ] && [ -x "$runner/proton" ] ;;
	*) return 1 ;;
	esac
}

if [ "${1:-}" = check ]; then
	shift
	require_gpu=no
	require_proton=no
	while [ "$#" -gt 0 ]; do
		case "$1" in
		--require-gpu) require_gpu=yes ;;
		--require-proton) require_proton=yes ;;
		--proton)
			case "${2:-}" in
			/*) runner=$2 ;;
			*) fail 'Use an absolute Proton runner directory' ;;
			esac
			shift
			;;
		*) fail "Unknown check option $1" ;;
		esac
		shift
	done
	if [ -r /dev/ntsync ] && [ -w /dev/ntsync ]; then
		echo 'NTSync device accessible'
	else
		echo 'NTSync device unavailable for this user'
	fi
	for tool in game-performance gamescope mangohud mangoapp umu-run; do
		command -v "$tool" || printf '%s unavailable\n' "$tool"
	done
	if command -v pacman >/dev/null 2>&1; then
		# Query the installed database once. A partial installation can
		# return a failure status alongside valid package versions.
		set -- steam proton-cachyos-slr vulkan-icd-loader lib32-vulkan-icd-loader
		missing=unavailable
		versions=$(probe 5 pacman -Q "$@" 2>/dev/null) || {
			case "$?" in
			124|137) echo 'Package lookup timed out'; missing=unknown ;;
			esac
		}
		printf '%s\n' "$versions" | awk -v packages="$*" -v missing="$missing" '
			NF >= 2 { seen[$1] = 1; print }
			END {
				n = split(packages, names)
				for (i = 1; i <= n; i++)
					if (!seen[names[i]]) print names[i], missing
			}'
	fi
	failed=0
	if runner_available; then
		printf 'Proton runner found at %s\n' "$runner"
	else
		printf 'Proton runner unavailable at %s\n' "$runner"
		[ "$require_proton" = no ] || failed=1
	fi
	if [ "$require_proton" = yes ] && ! command -v umu-run >/dev/null 2>&1; then
		failed=1
	fi
	need vulkaninfo
	# Preserve the loader status. A successful summary can still list
	# only a CPU renderer, or list it ahead of the real GPU.
	summary=$(LC_ALL=C probe 20 vulkaninfo --summary) || {
		rc=$?
		case "$rc" in
		124|137) echo 'Vulkan driver check timed out' >&2 ;;
		esac
		exit "$rc"
	}
	printf '%s\n' "$summary"
	kind=$(printf '%s\n' "$summary" | awk '
		/^[[:space:]]*deviceType[[:space:]]*=/ {
			sub(/^[^=]*=[[:space:]]*/, "")
			if ($1 ~ /^(VK_)?PHYSICAL_DEVICE_TYPE_(DISCRETE|INTEGRATED)_GPU$/) gpu++
			else if ($1 ~ /^(VK_)?PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU$/) virtual++
			else if ($1 ~ /^(VK_)?PHYSICAL_DEVICE_TYPE_CPU$/) cpu++
			else other++
		}
		END {
			if (gpu) print "gpu"
			else if (virtual) print "virtual"
			else if (cpu && !other) print "cpu"
			else print "unknown"
		}')
	case "$kind" in
	gpu) echo 'Vulkan reports an integrated or discrete GPU' ;;
	virtual) echo 'Vulkan reports a virtual GPU. Verify rendering on its host.' ;;
	cpu) echo 'Vulkan reports only CPU software rendering' ;;
	*) echo 'No Vulkan GPU could be identified' ;;
	esac
	if [ "$require_gpu" = yes ] && [ "$kind" != gpu ] && [ "$kind" != virtual ]; then
		failed=1
	fi
	exit "$failed"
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
	runner=${proton:-$runner}
	runner_available || fail "Proton runner unavailable at $runner"
	PROTONPATH=$runner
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
