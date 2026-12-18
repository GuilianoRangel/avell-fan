"""Limites compartilhados para testes e builds da sessão gráfica."""
import os
import heapq
from pathlib import Path
import re
import subprocess
import sys
import time

UID = os.getuid()
BASE = Path(__file__).resolve().parent
USER = Path(f"/run/user/{UID}/systemd/user")
SESSION = f"/user.slice/user-{UID}.slice/user@{UID}.service"
ROOT = Path("/sys/fs/cgroup" + SESSION)
SLICE = "fluidez.slice"
WATCH = "fluidez-cargas.service"
TARGET = ROOT / SLICE
CTL = ["/usr/bin/systemctl", "--user"]
GIB = 1024**3
LIMITS = {"cpu.weight": "25", "memory.high": str(8*GIB),
          "memory.max": str(12*GIB), "memory.swap.max": str(4*GIB)}
JOBS = re.compile(r"(?:test|tests|build|compile|typecheck|coverage|check|e2e)(?:[:.-].+)?$")
TOOLS = {"jest", "vitest", "mocha", "tsc", "webpack", "pytest", "py.test",
         "ts-jest", "ngc", "ninja", "make", "gmake", "mvn", "mvnw", "gradle",
         "gradlew", "rustc", "ctest", "javac", "rollup", "tsup", "vite-node"}


def classify(args):
    """Reconhece a ferramenta e o subcomando, sem procurar palavras no comando inteiro."""
    if not args:
        return None
    if args[0].startswith(("npm ", "pnpm ", "yarn ")):
        args = args[0].split()
    tool, rest = os.path.basename(args[0]), args[1:]
    if tool in ("node", "nodejs", "bun"):
        if rest[:1] == ["--test"]:
            return "node-test"
        while rest and rest[0].startswith("-"):
            if rest[0] in ("-e", "--eval", "-p", "--print"):
                return None
            rest = rest[2:] if rest[0] in ("-r", "--require", "--import", "--loader") else rest[1:]
        if not rest:
            return None
        if rest[0].endswith("/jest-worker/build/workers/processChild.js"):
            return "jest-worker"
        if tool != "bun" or rest[0] not in ("run", "test", "build"):
            tool = os.path.basename(rest[0]).removesuffix(".js").removesuffix(".cjs").removesuffix(".mjs")
            rest = rest[1:]
    elif tool in ("sh", "bash", "dash"):
        if not rest or os.path.basename(rest[0]) not in ("gradlew", "mvnw", "mvn", "gradle"):
            return None
        tool, rest = os.path.basename(rest[0]), rest[1:]
    elif re.fullmatch(r"python(3(\.\d+)?)?", tool):
        if rest[:1] == ["-m"] and rest[1:2] in (["pytest"], ["unittest"], ["build"]):
            return rest[1]
        return "pytest" if rest and os.path.basename(rest[0]) in ("pytest", "py.test") else None

    if "--version" in rest or "--help" in rest:
        return None
    if tool == "java" and any(arg in ("org.gradle.wrapper.GradleWrapperMain",
                                       "org.apache.maven.wrapper.MavenWrapperMain",
                                       "org.codehaus.plexus.classworlds.launcher.Launcher",
                                       "org.gradle.launcher.GradleMain") for arg in rest):
        return "java-build"
    if tool in TOOLS:
        return tool
    if tool == "cmake" and "--build" in rest:
        return tool
    if tool in ("npm", "npm-cli", "pnpm", "yarn", "bun", "npx", "npx-cli"):
        if rest[:1] in (["run"], ["run-script"], ["exec"]):
            rest = rest[1:]
        if rest and (JOBS.fullmatch(rest[0]) or rest[0] in ("jest", "vitest", "tsc")):
            return "npm-test-build"
    if tool in ("ng", "nx", "nest", "vite", "next", "nuxt", "turbo", "go", "cargo", "dotnet"):
        if rest and JOBS.fullmatch(rest[0]):
            return tool
        if tool == "nx" and rest[:1] == ["run-many"] and any(
                arg.startswith(("--targets=build", "--targets=test", "--target=test", "--target=build")) for arg in rest):
            return tool
    return None


def read_group(pid):
    return Path(f"/proc/{pid}/cgroup").read_text().strip().removeprefix("0::")


