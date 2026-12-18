"""Proteção temporária dos grupos do Kiro e alertas no GNOME."""
import errno
import os
from pathlib import Path
import subprocess
import sys
import signal
import time

UID = os.getuid()
MANAGER = Path(f"/sys/fs/cgroup/user.slice/user-{UID}.slice/user@{UID}.service")
RUNTIME = Path(f"/run/user/{UID}/systemd/user")
PREFIXES = ("app-kiro-", "app-gnome-kiro-")
RULES = [RUNTIME / (prefix + ".scope.d") / "70-fluidez-kiro.conf" for prefix in PREFIXES]
RULE = "[Scope]\nManagedOOMPreference=omit\n"
UNIT = "fluidez-alerta-memoria.service"
CTL = ["/usr/bin/systemctl", "--user"]

def groups():
    return [p for prefix in PREFIXES for p in (MANAGER/"app.slice").glob(prefix+"*.scope")]

def protected(path):
    try:
        return path.stat().st_uid == MANAGER.stat().st_uid and os.getxattr(path,"user.oomd_omit") == b"1"
    except OSError as e:
        if e.errno in (errno.ENOENT, errno.ENODATA):
            return False
        raise

def running():
    try:
        return "populated 1" in (MANAGER/"session.slice"/UNIT/"cgroup.events").read_text()
    except FileNotFoundError:
        return False

def status():
    ready = [p.is_file() and p.read_text() == RULE for p in RULES]
    active = running()
    if not any(ready) and not active:
        return False
    if all(ready) and active and all(protected(p) for p in groups() if p.exists()):
        return True
    return None

def configure(enabled):
    for p in RULES:
        if p.exists() and p.read_text() != RULE:
            raise RuntimeError(f"Configuração externa encontrada em {p}.")
    for p in RULES:
        if enabled and not p.exists():
            p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with p.open("x") as f:
                f.write(RULE)
        elif not enabled and p.exists():
            p.unlink()
    subprocess.run(CTL+["daemon-reload"],check=True)
    if enabled and not running():
        subprocess.run(["/usr/bin/systemd-run","--user","--collect","--unit="+UNIT,
                        "--slice=session.slice","--property=Restart=on-failure",
                        "--property=RestartSec=3s","--property=Type=exec",
                        "/usr/bin/python3","-u",str(Path(__file__).resolve()),"vigiar"],check=True)
    elif not enabled and subprocess.run(CTL+["is-active","--quiet",UNIT]).returncode == 0:
        subprocess.run(CTL+["stop",UNIT],check=True)
    for _ in range(25):
        if status() is enabled:
            return
        time.sleep(0.1)
    raise RuntimeError("Não foi possível confirmar a proteção do Kiro e o aviso de memória.")

# O GNOME associa o aviso à conexão do remetente enquanto ela estiver aberta.
_bus = None
_test = False

def request_test(*_):
    global _test
    _test = True

def notify(title, body):
    global _bus
    try:
        from gi.repository import Gio, GLib
        from alertas import APP_ID
        if _bus is None or _bus.is_closed():
            _bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        hints = {"desktop-entry": GLib.Variant("s", APP_ID),
                 "resident": GLib.Variant("b", True),
                 "transient": GLib.Variant("b", False),
                 "urgency": GLib.Variant("y", 2)}
        payload = GLib.Variant("(susssasa{sv}i)", ("Fluidez", 0, "dialog-warning",
                    title, GLib.markup_escape_text(body), [], hints, 0))
        reply = _bus.call_sync("org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications", "Notify", payload, GLib.VariantType.new("(u)"),
                Gio.DBusCallFlags.NONE, 3000, None)
        print("GNOME recebeu o aviso", reply.unpack()[0], flush=True)
        return True
    except Exception as error:
        print("Falha no aviso do GNOME, tentando notify-send", error, flush=True)
    try:
        subprocess.run(["/usr/bin/notify-send","--urgency=critical","--app-name=Fluidez",
                        "--hint=boolean:resident:true","--icon=dialog-warning",title,body],
                       check=True,timeout=5)
        return True
    except (OSError,subprocess.SubprocessError) as e:
        print("Falha na notificação",e,flush=True)
        return False

def metrics():
    line=next(s for s in (MANAGER/"memory.pressure").read_text().splitlines() if s.startswith("full "))
    pressure=float(dict(kv.split("=") for kv in line.split()[1:])["avg10"])
    ram=next(int(s.split()[1]) for s in Path("/proc/meminfo").read_text().splitlines()
             if s.startswith("MemAvailable:"))/(1024**2)
    return pressure,ram

def level(pressure,ram):
    if pressure >= 35 or ram <= 1:
        return 2
    if pressure >= 10 or ram <= 3:
        return 1
    return 0

def watch():
    global _test
    warned=quiet=0
    last=-1000
    print("Monitor de pressão de memória iniciado.",flush=True)
    while True:
        if _test:
            _test=False
            notify("Teste do histórico de memória",
                   "Clique para consultar os avisos do Fluidez. Este é um teste.")
        pressure,ram=metrics()
        severity=level(pressure,ram)
        quiet=quiet+1 if pressure<5 and ram>4 else 0
        if quiet>=30:
            warned=0
        now=time.monotonic()
        if severity and (severity> warned or now-last>=120):
            title="Memória sob pressão" if severity==1 else "Risco de encerramento de aplicativos"
            if severity==1 and pressure<10:
                title="Pouca RAM disponível"
            body=(f"RAM disponível de {ram:.1f} GiB. Pressão de memória de {pressure:.1f}% na sessão. "
                  "Salve seu trabalho e pause tarefas pesadas, se possível.")
            print(title,body,flush=True)
            if notify(title,body):
                warned,last=severity,now
            else:
                time.sleep(4)
        time.sleep(1)

if __name__=="__main__" and sys.argv[1:]==["vigiar"]:
    signal.signal(signal.SIGUSR1, request_test)
    watch()
