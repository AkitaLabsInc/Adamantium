# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the installed settings window in the disposable Plasma session."""

from pathlib import Path
import runpy
import sys
import time


def main():
    marker = Path.home() / sys.argv[1]
    settings = runpy.run_path("/usr/local/bin/desktop-settings")
    app = settings["settings_application"]()
    window = settings["Workstation"]("hardware")
    window.show()
    fields = window.hardware_fields

    def wait(check, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if check():
                return
            time.sleep(0.03)
        raise RuntimeError("Timed out waiting for the hardware page")

    wait(lambda: window.hardware and window.inventory, 20)
    # Older test ISOs predate the network panels. Exercise the installed
    # navigation and its live inventory without making privileged changes.
    if "vpn" in settings.get("PAGES", ()):
        pages = settings["PAGES"]
        for index, name in enumerate(pages):
            window.navigation.setCurrentRow(index)
            app.processEvents()
            if window.tabs.currentIndex() != index or not window.tabs.currentWidget().isVisible():
                raise RuntimeError(f"Could not display the {name} settings page")
            if name == "network" and hasattr(window, "back"):
                for key in ("link", "router", "dns"):
                    value = window.fields[key]
                    if value.heightForWidth(value.width()) > value.height():
                        raise RuntimeError(f"Clipped network status in {key}")
        window.show_setting("WireGuard")
        if (window.tabs.currentIndex() != pages.index("vpn") or
                not window.add_wg.isEnabled() or not window.import_vpn.isEnabled()):
            raise RuntimeError("The VPN controls are unavailable")
        if hasattr(window, "back"):
            window.search.setText("wifi")
            window.find_setting()
            for button, expected in ((window.back, "vpn"), (window.forward, "network")):
                button.click()
                app.processEvents()
                if window.tabs.currentIndex() != pages.index(expected):
                    raise RuntimeError(f"History did not return to {expected}")
            window.show_setting("Appearance")
            if "appearance" in pages:
                if window.tabs.currentIndex() != pages.index("appearance"):
                    raise RuntimeError("Could not open Appearance from Settings")
                catalog = Path("/usr/local/share/adamantium/themes")
                names = {row.split("|", 1)[0] for row in catalog.read_text().splitlines() if row}
                shown = set(window.gallery.cards)
                if not names or shown != names:
                    raise RuntimeError(f"Theme gallery mismatch. Expected {names}, found {shown}")
            for label, module in (("Displays", "kcm_kscreen"),
                                  ("Keyboard shortcuts", "kcm_keys")):
                window.show_setting(label)
                if window.tabs.currentIndex() != pages.index("system"):
                    raise RuntimeError(f"Missing link to {module}")
            print("SETTINGS_HISTORY_PASSED", flush=True)
        if hasattr(window, "show_help"):
            from PyQt6.QtWidgets import QComboBox, QTextBrowser
            from PyQt6.QtCore import QTimer

            for term, page in (("Jails", "system"), ("Network speed", "network"),
                               ("BLE", "network"), ("Rollback", "control"),
                               ("System Monitor", "system"), ("PipeWire", "sound")):
                window.show_setting(term)
                app.processEvents()
                if window.tabs.currentIndex() != pages.index(page):
                    raise RuntimeError(f"Misrouted search result for {term}")

            topics = []

            def inspect_help():
                dialog = app.activeModalWidget()
                if dialog:
                    try:
                        selector = dialog.findChild(QComboBox)
                        article = dialog.findChild(QTextBrowser)
                        if selector and article and selector.currentText() == "Sound":
                            for i in range(selector.count()):
                                selector.setCurrentIndex(i)
                                if article.toPlainText().strip():
                                    topics.append(selector.currentText())
                    finally:
                        dialog.reject()

            QTimer.singleShot(250, inspect_help)
            window.show_help()
            if topics != [window.sections.itemText(i) for i in range(len(pages))]:
                raise RuntimeError("Missing Workstation help topics")
            if not window.apply_quantum.isEnabled():
                raise RuntimeError("No PipeWire session override control")
            if window.ethernet.count():
                window.refresh()
                window.refresh()
                wait(lambda: not window.refresh_pending and
                     window.fields["traffic"].text().startswith("Down "), 30)
                print("LINK_SAMPLE_PASSED", flush=True)
            print("SETTINGS_GUIDE_PASSED", len(topics), flush=True)
        window.tabs.setCurrentIndex(pages.index("hardware"))
        app.processEvents()
    for field, expected in (("platform", "UEFI"), ("ports", "xhci"), ("ports", "Tablet")):
        if expected not in fields[field].text():
            raise RuntimeError(f"Missing {expected} in {field}")
    if not window.test_vulkan.isEnabled() or not window.linux_check.isEnabled():
        raise RuntimeError("The expected graphics or Linux runtime check is unavailable")
    window.test_vulkan.click()
    window.linux_check.click()
    wait(lambda: window.test_vulkan.isEnabled() and window.linux_check.isEnabled(), 60)
    # The standard QEMU VGA fixture has no graphics acceleration.
    if "Software rendering" not in fields["vulkan"].text():
        raise RuntimeError("The host software renderer was not identified")
    summary = fields["compatibility"].text()
    if "5 of 5" not in summary or "No Vulkan GPU detected" not in summary:
        raise RuntimeError(f"Unexpected Linux runtime report {summary!r}")
    print("HW_SHOWN", flush=True)
    wait(marker.exists, 45)
    if not window.close():
        raise RuntimeError("Settings failed to close")


if __name__ == "__main__":
    main()