def candidate(pid):
    folder = Path(f"/proc/{pid}")
    if folder.stat().st_uid != UID:
        return None
    group = read_group(pid)
    if not group.startswith(SESSION + "/") or group.startswith(f"{SESSION}/{SLICE}/"):
        return None
    with (folder / "cmdline").open("rb") as stream:
        args = os.fsdecode(stream.read(4096)).rstrip("\0").split("\0")
    return classify(args)


def attach(bus, pid, fd, tool):
    """PIDFD evita anexar outro processo se o PID for reutilizado."""
    from gi.repository import Gio, GLib
    files = Gio.UnixFDList.new()
    props = [("Slice", GLib.Variant("s", SLICE)),
             ("PIDFDs", GLib.Variant("ah", [files.append(fd)])),
             ("CollectMode", GLib.Variant("s", "inactive-or-failed"))]
    unit = f"fluidez-{tool}-{pid}.scope"
    request = GLib.Variant("(ssa(sv)a(sa(sv)))", (unit, "fail", props, []))
    bus.call_with_unix_fd_list_sync(
        "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
        "org.freedesktop.systemd1.Manager", "StartTransientUnit", request,
        None, Gio.DBusCallFlags.NONE, 2000, files)
    for _ in range(10):
        if read_group(pid).startswith(f"{SESSION}/{SLICE}/"):
            print(f"Isolado {tool} PID {pid}", flush=True)
            return
        time.sleep(0.01)
    raise RuntimeError("o kernel não confirmou a movimentação")


def children(pid):
    # O processo pode ter feito fork antes da primeira amostra. Depois da
    # migração, os próximos filhos já herdam o cgroup pelo kernel.
    for entry in Path(f"/proc/{pid}/task").glob("*/children"):
        try:
            yield from map(int, entry.read_text().split())
        except (ProcessLookupError, FileNotFoundError):
            continue


def inherited(pid):
    """Confere o pai imediato e aceita apenas filhos da mesma sessão e usuário."""
    path = Path(f"/proc/{pid}")
    if path.stat().st_uid != UID:
        return False
    group = read_group(pid)
    if not group.startswith(SESSION + "/") or group.startswith(f"{SESSION}/{SLICE}/"):
        return False
    parent = int((path / "stat").read_text().rsplit(") ", 1)[1].split()[1])
    return parent > 1 and read_group(parent).startswith(f"{SESSION}/{SLICE}/")


def new_task(bus, pid, child=False):
    from gi.repository import GLib
    try:
        fd = os.pidfd_open(pid)
        try:
            if child and not inherited(pid):
                return
            tool = "filho" if child else candidate(pid)
            if tool:
                attach(bus, pid, fd, tool)
                for descendant in children(pid):
                    new_task(bus, descendant, child=True)
        finally:
            os.close(fd)
    except (FileNotFoundError, ProcessLookupError):
        pass
    except (OSError, GLib.Error, RuntimeError) as error:
        if Path(f"/proc/{pid}").exists():
            print(f"Falha ao conferir PID {pid}: {error}", file=sys.stderr, flush=True)


def pids():
    return {int(name) for name in os.listdir("/proc") if name.isdecimal()}


