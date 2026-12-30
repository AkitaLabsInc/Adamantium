SUBDIR=	distextract distfetch include partedit runconsoles scripts
SUBDIR_PARALLEL=
SUBDIR_DEPEND_distextract = include
SUBDIR_DEPEND_distfetch = include
SUBDIR_DEPEND_partedit = include
SCRIPTS= bsdinstall
MAN= bsdinstall.8
PACKAGE=	bsdinstall

SCRIPTS+=	startbsdinstall
SCRIPTSDIR_startbsdinstall=	${LIBEXECDIR}/bsdinstall

UPDATE_DEPENDFILE= no

FILESDIR=	${SHAREDIR}/bsdinstall
FILES=		FreeBSD-base.conf
FILESGROUPS=	FILES DESKTOP MANUALS APPEARANCE
DESKTOPDIR=	${SHAREDIR}/bsdinstall/desktop
DESKTOP=	desktop/setup.sh \
		desktop/desktop-packages \
		desktop/desktopctl.sh \
		desktop/desktop-net.sh \
		desktop/meshtastic.sh \
		desktop/desktop-sleep.sh \
		desktop/desktop-pressure.sh \
		desktop/adamantium-tor.sh \
		desktop/desktop-graphics.sh \
		desktop/session.sh \
		desktop/linuxbox.py \
		desktop/linuxbox_apps.py \
		desktop/linuxbox_exchange.py \
		desktop/linuxbox_diagnostics.py \
		desktop/linuxbox-create.sh \
		desktop/linuxbox-net.sh \
		desktop/disks.py \
		desktop/vmcenter.py \
		desktop/vmworkspace.py \
		desktop/vmquick.py \
		desktop/quick-launch.desktop \
		desktop/appimage.desktop \
		desktop/monitor.py \
		desktop/rfbclient.py \
		desktop/sharedframe.py \
		desktop/vmagent.py \
		desktop/vmpressure.py \
		desktop/hostbroker.py \
		desktop/adamantium.py \
		desktop/beupdate.py \
		desktop/packageguard.py \
		desktop/platformfiles.py \
		desktop/zfsmgr.py \
		desktop/vmsleep.py \
		desktop/hoststate.py \
		desktop/desktoptheme.py \
		desktop/themegallery.py \
		desktop/hostsettings.py \
		desktop/wifi-profiles.sh \
		desktop/leaudio.py \
		desktop/desktop-admin.py \
		desktop/browser-action.py \
		desktop/browser.desktop \
		desktop/browserpages.py \
		desktop/falkon-jail.py \
		desktop/falkon-tor.desktop \
		desktop/adamantium-falkon.rules \
		desktop/install-discover.sh \
		desktop/install-package-policy.sh \
		desktop/adamantium-packages.rules \
		desktop/org.adamantium.software.policy \
		desktop/discover.py \
		desktop/portsapps.py \
		desktop/releasecheck.py \
		desktop/plasma-login.py \
		desktop/plasma-select.sh \
		desktop/install-plasma-x11.sh \
		desktop/plasma-x11.sh \
		desktop/plasma-agent-stop.sh \
		desktop/plasma-panel.js \
		desktop/consolekit-power.sh \
		desktop/org.freebsd.desktop.policy \
		desktop/networkpanel.py \
		desktop/adamantium-vpn.desktop \
		desktop/networksettings.py \
		desktop/securedns.py \
		desktop/vpnsettings.py \
		desktop/torsettings.py \
		desktop/mullvadsettings.py \
		desktop/tailscalesettings.py \
		desktop/gnupgsettings.py \
		desktop/akitalabs.py \
		desktop/AKITA-EVALUATION.txt \
		desktop/akitaoffline.py \
		desktop/devices.py \
		desktop/systemmonitor.py \
		desktop/Memory.qml \
		desktop/MemorySample.js \
		desktop/monitor-memory.json \
		desktop/ApplicationGroups.js \
		desktop/Applications.qml \
		desktop/monitor-applications.faceproperties \
		desktop/monitor-applications.json \
		desktop/systemmonitor.desktop \
		desktop/adamantium-network.desktop \
		desktop/adamantium-devices.desktop \
		desktop/adamantium-workstation.desktop \
		desktop/adamantium-appearance.desktop \
		desktop/host-settings.desktop \
		desktop/adamantium.desktop \
		desktop/akita-labs.menu \
		desktop/akita-labs.directory \
		desktop/akita-labs.desktop \
		desktop/akita-wais.desktop \
		desktop/akita-t150.desktop \
		desktop/akita-ospreyvr.desktop \
		desktop/akita-supermodem.desktop \
		desktop/akita-decepticon.desktop \
		desktop/sudo-wheel.conf \
		desktop/nvidia.conf \
		desktop/wifi-loader.conf \
		desktop/pulse.conf \
		desktop/sddm-egl.sh \
		desktop/sddm-shutdown.sh \
		desktop/sddm.conf \
		desktop/kdeglobals \
		desktop/gtk-settings.ini \
		desktop/session.desktop \
		desktop/disks.desktop \
		desktop/bluetooth.desktop \
		desktop/communications.desktop \
		desktop/gaming.desktop \
		desktop/vmcenter.desktop \
		desktop/updates.desktop \
		desktop/README.md \
		desktop/HELP.md \
		desktop/PERFORMANCE.md \
		desktop/TODO.md

