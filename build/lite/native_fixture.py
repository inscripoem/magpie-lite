"""Private Linux desktop helpers; never imported or packaged by Magpie."""
import ctypes
import json
from pathlib import Path
import signal
import struct
import subprocess
import zlib


def command(*args, no_match=False):
    result = subprocess.run(args, text=True, encoding="utf-8", capture_output=True, timeout=20)
    # xdotool uses 1 for an empty search, and also for real X errors.
    if no_match and result.returncode == 1 and not result.stdout and not result.stderr:
        return ""
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed: {result.stderr or result.stdout}")
    return result.stdout


def window_ids(pid, title, *, only_visible=True):
    opts = ["--onlyvisible"] if only_visible else []
    output = command("xdotool", "search", "--all", *opts, "--pid", str(pid),
                     "--name", "^" + title + "$", no_match=True)
    result = []
    for xid in output.split():
        geometry = dict(line.split("=", 1) for line in
            command("xdotool", "getwindowgeometry", "--shell", xid).splitlines())
        if int(geometry["WIDTH"]) > 200 and int(geometry["HEIGHT"]) > 200:
            result.append(int(xid))
    return result


def png(path, width, height, rgb):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))
    rows = b"".join(b"\0" + rgb[y * width * 3:(y + 1) * width * 3]
                    for y in range(height))
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class XImage(ctypes.Structure):
    _fields_ = [("width", ctypes.c_int), ("height", ctypes.c_int),
        ("xoffset", ctypes.c_int), ("format", ctypes.c_int), ("data", ctypes.c_void_p),
        ("byte_order", ctypes.c_int), ("bitmap_unit", ctypes.c_int),
        ("bitmap_bit_order", ctypes.c_int), ("bitmap_pad", ctypes.c_int),
        ("depth", ctypes.c_int), ("bytes_per_line", ctypes.c_int),
        ("bits_per_pixel", ctypes.c_int), ("red_mask", ctypes.c_ulong),
        ("green_mask", ctypes.c_ulong), ("blue_mask", ctypes.c_ulong)]


def screenshot(path):
    x = ctypes.CDLL("libX11.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    display = x.XOpenDisplay(None)
    if not display:
        raise RuntimeError("could not read the private X display")
    x.XCloseDisplay.argtypes = [ctypes.c_void_p]
    try:
        x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x.XDefaultRootWindow.restype = ctypes.c_ulong
        x.XDefaultScreen.argtypes = [ctypes.c_void_p]
        x.XDefaultScreen.restype = ctypes.c_int
        screen = x.XDefaultScreen(display)
        for name in ("XDisplayWidth", "XDisplayHeight"):
            getattr(x, name).argtypes = [ctypes.c_void_p, ctypes.c_int]
            getattr(x, name).restype = ctypes.c_int
        width, height = x.XDisplayWidth(display, screen), x.XDisplayHeight(display, screen)
        x.XGetImage.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int,
            ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong, ctypes.c_int]
        x.XGetImage.restype = ctypes.POINTER(XImage)
        im = x.XGetImage(display, x.XDefaultRootWindow(display), 0, 0,
                         width, height, ctypes.c_ulong(-1).value, 2)
        if not im:
            raise RuntimeError("XGetImage failed")
        x.XDestroyImage.argtypes = [ctypes.POINTER(XImage)]
        try:
            v = im.contents
            if (v.bits_per_pixel, v.byte_order, v.red_mask, v.green_mask, v.blue_mask) != (32, 0, 0xff0000, 0xff00, 0xff):
                raise RuntimeError("unsupported X pixel format; no screenshot accepted")
            raw = ctypes.string_at(v.data, v.bytes_per_line * height)
            rgb = bytearray(width * height * 3)
            for y in range(height):
                row = raw[y * v.bytes_per_line:y * v.bytes_per_line + width * 4]
                at = y * width * 3
                rgb[at:at + width * 3:3] = row[2::4]
                rgb[at + 1:at + width * 3:3] = row[1::4]
                rgb[at + 2:at + width * 3:3] = row[0::4]
            png(path, width, height, rgb)
        finally:
            x.XDestroyImage(im)
    finally:
        x.XCloseDisplay(display)


def watcher():
    import dbus
    import dbus.service
    from dbus.mainloop.glib import DBusGMainLoop
    from gi.repository import GLib

    DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()
    name = dbus.service.BusName("org.kde.StatusNotifierWatcher", bus, do_not_queue=True)
    interface = "org.kde.StatusNotifierWatcher"

    class Watcher(dbus.service.Object):
        def __init__(self):
            super().__init__(name, "/StatusNotifierWatcher")
            self.items = set()

        @dbus.service.method(interface, in_signature="s", out_signature="", sender_keyword="sender")
        def RegisterStatusNotifierItem(self, item, sender=None):
            identity = str(sender) + str(item) if item.startswith("/") else str(item) + "/StatusNotifierItem"
            self.items.add(identity)
            print(json.dumps({"event": "item", "sender": str(sender), "item": str(item)}), flush=True)

        @dbus.service.method(interface, in_signature="s", out_signature="")
        def RegisterStatusNotifierHost(self, host):
            pass

        @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="s", out_signature="a{sv}")
        def GetAll(self, asked):
            if asked != interface:
                raise dbus.exceptions.DBusException("unknown watcher interface")
            return {"IsStatusNotifierHostRegistered": dbus.Boolean(True),
                    "ProtocolVersion": dbus.Int32(0),
                    "RegisteredStatusNotifierItems": dbus.Array(sorted(self.items), signature="s")}

        @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ss", out_signature="v")
        def Get(self, asked, prop):
            return self.GetAll(asked)[prop]

    service = Watcher()
    loop = GLib.MainLoop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, lambda: (loop.quit(), False)[1])
    print(json.dumps({"event": "ready"}), flush=True)
    try:
        loop.run()
    finally:
        service.remove_from_connection()


if __name__ == "__main__":
    watcher()