def top_memory():
    """Só números e nomes curtos. Nunca registrar a linha de comando ou o ambiente."""
    rows = []
    for pid in pids():
        try:
            folder = Path(f"/proc/{pid}")
            if folder.stat().st_uid != UID:
                continue
            fields = dict(line.split(":", 1) for line in (folder / "status").read_text(
                errors="replace").splitlines() if line.startswith(("VmRSS:", "VmSwap:", "Name:")))
            rss, swap = [int(fields[k].split()[0]) // 1024 for k in ("VmRSS", "VmSwap")]
            rows.append((rss, swap, pid, fields["Name"].strip()))
        except (OSError, KeyError, ValueError):
            continue
    selected = heapq.nlargest(5, rows)
    selected.extend(row for row in heapq.nlargest(5, rows, key=lambda r: r[1]) if row not in selected)
    return " | ".join(f"{name!r}[{pid}] {rss}/{swap}" for rss, swap, pid, name in selected)


def log_pressure(last):
    if time.monotonic() - last < 60:
        return last
    try:
        import kiro
        psi, available = kiro.metrics()
        if psi >= 10 or available <= 3:
            print(f"Pressão {psi:.1f}% RAM disponível {available:.1f} GiB — RSS/swap em MiB",
                  top_memory(), flush=True)
            return time.monotonic()
    except (OSError, ValueError):
        pass
    return last


def watch():
    from gi.repository import Gio
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    known, retry = pids(), set()
    last_log, next_sample = -60, 0
    print("Monitor de novos testes e builds ativo.", flush=True)
    while True:
        time.sleep(0.10)
        current = pids()
        new = current - known
        # Reavaliar após fork/exec, inclusive quando o primeiro nome era o do pai.
        for pid in sorted(new | (retry & current)):
            new_task(bus, pid)
        known, retry = current, new
        if time.monotonic() >= next_sample:
            last_log = log_pressure(last_log)
            next_sample = time.monotonic() + 1


def files():
    template = BASE / "inicializacao"
    result = {USER / SLICE: (template / SLICE).read_text(),
              USER / WATCH: (template / WATCH).read_text().replace("@BASE@", str(BASE))}
    # O ID do lançador do WebStorm inclui um identificador local do JetBrains.
    apps = Path.home() / ".local/share/applications"
    names = ["app-com.google.Chrome-", r"app-gnome-google\x2dchrome-"]
    names += ["app-gnome-" + entry.stem.replace("-", r"\x2d") + "-"
              for entry in apps.glob("jetbrains-webstorm*.desktop")
              if re.fullmatch(r"jetbrains-webstorm[-a-zA-Z0-9.]*", entry.stem)]
    for prefix in names:
        result[USER / (prefix + ".scope.d") / "70-fluidez-desktop.conf"] = (
            "[Scope]\nManagedOOMPreference=omit\n")
    # Também permite reverter a regra antiga se o Toolbox trocar o ID do lançador.
    for path in USER.glob("app-gnome-jetbrains*webstorm*-.scope.d/70-fluidez-desktop.conf"):
        result[path] = "[Scope]\nManagedOOMPreference=omit\n"
    return result


def desktop_groups():
    return sorted(path for path in (ROOT / "app.slice").glob("*.scope")
                  if path.name.startswith(("app-com.google.Chrome-", r"app-gnome-google\x2dchrome-",
                                           r"app-gnome-jetbrains\x2dwebstorm")))


def active():
    directory = ROOT / "background.slice" / WATCH
    try:
        return "populated 1" in (directory / "cgroup.events").read_text()
    except FileNotFoundError:
        return False


def limited():
    try:
        quota, period = (TARGET / "cpu.max").read_text().split()
        return quota != "max" and int(quota) == 4 * int(period) and all(
            (TARGET / name).read_text().strip() == value for name, value in LIMITS.items())
    except FileNotFoundError:
        return False


def other_checkout():
    """Para a consulta, aceite só uma unidade idêntica exceto pelo diretório do monitor."""
    try:
        paths = files()
        unit = USER / WATCH
        actual = unit.read_text()
        match = re.search(r'^ExecStart=/usr/bin/python3 -u "(/[^"\n]+)/cargas.py"$', actual, re.M)
        if not match or match[1] == str(BASE):
            return False
        paths[unit] = paths[unit].replace(str(BASE), match[1])
        return active() and limited() and all(p.read_text() == value for p, value in paths.items())
    except OSError:
        return False


def status():
    paths = files()
    if not active() and not any(p.exists() for p in paths):
        return False
    if active() and limited() and all(p.is_file() and p.read_text() == value for p, value in paths.items()):
        return True
    return None


def configure(enabled):
    paths = files()
    for path, expected in paths.items():
        if path.is_symlink() or path.parent.is_symlink() or (path.exists() and path.read_text() != expected):
            raise RuntimeError(f"Configuração externa em {path}.")
    if not enabled and active():
        subprocess.run(CTL + ["stop", WATCH], check=True)
    for path, expected in paths.items():
        if enabled and not path.exists():
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open("x") as stream:
                stream.write(expected)
        elif not enabled and path.exists():
            path.unlink()
    subprocess.run(CTL + ["daemon-reload"], check=True)
    if enabled:
        subprocess.run(CTL + ["start", SLICE, WATCH], check=True)
    for _ in range(20):
        if status() is enabled:
            return
        time.sleep(0.1)
    raise RuntimeError("O monitor ou os limites da sessão não foram confirmados.")


def run(args):
    if not args or status() is not True:
        raise RuntimeError("Ative o perfil 07 e informe o comando a executar.")
    if read_group(os.getpid()).startswith(f"{SESSION}/{SLICE}/"):
        os.execvp(args[0], args)
    os.execv("/usr/bin/systemd-run", ["systemd-run", "--user", "--scope", "--collect",
             "--quiet", "--slice=" + SLICE, "--", *args])


if __name__ == "__main__":
    watch()
