"""Experimento reversível de runtime PM da RTX 5070 Ti do Avell."""
from pathlib import Path
import subprocess
import sys
import time

GPU = Path("/sys/bus/pci/devices/0000:02:00.0")
CONTROL = GPU / "power/control"
STATUS = GPU / "power/runtime_status"
IDENTITY = {"vendor": "0x10de", "device": "0x2f18", "class": "0x030000"}
MODES = ("auto", "on")


def supported():
    try:
        return (all((GPU / k).read_text().strip() == v for k, v in IDENTITY.items())
                and (GPU / "driver").resolve(strict=True).name == "nvidia")
    except FileNotFoundError:
        return False


def policy():
    # Sem a GPU esperada, os perfis antigos continuam utilizáveis sem escrita PCI.
    if not supported():
        return "auto"
    mode = CONTROL.read_text().strip()
    if mode not in MODES:
        raise RuntimeError("Modo de energia da NVIDIA desconhecido.")
    return mode


def status():
    if not supported():
        return "GPU esperada indisponível"
    return STATUS.read_text().strip()


def set_policy(mode):
    if mode not in MODES or not supported():
        raise RuntimeError("Modo ou GPU incompatível. Nenhum ajuste de vídeo aplicado.")
    print(f"NVIDIA {GPU.name} · power/control → {mode}", flush=True)
    # Fora do terminal, a unidade temporária solicita autorização via Polkit.
    # Somente o executável do sistema recebe privilégios. Nenhum script roda como root.
    prompt = (["/usr/bin/sudo"] if sys.stdin.isatty() else
              ["/usr/bin/systemd-run", "--system", "--wait", "--pipe", "--collect",
               "--quiet", "--description=Fluidez - NVIDIA 0000:02:00.0 power/control " + mode,
               "--property=NoNewPrivileges=yes", "--property=ProtectHome=yes",
               "--property=ProtectSystem=strict", "--property=PrivateTmp=yes",
               "--property=ReadWritePaths=" + str(CONTROL.resolve())])
    subprocess.run([*prompt, "/usr/bin/tee", str(CONTROL)],
                   input=mode+"\n", text=True, stdout=subprocess.DEVNULL, check=True)
    for _ in range(20):
        if supported() and policy() == mode and (mode == "auto" or status() == "active"):
            return
        time.sleep(0.1)
    raise RuntimeError(f"O kernel não confirmou o estado esperado da NVIDIA ({mode}).")
