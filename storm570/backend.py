# SPDX-License-Identifier: GPL-3.0-or-later
"""Avell STORM 570 TI. Acesso somente por hwmon, power-profiles-daemon e Avell Luz."""
import os
from pathlib import Path
import subprocess
import sys
import time

SYS = Path("/sys")
DRIVER = "storm570_wmi"
MODELO = {"sys_vendor": "Avell", "product_name": "570 TI", "board_name": "STORM 570 TI",
          "product_sku": "NB004703", "ec_firmware_release": "1.14"}
PERFIS = {"economia": ("low-power", "power-saver"), "equilibrado": ("balanced", "balanced"),
          "desempenho": ("performance", "performance")}
NOMES = {native: name for name, (native, _) in PERFIS.items()}
AJUDA = """Avell Fan · STORM 570 TI
  avell-fan status                  temperaturas, PWM e perfil da plataforma
  avell-fan perfil economia|equilibrado|desempenho
  avell-fan proximo                 alterna os perfis disponíveis
  avell-fan luz                     abre o Avell Luz
  avell-fan luz rgb|teclado|barra|perfil-luz|welcome ...   comandos do Avell Luz
  avell-fan curva estado            consulta a sessão temporária (no clone)
  avell-fan curva aplicar ARQUIVO --minutos 1 --simular
  avell-fan fluidez estado          consulta os perfis opcionais (no clone)
  avell-fan versao
As ventoinhas permanecem sob controle do firmware no uso diário."""


def ler(path):
    try:
        return path.read_text().strip()
    except OSError:
        return None


def conferir_modelo():
    for campo, valor in MODELO.items():
        if ler(SYS / "class/dmi/id" / campo) != valor:
            raise ValueError(f"STORM sem validação para {campo}. Requer NB004703 com EC 1.14.")


def dispositivo(classe, nome):
    conferir_modelo()
    if ler(SYS / "module" / DRIVER / "version") != "46":
        raise ValueError("Requer o módulo storm570_wmi V46. Consulte docs/STORM570.md.")
    encontrados = [p for p in (SYS / "class" / classe).glob("*")
                   if ler(p / "name") == nome and (p / "device/driver").resolve().name == DRIVER]
    if len(encontrados) != 1:
        raise ValueError(f"Interface {nome} ausente ou ambígua. Confira o vínculo WMI.")
    return encontrados[0]


def tomada():
    return ler(SYS / "class/power_supply/AC0/online") == "1"


def atual():
    path = dispositivo("platform-profile", "avell-storm570")
    nome = ler(path / "profile")
    if nome is None or (nome not in NOMES and nome != "custom"):
        raise ValueError("Perfil da plataforma indisponível.")
    return NOMES.get(nome, "custom")


def sensores():
    hw = dispositivo("hwmon", "avell570")
    def valor(campo, maximo):
        n = ler(hw / campo)
        if not n or not n.isdecimal() or int(n) > maximo:
            raise ValueError(f"Leitura indisponível em {campo}.")
        return round(int(n) * 100 / 255) if campo.startswith("pwm") else round(int(n) / 1000)
    return {"temp_cpu": valor("temp1_input", 254000),
            "temp_gpu": valor("temp2_input", 254000),
            "fan1_pct": valor("pwm1", 255), "fan2_pct": valor("pwm2", 255)}


def estado():
    return dict(sensores(), perfil=atual(), tomada=tomada())


def selecionar(nome):
    ativo = atual()
    if ativo not in PERFIS:
        raise ValueError("Modo personalizado ou ocupado. Retome um perfil nativo pelo botão físico.")
    opcoes = list(PERFIS) if tomada() else ["economia", "equilibrado"]
    if nome == "proximo":
        nome = opcoes[(opcoes.index(ativo) + 1) % len(opcoes)] if ativo in opcoes else "equilibrado"
    if nome not in PERFIS:
        raise ValueError("Escolha economia, equilibrado ou desempenho.")
    if nome not in opcoes:
        raise ValueError("Desempenho exige a fonte AC0 conectada.")
    if ativo != nome:
        result = subprocess.run(["/usr/bin/powerprofilesctl", "set", PERFIS[nome][1]],
                                capture_output=True, text=True, timeout=5)
        if result.returncode:
            raise ValueError(result.stderr.strip() or "O Ubuntu recusou o perfil.")
        for _ in range(10):
            if atual() == nome:
                return nome
            time.sleep(0.1)
        raise ValueError("A plataforma não confirmou a troca de perfil.")
    return nome


def main(args):
    if not args or args[0] in ("-h", "--help", "ajuda"):
        print(AJUDA)
        return
    conferir_modelo()
    if args == ["status"]:
        s = estado()
        print("STORM 570 TI · NB004703 · EC 1.14 · storm570_wmi V46")
        print("perfil:", s["perfil"], "·", "tomada" if s["tomada"] else "bateria ou AC0 indisponível")
        print("temp: CPU {temp_cpu} °C / GPU {temp_gpu} °C".format(**s))
        print("PWM solicitado: CPU {fan1_pct}% / GPU {fan2_pct}%".format(**s))
    elif args == ["proximo"] or (len(args) == 2 and args[0] == "perfil" and args[1] in PERFIS):
        print("perfil:", selecionar(args[-1]))
    elif args[0] == "luz":
        if len(args) == 1:
            os.execv("/usr/bin/avell-luz-gui", ["avell-luz-gui"])
        if args[1] not in ("rgb", "teclado", "barra", "perfil-luz", "welcome", "--help"):
            raise ValueError(AJUDA)
        if args[1] == "welcome" and args[2:3] != ["salvar-usb"]:
            raise ValueError("Use welcome salvar-usb para a partida do STORM.")
        os.execv("/usr/bin/avell-luz", ["avell-luz", *args[1:]])
    elif args[0] in ("curva", "fluidez"):
        raiz = Path(__file__).resolve().parent
        if args[0] == "curva":
            script = raiz / "linux/stormctl.py"
            params = ["perfil", *args[1:]]
        else:
            script = raiz / "perfis-fluidez/fluidez"
            params = args[1:]
        if not script.is_file():
            raise ValueError("Execute esta opção no clone do Avell Fan. Consulte docs/STORM570.md.")
        os.execv(sys.executable, [sys.executable, str(script), *params])
    else:
        raise ValueError("Comando indisponível neste modelo.\n" + AJUDA)
