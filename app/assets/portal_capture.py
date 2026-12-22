"""One window-only XDG ScreenCast session. Uses the system Python/GStreamer."""
import mmap
import os
import sys
import time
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


def pipeline_for(source, width, height, left, top, rate=None):
    limit = f"videorate drop-only=true max-rate={rate} ! " if rate else ""
    pipeline = Gst.parse_launch(
        f"{source} ! {limit}videoscale ! "
        f"video/x-raw,width={width},height={height},pixel-aspect-ratio=1/1 ! "
        f"videocrop left={left} top={top} ! videoconvert ! video/x-raw,format=BGRx ! "
        "appsink name=frames drop=true max-buffers=1 sync=false enable-last-sample=false")
    frames = pipeline.get_by_name("frames")
    arrivals = {}

    def arrived(_pad, info):
        buf = info.get_buffer()
        if buf is not None:
            arrivals[buf.pts] = time.monotonic()
            if len(arrivals) > 32:
                for old in sorted(arrivals, key=arrivals.get)[:16]:
                    arrivals.pop(old, None)
        return Gst.PadProbeReturn.OK

    frames.get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, arrived)
    return pipeline, frames, arrivals


def fresh_sample(frames, arrivals, since, wait):
    """The newest sample that reached the sink after `since`. Older ones are a picture of the past."""
    deadline = time.monotonic() + wait
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        sample = frames.try_pull_sample(int(left * Gst.SECOND))
        if sample is None:
            return None
        if arrivals.get(sample.get_buffer().pts, 0.0) >= since:
            return sample


def on_demand(source, width, height, left, top, shared, commands):
    """gamescope draws an extra frame for the stream at every refresh while the stream runs.
    Run it only for each requested frame. If it does not resume, fall back to a running stream.
    Only a frame that arrived after the request is reported: a held or queued one shows the past."""
    pipeline, frames, arrivals = pipeline_for(source, width, height, left, top)
    misses, running = 0, False
    served = fresh = 0
    try:
        pipeline.set_state(Gst.State.PLAYING)
        for command in commands:
            if command == "pause\n":
                pipeline.set_state(Gst.State.PAUSED)
                continue
            asked = time.monotonic()
            if running:
                pipeline.set_state(Gst.State.PLAYING)
                sample = fresh_sample(frames, arrivals, asked - .2, .25)
            else:
                pipeline.set_state(Gst.State.PLAYING)
                sample = fresh_sample(frames, arrivals, asked, .25 if served else 1)
                misses = 0 if sample is not None else misses + 1
                if misses >= 3:
                    running = True
                    pipeline.set_state(Gst.State.NULL)
                    pipeline, frames, arrivals = pipeline_for(source, width, height, left, top, rate=15)
                    pipeline.set_state(Gst.State.PLAYING)
                else:
                    pipeline.set_state(Gst.State.PAUSED)
            served += 1
            if sample is None:
                if frames.is_eos() or pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR):
                    raise RuntimeError("Zakończono strumień PipeWire.")
                print("wait", flush=True)
                continue
            buf = sample.get_buffer()
            ok, data = buf.map(Gst.MapFlags.READ)
            if not ok:
                raise RuntimeError("Nie udało się odczytać klatki PipeWire.")
            try:
                if data.size != len(shared):
                    raise RuntimeError("Niezgodny rozmiar klatki PipeWire.")
                shared[:] = data.data
            finally:
                buf.unmap(data)
            fresh += 1
            print("ok", flush=True)
    finally:
        pipeline.set_state(Gst.State.NULL)
        if os.environ.get("SPOLSZCZENIE_DEBUG"):
            print(f"PipeWire: {fresh} świeżych z {served} próśb o klatkę, strumień "
                  f"{'cały czas włączony' if running else 'włączany na każdą klatkę'}", file=sys.stderr, flush=True)


def stream(source, width, height, left, top, shared, commands, rate=6):
    pipeline = Gst.parse_launch(
        f"{source} ! videorate drop-only=true max-rate={rate} ! videoscale ! "
        f"video/x-raw,width={width},height={height},pixel-aspect-ratio=1/1 ! "
        f"videocrop left={left} top={top} ! videoconvert ! video/x-raw,format=BGRx ! "
        "appsink name=frames drop=true max-buffers=1 sync=false enable-last-sample=false")
    frames = pipeline.get_by_name("frames")
    try:
        pipeline.set_state(Gst.State.PLAYING)
        for command in commands:
            if command == "pause\n":
                pipeline.set_state(Gst.State.PAUSED)
                continue
            pipeline.set_state(Gst.State.PLAYING)
            sample = frames.try_pull_sample(Gst.SECOND // 2)
            if sample is None:
                if frames.is_eos() or pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR):
                    raise RuntimeError("Zakończono strumień PipeWire.")
                print("wait", flush=True)
                continue
            buf = sample.get_buffer()
            ok, data = buf.map(Gst.MapFlags.READ)
            if not ok:
                raise RuntimeError("Nie udało się odczytać klatki PipeWire.")
            try:
                if data.size != len(shared):
                    raise RuntimeError("Niezgodny rozmiar klatki PipeWire.")
                shared[:] = data.data
            finally:
                buf.unmap(data)
            print("ok", flush=True)
    finally:
        pipeline.set_state(Gst.State.NULL)


if __name__ == "__main__":
    try:
        Gst.init(None)
        fd, width, height, left, top = map(int, sys.argv[1:6])
        with mmap.mmap(fd, 0) as shared:
            if len(sys.argv) > 6:
                on_demand(node_source(sys.argv[6]), width, height, left, top, shared, sys.stdin)
            else:
                stream(open_window(Gio.bus_get_sync(Gio.BusType.SESSION)), width, height, left, top, shared, sys.stdin)
    except Exception as exc:
        print("error " + str(exc).splitlines()[0][:240], flush=True)
        sys.exit(1)
