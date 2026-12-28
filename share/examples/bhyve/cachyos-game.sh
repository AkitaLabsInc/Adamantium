#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Launch as the desktop user inside a CachyOS gaming guest.
set -eu

usage()
{
	cat <<'EOF'
Usage
  adamantium-game check [--require-steam] [--require-gpu] [--require-wine]
                        [--require-proton] [--proton DIRECTORY]
  adamantium-game [--performance] [--fps FPS] [--render-height HEIGHT]
                  [--output-height HEIGHT] [--benchmark SECONDS]
                  [--umu GAMEID [--proton DIRECTORY]] -- COMMAND [ARG ...]

  --require-steam checks the guest launcher and 32/64-bit Vulkan loaders.
  --require-gpu checks for a Vulkan GPU, including a virtual GPU.
  --require-wine checks the standalone Wine version.
  --require-proton checks umu-run, Proton and its bundled Wine executable.
  These checks do not launch Steam or a game.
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

bundled_wine()
{
	for path in "$runner/files/bin" "$runner/dist/bin"; do
		for wine in "$path/wine" "$path/wine64"; do
			if [ -f "$wine" ] && [ -x "$wine" ]; then
				printf 'Proton includes %s\n' "$wine"
				return 0
			fi
		done
	done
	echo 'Bundled Wine unavailable. Check the selected Proton installation.'
	return 1
}

wine_version()
{
	if command -v wine >/dev/null 2>&1 &&
	    version=$(LC_ALL=C WINEDEBUG=-all probe 5 wine --version 2>/dev/null); then
		case "$version" in
		wine-[0-9]*) printf 'Standalone Wine reports %s\n' "$version"; return 0 ;;
		esac
	fi
	echo 'Standalone Wine did not report a version. Check wine --version in the guest.'
	return 1
}

vulkan_loader()
{
	# Check the ELF class before asking the matching glibc interpreter
	# to resolve the loader's dependencies. No Steam client code runs.
	case "$1" in
	32) header=7f454c460101 ;;
	64) header=7f454c460201 ;;
	esac
	for file in "$2" "$3"; do
		if [ ! -f "$file" ] || [ ! -r "$file" ] ||
		    [ "$(od -An -tx1 -N6 "$file" | tr -d '[:space:]')" != "$header" ]; then
			printf 'Expected a %s-bit ELF file at %s. Check %s in the guest.\n' "$1" "$file" "$4"
			return 1
		fi
	done
	if [ -x "$2" ] && listing=$(LC_ALL=C probe 5 "$2" --list "$3" 2>&1); then
		case "$listing" in
		''|*'not found'*) ;;
		*) printf '%s-bit Vulkan loader dependencies resolved\n' "$1"; return 0 ;;
		esac
	fi
	printf '%s-bit loader check failed. Check %s and its dependencies.\n' "$1" "$4"
	return 1
}

if [ "${1:-}" = check ]; then
	shift
	require_gpu=no
	require_proton=no
	require_steam=no
	require_wine=no
	while [ "$#" -gt 0 ]; do
		case "$1" in
		--require-gpu) require_gpu=yes ;;
		--require-proton) require_proton=yes ;;
		--require-steam) require_steam=yes ;;
		--require-wine) require_wine=yes ;;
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
	if [ "$require_steam" = yes ]; then
		steam=$(command -v steam || :)
		if [ -f "$steam" ] && [ -x "$steam" ]; then
			printf 'Steam launcher found at %s\n' "$steam"
		else
			echo 'Steam launcher unavailable. Check the steam package in the guest.'
			failed=1
		fi
		vulkan_loader 32 /lib/ld-linux.so.2 /usr/lib32/libvulkan.so.1 \
		    'lib32-glibc and lib32-vulkan-icd-loader' || failed=1
		vulkan_loader 64 /lib64/ld-linux-x86-64.so.2 /usr/lib/libvulkan.so.1 \
		    'glibc and vulkan-icd-loader' || failed=1
		echo 'The Steam client, 32-bit GPU driver and game rendering still need separate tests.'
	fi
	if [ "$require_wine" = yes ]; then
		wine_version || failed=1
	fi
	if runner_available; then
		printf 'Proton runner found at %s\n' "$runner"
		if [ "$require_proton" = yes ]; then
			bundled_wine || failed=1
		fi
	else
		printf 'Proton runner unavailable at %s\n' "$runner"
		[ "$require_proton" = no ] || failed=1
	fi
	if [ "$require_proton" = yes ] && ! command -v umu-run >/dev/null 2>&1; then
		echo 'Install the UMU launcher in this guest for non-Steam Proton games.'
		failed=1
	fi
	command -v vulkaninfo >/dev/null 2>&1 ||
	    fail 'Install vulkan-tools in this guest to check Vulkan devices'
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
		# A virtual device can identify a software backend in its
		# driver details. Keep that evidence local to its GPU entry.
		function finish() {
			if (software || type == "cpu") cpu++
			else if (type == "gpu") gpu++
			else if (type == "virtual") virtual++
			else if (type == "other") other++
			software = 0
			type = ""
		}
		/^[[:space:]]*GPU[0-9]+:/ { finish(); next }
		/^[[:space:]]*(deviceName|driverName|driverID)[[:space:]]*=/ {
			if (tolower($0) ~ /llvmpipe|lavapipe|swiftshader|softpipe/) software = 1
		}
		/^[[:space:]]*deviceType[[:space:]]*=/ {
			if (type != "") finish()
			sub(/^[^=]*=[[:space:]]*/, "")
			if ($1 ~ /^(VK_)?PHYSICAL_DEVICE_TYPE_(DISCRETE|INTEGRATED)_GPU$/) type = "gpu"
			else if ($1 ~ /^(VK_)?PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU$/) type = "virtual"
			else if ($1 ~ /^(VK_)?PHYSICAL_DEVICE_TYPE_CPU$/) type = "cpu"
			else type = "other"
		}
		END {
			finish()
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
		echo 'Check the VM graphics device and install its matching guest driver.'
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
