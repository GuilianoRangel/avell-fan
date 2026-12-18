"""Sincroniza a raiz do gerenciador do usuário e verifica o registro no oomd."""
import os
from pathlib import Path
import subprocess
import time

UID = os.getuid()
GROUP = f"/user.slice/user-{UID}.slice/user@{UID}.service"
DROPIN = Path(f"/run/user/{UID}/systemd/user/-.slice.d/70-fluidez-oomd.conf")
RULE = """[Slice]
ManagedOOMMemoryPressure=kill
ManagedOOMMemoryPressureLimit=50%
ManagedOOMMemoryPressureDurationSec=20s
"""


def configured():
    if DROPIN.is_symlink() or DROPIN.parent.is_symlink():
        raise RuntimeError(f"Link inesperado em {DROPIN}.")
    if not DROPIN.exists():
        return False
    if not DROPIN.is_file() or DROPIN.read_text() != RULE:
        raise RuntimeError(f"Configuração externa encontrada em {DROPIN}.")
    return True


def reload_user():
    subprocess.run(["/usr/bin/systemctl", "--user", "daemon-reload"], check=True, timeout=15)


def configure(enabled):
    if configured() != enabled:
        if enabled:
            DROPIN.parent.mkdir(parents=True, exist_ok=True)
            with DROPIN.open("x") as stream:
                stream.write(RULE)
        else:
            DROPIN.unlink()
    reload_user()


def parse_dump(text):
    # A mesma sessão pode aparecer na seção de swap ou como prefixo de um filho.
    header, separator, pressure = text.partition("Memory Pressure Monitored CGroups:")
    if not separator:
        return False, "formato do oomctl desconhecido"
    if "Dry Run: no" not in header.splitlines():
        return False, "atuação do oomd desativada ou desconhecida"
    fields = {}
    for line in pressure.splitlines():
        key, sep, value = line.strip().partition(": ")
        if not sep:
            continue
        if key == "Path" and fields.get("Path") == GROUP:
            break
        if key == "Path":
            fields.clear()
        fields[key] = value
    if fields.get("Path") != GROUP:
        return False, "sessão ausente da lista de pressão"
    limit = fields.get("Memory Pressure Limit", "?")
    duration = fields.get("Memory Pressure Duration", "?")
    return (limit, duration) == ("50.00%", "20s"), f"sessão monitorada em {limit} por {duration}"


def status():
    try:
        result = subprocess.run(["/usr/bin/oomctl", "dump"], env={**os.environ, "LC_ALL": "C"},
                                capture_output=True, text=True, timeout=3, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"consulta indisponível ({error})"
    return parse_dump(result.stdout)


def verify():
    # A publicação via Varlink pode chegar logo após o término do daemon-reload.
    deadline = time.monotonic() + 4
    while True:
        ok, detail = status()
        if ok:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(f"systemd-oomd sem confirmação de 50% por 20s. {detail}.")
        time.sleep(0.2)
