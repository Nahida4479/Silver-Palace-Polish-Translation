"""Reports which window KWin has active, so the subtitles can hide when the game is not in front.

Runs with the desktop's own Python and PyGObject. Prints "pid<TAB>caption" on every change
and quits, removing its KWin script, when standard input closes.
"""
import os
import sys
import tempfile

from gi.repository import Gio, GLib

NAME = f"pl.spolszczenie.Focus.p{os.getpid()}"
INTERFACE = """<node><interface name="pl.spolszczenie.Focus"><method name="Active">
<arg type="i" name="pid" direction="in"/><arg type="s" name="caption" direction="in"/>
</method></interface></node>"""
SCRIPT = """
function report(w) {
    callDBus("%s", "/focus", "pl.spolszczenie.Focus", "Active", w ? (w.pid || 0) : 0, w ? String(w.caption || "") : "");
}
if (workspace.windowActivated) {
    workspace.windowActivated.connect(report);
    report(workspace.activeWindow);
} else {
    workspace.clientActivated.connect(report);
    report(workspace.activeClient);
}
"""


def call(bus, path, interface, method, args=None):
    return bus.call_sync("org.kde.KWin", path, interface, method, args, None, Gio.DBusCallFlags.NONE, 3000, None)


def main():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def active(_connection, _sender, _path, _interface, _method, params, invocation):
        pid, caption = params.unpack()
        print(f"{pid}\t{' '.join(caption.split())}", flush=True)
        invocation.return_value(None)

    bus.register_object("/focus", Gio.DBusNodeInfo.new_for_xml(INTERFACE).interfaces[0], active, None, None)
    Gio.bus_own_name_on_connection(bus, NAME, Gio.BusNameOwnerFlags.NONE, None, None)
    handle, path = tempfile.mkstemp(suffix=".js")
    os.write(handle, (SCRIPT % NAME).encode())
    os.close(handle)
    try:
        try:
            call(bus, "/Scripting", "org.kde.kwin.Scripting", "unloadScript", GLib.Variant("(s)", (NAME,)))
        except GLib.Error:
            pass
        number = call(bus, "/Scripting", "org.kde.kwin.Scripting", "loadScript",
                      GLib.Variant("(ss)", (path, NAME))).unpack()[0]
        for script in (f"/Scripting/Script{number}", f"/{number}"):
            try:
                call(bus, script, "org.kde.kwin.Script", "run")
                break
            except GLib.Error:
                continue
        else:
            call(bus, "/Scripting", "org.kde.kwin.Scripting", "start")
        print("ready", flush=True)
        loop = GLib.MainLoop()
        GLib.io_add_watch(GLib.IOChannel.unix_new(sys.stdin.fileno()), GLib.PRIORITY_DEFAULT,
                          GLib.IOCondition.IN | GLib.IOCondition.HUP, lambda *_: loop.quit())
        loop.run()
    finally:
        try:
            call(bus, "/Scripting", "org.kde.kwin.Scripting", "unloadScript", GLib.Variant("(s)", (NAME,)))
        except GLib.Error:
            pass
        os.unlink(path)


if __name__ == "__main__":
    main()
