# T150 Wheel Driver · Setup

The Adamantium driver supports Thrustmaster T150 and TMX wheels. Plan
for a restart. Keep the wheel disconnected while preparing the system.

## Check the system and install

1. In Konsole, run `sysctl -n kern.osreldate` and
   `sysctl -n hw.usb.usbhid.enable`. The first value must match the
   bundled driver build (`1600033` on R40). The second should be `1`.
2. Open **Workstation Settings → Akita Labs → T150 Wheel Driver**.
   Choose **Install…** and approve the request. If installation reports
   a kernel mismatch, ask the administrator for a matching Adamantium
   driver. If USB HID support is off, have it enabled and restart
   before retrying.
3. Save your work and restart Adamantium after installation.

## Connect the wheel

Secure the base and connect the pedals before connecting the wheel
to the computer. The wheel can turn automatically during calibration.
**Keep hands, feet and loose objects clear until calibration finishes.**
Follow the mounting, power and calibration instructions for your model
in the [T150 manual](https://ts.thrustmaster.com/download/accessories/Manuals/T150/T150_Manual.pdf#page=13)
or [TMX manual](https://ts.thrustmaster.com/download/accessories/Manuals/TMX/TMX_Manual.pdf#page=13).

## Verify detection

Reopen the Akita Labs page. Under **Wheel unit**, select your wheel.
Check **Firmware** and **Maximum rotation**. If there is no unit, confirm
the restart, power and USB connection. Check `sysctl dev.ht150` in
Konsole. If no wheel appears there, resolve detection before adjusting
a game.

To remove the driver, exit games, choose **Uninstall…** and restart
to unload the module.
