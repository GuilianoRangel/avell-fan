"""Observação temporária e somente leitura da primeira pausa com o perfil 05."""
import time
from gi.repository import GLib, Gio
import video

DISPLAY = "org.gnome.Mutter.DisplayConfig"
SESSION = "org.freedesktop.login1.Session"
PROPERTY = "org.freedesktop.DBus.Properties"


def observe():
    loop = GLib.MainLoop()
    system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    user = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    login = "org.freedesktop.login1"
    path = system.call_sync(login, "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
                            "GetSession", GLib.Variant("(s)", ("auto",)), GLib.VariantType.new("(o)"),
                            Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]
    props = ((system, login, path, SESSION, "LockedHint"),
             (user, DISPLAY, "/org/gnome/Mutter/DisplayConfig", DISPLAY, "PowerSaveMode"))
    state = {}
    seen_lock = False
    start = time.monotonic()

    def record():
        nonlocal seen_lock
        if video.policy() != "on":
            print("Fim da observação. A política on deixou de estar ativa.", flush=True)
            loop.quit()
            return False
        if len(state) < 2:
            return True
        seen_lock |= state["LockedHint"]
        suspended = (video.GPU/"power/runtime_suspended_time").read_text().strip()
        print(f"bloqueada={state['LockedHint']} PowerSaveMode={state['PowerSaveMode']} "
              f"NVIDIA={video.status()} suspensa_ms={suspended}", flush=True)
        if seen_lock and not state["LockedHint"] and state["PowerSaveMode"] == 0:
            print("Fim do primeiro ciclo de bloqueio e retorno.", flush=True)
            loop.quit()
            return False
        return True

    def changed(bus, sender, obj, interface, signal, values, key):
        _, delta, _ = values.unpack()
        if key in delta and state.get(key) != delta[key]:
            state[key] = delta[key]
            record()

    for bus, dest, obj, interface, key in props:
        bus.signal_subscribe(dest, PROPERTY, "PropertiesChanged", obj, interface,
                             Gio.DBusSignalFlags.NONE, changed, key)
        reply = bus.call_sync(dest, obj, PROPERTY, "Get",
                              GLib.Variant("(ss)", (interface, key)), GLib.VariantType.new("(v)"),
                              Gio.DBusCallFlags.NONE, 3000, None)
        state[key] = reply.unpack()[0]

    def check():
        if time.monotonic() - start >= 4*3600 or video.policy() != "on":
            loop.quit()
            return False
        return True

    GLib.timeout_add_seconds(30, check)
    if record():
        loop.run()


if __name__ == "__main__":
    observe()