MANUALSDIR=	${DESKTOPDIR}/manuals
MANUALS=	desktop/manuals/README.md \
		desktop/manuals/wais-setup.md \
		desktop/manuals/wais-user.md \
		desktop/manuals/ospreyvr-setup.md \
		desktop/manuals/ospreyvr-user.md \
		desktop/manuals/supermodem-setup.md \
		desktop/manuals/supermodem-user.md \
		desktop/manuals/decepticon-setup.md \
		desktop/manuals/decepticon-user.md \
		desktop/manuals/t150-setup.md \
		desktop/manuals/t150-user.md

APPEARANCEDIR=	${DESKTOPDIR}/appearance
APPEARANCE=	desktop/appearance/Adamantium.colors \
		desktop/appearance/AdamantiumLight.colors \
		desktop/appearance/Akita-Logo.png \
		desktop/appearance/akita-decepticon.svg \
		desktop/appearance/akita-ospreyvr.svg \
		desktop/appearance/akita-supermodem.png \
		desktop/appearance/akita-t150-24.png \
		desktop/appearance/akita-t150-48.png \
		desktop/appearance/akita-t150-128.png \
		desktop/appearance/akita-wais.svg \
		desktop/appearance/index-light.theme \
		desktop/appearance/app-icons \
		desktop/appearance/app-icon-credits \
		desktop/appearance/icon-library \
		desktop/appearance/icon-styles \
		desktop/appearance/icons.awk \
		desktop/appearance/preview-Onyx.png \
		desktop/appearance/AdamantiumOnyx-3840x2160.jpg \
		desktop/appearance/themes \
		desktop/appearance/symbols \
		desktop/appearance/settings-icons \
		desktop/appearance/palette.awk \
		desktop/appearance/preview-Original.png \
		desktop/appearance/preview-Ember.png \
		desktop/appearance/preview-Pearl.png \
		desktop/appearance/preview-Veil.png \
		desktop/appearance/preview-Tide.png \
		desktop/appearance/preview-Aurora.png \
		desktop/appearance/preview-Dune.png \
		desktop/appearance/preview-Halo.png \
		desktop/appearance/preview-Bloom.png \
		desktop/appearance/AdamantiumEmber-3840x2160.jpg \
		desktop/appearance/AdamantiumPearl-3840x2160.jpg \
		desktop/appearance/AdamantiumAurora-3840x2160.jpg \
		desktop/appearance/AdamantiumDune-3840x2160.jpg \
		desktop/appearance/AdamantiumHalo-3840x2160.jpg \
		desktop/appearance/AdamantiumBloom-3840x2160.jpg \
		desktop/appearance/camera-web.svg \
		desktop/appearance/camera-photo.svg \
		desktop/appearance/drive-removable-media-usb.svg \
		desktop/appearance/media-flash-sd.svg \
		desktop/appearance/preferences-system-network.svg \
		desktop/appearance/printer.svg \
		desktop/appearance/user-trash.svg \
		desktop/appearance/user-trash-full.svg \
		desktop/appearance/AdamantiumEclipse-1920x1080.jpg \
		desktop/appearance/AdamantiumEclipse-2560x1440.jpg \
		desktop/appearance/AdamantiumEclipse-3840x2160.jpg \
		desktop/appearance/AdamantiumEclipse-7680x4320.jpg \
		desktop/appearance/AdamantiumTide-1920x1080.jpg \
		desktop/appearance/AdamantiumTide-2560x1440.jpg \
		desktop/appearance/AdamantiumTide-3840x2160.jpg \
		desktop/appearance/AdamantiumTide-7680x4320.jpg \
		desktop/appearance/AdamantiumVeil-1920x1080.jpg \
		desktop/appearance/AdamantiumVeil-2560x1440.jpg \
		desktop/appearance/AdamantiumVeil-3840x2160.jpg \
		desktop/appearance/AdamantiumVeil-7680x4320.jpg \
		desktop/appearance/Brightness.qml \
		desktop/appearance/ControlPanel.qml \
		desktop/appearance/Controls.qml \
		desktop/appearance/FalkonStart.qml \
		desktop/appearance/falkon-start.desktop \
		desktop/appearance/QuickLaunch.qml \
		desktop/appearance/Level.qml \
		desktop/appearance/LockWallpaper.qml \
		desktop/appearance/Main.qml \
		desktop/appearance/Signature.qml \
		desktop/appearance/Sound.qml \
		desktop/appearance/Splash.qml \
		desktop/appearance/Window.qml \
		desktop/appearance/Workspace.qml \
		desktop/appearance/adamantium-app.svg \
		desktop/appearance/adamantium-env.sh \
		desktop/appearance/adamantium-launcher.js \
		desktop/appearance/adamantium-search.svg \
		desktop/appearance/adamantium-vm.svg \
		desktop/appearance/adamantium.svg \
		desktop/appearance/kcminputrc \
		desktop/appearance/capture.svg \
		desktop/appearance/controls.json \
		desktop/appearance/defaults \
		desktop/appearance/desktop-layout.js \
		desktop/appearance/dock-pins.js \
		desktop/appearance/desktoptheme.json \
		desktop/appearance/display.svg \
		desktop/appearance/focus.svg \
		desktop/appearance/index.theme \
		desktop/appearance/install.sh \
		desktop/appearance/kcm-about-distrorc \
		desktop/appearance/mimeapps.list \
		desktop/appearance/start.html \
		desktop/appearance/start.js \
		desktop/appearance/brave-search.xml \
		desktop/appearance/bing-search.xml \
		desktop/appearance/krunnerrc \
		desktop/appearance/kscreenlockerrc \
		desktop/appearance/ksplashrc \
		desktop/appearance/kwin-framebuffer.sh \
		desktop/appearance/kwinrc \
		desktop/appearance/lock.json \
		desktop/appearance/metadata.desktop \
		desktop/appearance/metadata.json \
		desktop/appearance/network.desktop \
		desktop/appearance/notifications.svg \
		desktop/appearance/opaque.svg \
		desktop/appearance/org.kde.dolphin.svg \
		desktop/appearance/org.kde.kglobalaccel.service \
		desktop/appearance/panel-state.js \
		desktop/appearance/panel.svg \
		desktop/appearance/plasmadiscover.svg \
		desktop/appearance/plasmanotifyrc \
		desktop/appearance/plasmarc \
		desktop/appearance/popup.svg \
		desktop/appearance/tasks.svg \
		desktop/appearance/preferences-system.svg \
		desktop/appearance/quicklaunch.json \
		desktop/appearance/search.desktop \
		desktop/appearance/start-menu.js \
		desktop/appearance/stop-search.sh \
		desktop/appearance/style.conf \
		desktop/appearance/system-software-update.svg \
		desktop/appearance/theme.conf \
		desktop/appearance/topbar-launchers.js \
		desktop/appearance/trash-panel.js \
		desktop/appearance/utilities-system-monitor.svg \
		desktop/appearance/utilities-terminal.svg \
		desktop/appearance/wifi.svg \
		desktop/appearance/window.json \
		desktop/appearance/workspace.json

