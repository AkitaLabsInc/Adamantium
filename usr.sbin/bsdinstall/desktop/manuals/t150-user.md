# T150 Wheel Driver · User manual

## Match the wheel to a game

1. Open **Workstation Settings → Akita Labs → T150 Wheel Driver**.
   Check **Wheel unit** before making changes. Note your current
   settings so you can restore them.
2. Select a **Preset** such as **sim**, **arcade** or **rally**.
   Choose **Apply preset**. Check the resulting values before tuning.
3. Set **Rotation range** to match the steering angle in the game.
   Start at 900° if the game supports it. The lower limit is 270°.
   The T150 supports up to 1080° and the TMX up to 900°.
4. Choose **Apply wheel settings** after manual edits. Change one
   setting at a time and check steering and pedal assignments in the game.

## Adjust the feel

- **Overall gain** scales force intensity. Start low.
- **Autocenter strength** controls the return to center. Use **Autocenter
  lock** to keep hardware centering active while a game uses the wheel.
  Gain and centering range from 0 to 65535.
- **Spring level** and **Damper level** scale their respective effects
  from 0 to 100 percent.

## Check the driver

**The wheel will move.** Secure the base, clear the wheel's path and
keep hands away. Select **Test force feedback**, then **Stop test**
to end the motion. Stop the test before leaving the page.

The driver test exercises the wheel directly. Standard FreeBSD lacks
in-game force feedback through evdev. Steering and pedals can still work
when a game provides no force effects.

To read the current values for unit 0, run `/usr/local/sbin/ht150ctl 0`.
Substitute the unit shown in Settings if you have more than one wheel.
