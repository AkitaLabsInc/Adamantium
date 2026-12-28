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
