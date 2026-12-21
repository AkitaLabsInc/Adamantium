#!/bin/sh
# SPDX-License-Identifier: BSD-2-Clause
# Select a compatible Plasma package set and initial session using the
# installer's package repository and intended DRM configuration.

select_plasma()
{
	local flavor session drm_expected arch plasma
	flavor=$1
	session=$2
	drm_expected=$3
	arch=$4
	plasma=plasma6
	if [ "$flavor" = lts ] || { [ "$flavor" = auto ] && [ "$session" = x11 ]; } ||
	    { [ "$flavor" = auto ] &&
	    in_target /usr/sbin/pkg info -e plasma6lts-plasma >/dev/null 2>&1; }; then
		plasma=plasma6lts
	elif [ "$flavor" = auto ] && [ "$session" = auto ] && [ "$drm_expected" = no ] &&
	    ! in_target /usr/sbin/pkg info -e plasma6-plasma >/dev/null 2>&1; then
		in_target /usr/sbin/pkg search -q -S name -e plasma6lts-plasma >/dev/null 2>&1 ||
		    fail 'Plasma LTS packages are required for an X11 desktop without DRM'
		plasma=plasma6lts
		session=x11
	elif [ "$flavor" = auto ] && [ "$arch" = aarch64 ] &&
	    ! in_target /usr/sbin/pkg info -e plasma6-plasma >/dev/null 2>&1 &&
	    in_target /usr/sbin/pkg search -q -S name -e plasma6lts-plasma >/dev/null 2>&1; then
		plasma=plasma6lts
	fi
	if [ "$session" = auto ] && [ "$drm_expected" = no ]; then
		[ "$plasma" = plasma6lts ] || fail 'current Plasma requires DRM; select Plasma LTS/X11 or a supported graphics driver'
		session=x11
	fi
	if [ "$session" = x11 ] && [ "$plasma" != plasma6lts ]; then
		fail 'choose Plasma LTS for an X11 login session'
	fi
	printf '%s %s\n' "$plasma" "$session"
}