# A workstation build can bundle its companion manager from the adjacent
# source checkout. A source-only FreeBSD build remains self-contained.
VM_BHYVE_SRCDIR?=	${SRCTOP:H}/vm-bhyve
.if !empty(VM_BHYVE_SRCDIR) && exists(${VM_BHYVE_SRCDIR}/lib/vm-native) && exists(${VM_BHYVE_SRCDIR}/Makefile)
DESKTOP+=	vm-bhyve-source.tar.gz
CLEANFILES+=	vm-bhyve-source.tar.gz vm-bhyve-source.tar.gz.tmp

vm-bhyve-source.tar.gz: .PHONY
	# Host filesystem attributes can prevent extraction on the target.
	tar --no-xattrs -C "${VM_BHYVE_SRCDIR}" --exclude=__pycache__ --exclude='*.pyc' \
	    -czf ${.TARGET}.tmp Makefile vm vm.8 lib os sample-templates rc.d src ui
	mv ${.TARGET}.tmp ${.TARGET}
.endif

_BRANCH!=	${MAKE} -C ${SRCTOP}/release -V BRANCH
BRANCH?=	${_BRANCH:C/-p[0-9]+$//}
_REVISION!=	${MAKE} -C ${SRCTOP}/release -V REVISION
REVISION?=	${_REVISION}

.if ${BRANCH} == CURRENT || ${BRANCH} == STABLE
KEYSDIR=	pkg
SUBURL=		base_latest
.elif ${BRANCH} == RELEASE
KEYSDIR=	pkgbase-${REVISION:C/\.[0-9]+//}
SUBURL=		base_release_${REVISION:C/[0-9]+\.//}
.elif ${BRANCH:C/[0-9]+$//} == BETA || \
    ${BRANCH:C/[0-9]+$//} == RC
KEYSDIR=	pkgbase-${REVISION:C/\.[0-9]+//}
SUBURL= 	base_release_${REVISION:C/[0-9]+\.//}_${BRANCH:tl}
.else
.warning Invalid branch "${BRANCH}"
KEYSDIR=	pkg
SUBURL=		base_latest
.endif

FreeBSD-base.conf: FreeBSD-base.conf.in
	sed "s|%%SUBURL%%|${SUBURL}|;s|%%KEYSDIR%%|${KEYSDIR}|" < ${.ALLSRC} > ${.TARGET}

.include <bsd.prog.mk>
