#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Capture a Wayland or X11 desktop through its ScreenCast portal."""

import argparse
import os
import secrets
import subprocess
import sys

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstVideo", "1.0")
from gi.repository import Gio, GLib, Gst, GstVideo


PORTAL = "org.freedesktop.portal.Desktop"
OBJECT = "/org/freedesktop/portal/desktop"
SCREENCAST = "org.freedesktop.portal.ScreenCast"
REQUEST = "org.freedesktop.portal.Request"


def variant(signature, value):
    return GLib.Variant(signature, value)


def request(bus, method, signature, prefix, options):
    token = "vmframe_" + secrets.token_hex(16)
    sender = bus.get_unique_name().lstrip(":").replace(".", "_")
    path = f"{OBJECT}/request/{sender}/{token}"
    options = {**options, "handle_token": variant("s", token)}
    loop = GLib.MainLoop()
    responses = []

    def response(_bus, _sender, _path, _interface, _signal, params, _data):
        responses.append(params.unpack())
        loop.quit()

    subscription = bus.signal_subscribe(PORTAL, REQUEST, "Response", path, None,
                                        Gio.DBusSignalFlags.NONE, response, None)

    def timed_out():
        loop.quit()
        return GLib.SOURCE_CONTINUE

    timer = GLib.timeout_add_seconds(120, timed_out)
    try:
        reply = bus.call_sync(PORTAL, OBJECT, SCREENCAST, method,
                              variant(signature, (*prefix, options)),
                              GLib.VariantType.new("(o)"), Gio.DBusCallFlags.NONE,
                              10000, None)
        if reply.unpack()[0] != path:
            raise RuntimeError("Portal returned an unexpected request path")
        if not responses:
            loop.run()
        if not responses:
            bus.call_sync(PORTAL, path, REQUEST, "Close", None, None,
                          Gio.DBusCallFlags.NONE, 2000, None)
            raise RuntimeError("Desktop capture selection timed out")
        code, values = responses[0]
        if code:
            raise RuntimeError("Desktop capture was cancelled or denied")
        return values
    finally:
        GLib.source_remove(timer)
        bus.signal_unsubscribe(subscription)


def capture(bus, session, args):
    request(bus, "SelectSources", "(oa{sv})", (session,), {
        "types": variant("u", 1), "multiple": variant("b", False),
    })
    selection = request(bus, "Start", "(osa{sv})", (session, ""), {})
    streams = selection.get("streams", [])
    if len(streams) != 1:
        raise RuntimeError("Select one monitor for shared display capture")
    node, properties = streams[0]
    reply, fds = bus.call_with_unix_fd_list_sync(
        PORTAL, OBJECT, SCREENCAST, "OpenPipeWireRemote",
        variant("(oa{sv})", (session, {})), GLib.VariantType.new("(h)"),
        Gio.DBusCallFlags.NONE, 10000, None, None)
    fd = fds.get(reply.unpack()[0])
    pipeline = None
    publisher = None
    try:
        Gst.init(None)
        pipeline = Gst.parse_launch(
            "pipewiresrc name=source ! queue max-size-buffers=1 "
            "max-size-bytes=0 max-size-time=0 leaky=downstream ! "
            "videoconvert ! videoscale ! videorate drop-only=true ! "
            f"video/x-raw,format=BGRA,width={args.width},height={args.height},"
            f"framerate={args.fps}/1 ! appsink name=sink max-buffers=1 drop=true sync=false")
        source = pipeline.get_by_name("source")
        source.set_property("fd", fd)
        if "pipewire-serial" in properties and source.find_property("target-object"):
            source.set_property("target-object", str(properties["pipewire-serial"]))
        else:
            source.set_property("path", str(node))
        sink = pipeline.get_by_name("sink")
        publisher = subprocess.Popen(
            [args.publisher, "publish", args.region, str(args.mib),
             str(args.width), str(args.height)], stdin=subprocess.PIPE, bufsize=0)
        if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            raise RuntimeError("Could not start PipeWire capture")
        while publisher.poll() is None:
            msg = pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
            if msg is not None:
                if msg.type == Gst.MessageType.ERROR:
                    error, _ = msg.parse_error()
                    raise RuntimeError(str(error))
                break
            sample = sink.emit("try-pull-sample", 500 * Gst.MSECOND)
            if sample is None:
                continue
            buffer = sample.get_buffer()
            info = GstVideo.VideoInfo.new_from_caps(sample.get_caps())
            meta = GstVideo.buffer_get_video_meta(buffer)
            stride = meta.stride[0] if meta else info.stride[0]
            offset = meta.offset[0] if meta else info.offset[0]
            row = args.width * 4
            ok, mapping = buffer.map(Gst.MapFlags.READ)
            if not ok:
                raise RuntimeError("Cannot map captured video buffer")
            try:
                if (stride < row or offset < 0 or
                        offset + (args.height - 1) * stride + row > mapping.size):
                    raise RuntimeError("Invalid captured video stride")
                data = memoryview(mapping.data)
                if stride == row:
                    write_all(publisher.stdin, data[offset:offset + row * args.height])
                else:
                    for y in range(args.height):
                        start = offset + y * stride
                        write_all(publisher.stdin, data[start:start + row])
            finally:
                buffer.unmap(mapping)
        if publisher.poll() not in (None, 0):
            raise RuntimeError("Shared-frame producer exited")
    finally:
        if pipeline is not None:
            pipeline.set_state(Gst.State.NULL)
        os.close(fd)
        if publisher is not None:
            publisher.stdin.close()
            try:
                publisher.wait(timeout=3)
            except subprocess.TimeoutExpired:
                publisher.terminate()
                publisher.wait()


def write_all(stream, data):
    while data:
        written = stream.write(data)
        if written is None or written <= 0:
            raise OSError("Shared producer pipe closed")
        data = data[written:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("region", help="guest IVSHMEM resource2 or resource2_wc")
    parser.add_argument("mib", type=int)
    parser.add_argument("width", type=int)
    parser.add_argument("height", type=int)
    parser.add_argument("--fps", type=int, default=60)
    parser.add_argument("--publisher", default="vmframe")
    args = parser.parse_args()
    if (not 1 <= args.mib <= 512 or args.mib & (args.mib - 1) or
            not 1 <= args.width <= 3840 or not 1 <= args.height <= 2160 or
            not 1 <= args.fps <= 240 or
            args.width * args.height * 4 > (args.mib * 1024 ** 2 - 4096) // 2 - 64):
        parser.error("invalid resolution, region size or refresh rate")
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    session = None
    try:
        state = request(bus, "CreateSession", "(a{sv})", (), {
            "session_handle_token": variant("s", "vmframe_" + secrets.token_hex(16)),
        })
        session = state["session_handle"]
        capture(bus, session, args)
    except (GLib.Error, OSError, RuntimeError, KeyError) as exc:
        print(f"vmframe-capture: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    finally:
        if session:
            try:
                bus.call_sync(PORTAL, session, "org.freedesktop.portal.Session",
                              "Close", None, None, Gio.DBusCallFlags.NONE, 2000, None)
            except GLib.Error:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
