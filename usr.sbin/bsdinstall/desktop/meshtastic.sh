#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Install and retain a private Meshtastic CLI environment for offline use.
set -eu
export PIPX_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/freebsd-desktop/pipx"
export PIPX_BIN_DIR="$PIPX_HOME/bin"
client="$PIPX_BIN_DIR/meshtastic"

if [ ! -x "$client" ]; then
	/usr/local/bin/python3 -m pipx install 'meshtastic[cli]'
fi
if [ "${1:-}" = --update-client ]; then
	exec /usr/local/bin/python3 -m pipx upgrade meshtastic
fi
exec "$client" "$@"
