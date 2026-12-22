#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Check both channels through FreeBSD USB Audio and a private QEMU WAV sink."""

import array
from pathlib import Path
import shutil
import sys
import struct

import nested_guest


HOST = r"""#!/bin/sh
set -eu
test -f /root/workstation-iso-test
kldload -n snd_uaudio
for i in $(jot 60); do
    if test -c /dev/dsp0; then break; fi
    sleep 0.2
done
sh /mnt/desktopctl.sh audio-devices > /tmp/report
cat /tmp/report
grep -F "dev.pcm.0.%parent: uaudio" /tmp/report
cp /mnt/usb_pcm /tmp/usb_pcm
chmod 0500 /tmp/usb_pcm
/tmp/usb_pcm
"""


def verify(path):
    # QEMU can leave both RIFF lengths zero when the VM powers off.
    # Accept that streaming header only for the exact PCM layout requested.
    raw = path.read_bytes()
    header = struct.unpack_from("<4sI8sIHHIIHH4sI", raw)
    expected = (b"WAVEfmt ", 16, 1, 2, 48000, 192000, 4, 16, b"data")
    if (header[0] != b"RIFF" or header[2:-1] != expected or len(raw) % 4 or
            (header[1], header[-1]) not in ((0, 0), (len(raw) - 8, len(raw) - 44))):
        raise RuntimeError("unexpected USB audio sink format")
    samples = array.array("h", raw[44:])
    if sys.byteorder == "big":
        samples.byteswap()
    for i, hz in enumerate((375, 750)):
        # Ignore silence before and after playback. Count positive-going
        # crossings over the active frames independently for each channel.
        channel = [x for x in samples[i::2] if abs(x) > 128]
        if len(channel) < 90000:
            raise RuntimeError(f"missing USB channel {i}, received {len(channel)} active samples")
        rate = sum(a < 0 < b for a, b in zip(channel, channel[1:])) * 48000 / len(channel)
        print(f"USB channel {i}, {len(channel)} active frames, {rate:.2f} Hz")
        if abs(hz - rate) > hz * 0.02:
            raise RuntimeError("USB playback channel mismatch")


def main():
    parser = nested_guest.options(__doc__, linux=False)
    parser.add_argument("--probe", type=Path, required=True, help="FreeBSD usb_pcm executable")
    args = parser.parse_args()
    _, payload = nested_guest.prepare(parser, args, HOST)
    shutil.copyfile(args.probe, payload / "usb_pcm")
    root = Path(__file__).resolve().parents[3]
    shutil.copyfile(root / "usr.sbin/bsdinstall/desktop/desktopctl.sh", payload / "desktopctl.sh")
    sink = payload.parent / "audio.wav"
    args.test_devices = ["-audiodev", f"wav,id=test,path={sink},out.frequency=48000,out.channels=2",
                         "-device", "qemu-xhci,id=xhci", "-device", "usb-audio,bus=xhci.0,audiodev=test"]
    nested_guest.run(args)
    verify(sink)


if __name__ == "__main__":
    main()
