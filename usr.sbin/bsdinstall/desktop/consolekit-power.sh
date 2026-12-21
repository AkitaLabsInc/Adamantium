#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Invoked by the authenticated ConsoleKit2 power menu.
# A separate administrator-authorized action coordinates guest shutdown.
case "${0##*/}" in
ck-system-suspend) exec /usr/local/sbin/desktopctl sleep ;;
ck-system-hibernate) exec /usr/local/sbin/desktopctl hibernate ;;
*) exit 64 ;;
esac
