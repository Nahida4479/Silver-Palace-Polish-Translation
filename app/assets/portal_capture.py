"""One window-only XDG ScreenCast session. Uses the system Python/GStreamer."""
import mmap
import os
import sys
import uuid

import gi
gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
from gi.repository import Gio, GLib, Gst, GstApp

BUS = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
CAST = "org.freedesktop.portal.ScreenCast"
V = GLib.Variant


def request(bus, method, signature, args, **options):
    token = "sp" + uuid.uuid4().hex
    options["handle_token"] = V("s", token)
    sender = bus.get_unique_name()[1:].replace(".", "_")
    path = f"{PATH}/request/{sender}/{token}"
    loop = GLib.MainLoop()
    reply = []

    def response(conn, owner, obj, interface, signal, params):
        reply.append(params.unpack())
        loop.quit()

    sub = bus.signal_subscribe(BUS, "org.freedesktop.portal.Request", "Response",
                               path, None, Gio.DBusSignalFlags.NONE, response)
    try:
        bus.call_sync(BUS, PATH, CAST, method, V(signature, (*args, options)),
                      None, Gio.DBusCallFlags.NONE, 10000, None)
        loop.run()
    finally:
        bus.signal_unsubscribe(sub)
    code, result = reply[0]
    if code:
        raise RuntimeError("Anulowano wybór okna lub portal odmówił dostępu.")
    return result


def open_window(bus):
    session = request(bus, "CreateSession", "(a{sv})", (),
                      session_handle_token=V("s", "sp" + uuid.uuid4().hex))["session_handle"]
    request(bus, "SelectSources", "(oa{sv})", (session,), types=V("u", 2),
            multiple=V("b", False), cursor_mode=V("u", 1))
    streams = request(bus, "Start", "(osa{sv})", (session, ""))["streams"]
    node, props = streams[0]
    if props.get("source_type", 2) != 2:
        raise RuntimeError("Wybierz tylko okno Silver Palace.")
    result, descriptors = bus.call_with_unix_fd_list_sync(
        BUS, PATH, CAST, "OpenPipeWireRemote", V("(oa{sv})", (session, {})),
        None, Gio.DBusCallFlags.NONE, 5000, None, None)
    fd = descriptors.get(result.unpack()[0])
    return f"pipewiresrc fd={fd} path={int(node)}"


def node_source(node):
    """gamescope shares its picture on PipeWire without the portal."""
    return f"pipewiresrc path={int(node)}" if node.isdigit() else f"pipewiresrc target-object={node}"


def stream(source, width, height, left, top, shared, commands, rate=6, repeat=False):
    pipeline = Gst.parse_launch(
        f"{source} ! videorate drop-only=true max-rate={rate} ! videoscale ! "
        f"video/x-raw,width={width},height={height},pixel-aspect-ratio=1/1 ! "
        f"videocrop left={left} top={top} ! videoconvert ! video/x-raw,format=BGRx ! "
        "appsink name=frames drop=true max-buffers=1 sync=false enable-last-sample=false")
    frames = pipeline.get_by_name("frames")
    held = False
    try:
        pipeline.set_state(Gst.State.PLAYING)
        for command in commands:
            if command == "pause\n":
                pipeline.set_state(Gst.State.PAUSED)
                continue
            pipeline.set_state(Gst.State.PLAYING)
            sample = frames.try_pull_sample(Gst.SECOND // (20 if held else 2))
            if sample is None:
                if frames.is_eos() or pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR):
                    raise RuntimeError("Zakończono strumień PipeWire.")
                print("ok" if held else "wait", flush=True)
                continue
            buf = sample.get_buffer()
            ok, data = buf.map(Gst.MapFlags.READ)
            if not ok:
                raise RuntimeError("Nie udało się odczytać klatki PipeWire.")
            try:
                if data.size != len(shared):
                    raise RuntimeError("Niezgodny rozmiar klatki PipeWire.")
                shared[:] = data.data
                held = repeat
            finally:
                buf.unmap(data)
            print("ok", flush=True)
    finally:
        pipeline.set_state(Gst.State.NULL)


if __name__ == "__main__":
    try:
        Gst.init(None)
        fd, width, height, left, top = map(int, sys.argv[1:6])
        if len(sys.argv) > 6:
            source, options = node_source(sys.argv[6]), {"rate": 15, "repeat": True}
        else:
            source, options = open_window(Gio.bus_get_sync(Gio.BusType.SESSION)), {}
        with mmap.mmap(fd, 0) as shared:
            stream(source, width, height, left, top, shared, sys.stdin, **options)
    except Exception as exc:
        print("error " + str(exc).splitlines()[0][:240], flush=True)
        sys.exit(1)
