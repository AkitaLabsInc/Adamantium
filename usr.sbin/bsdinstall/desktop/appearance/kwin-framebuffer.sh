#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# KWin's GL thumbnails require a nonzero refresh rate. Only change KWin's
# Qt Quick backend. The compositor and applications keep their own settings.
export QT_QUICK_BACKEND=software
exec /usr/local/bin/kwin_x11 "$@"
