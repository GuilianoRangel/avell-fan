# SPDX-License-Identifier: GPL-3.0-or-later
"""Avell STORM 570 TI. Acesso somente por hwmon, power-profiles-daemon e Avell Luz."""
import errno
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
  avell-fan curva estado            consulta a sessão temporária
  avell-fan curva diagnostico [--seletores | --observar SEGUNDOS]  compara a base M4T1 sem escrita
  avell-fan curva sonda-custom      compara as quatro bases de Custom em leitura
  avell-fan curva aplicar ARQUIVO --minutos 1 --simular
  avell-fan fluidez estado          consulta os perfis opcionais (no clone)
  avell-fan versao
As ventoinhas permanecem sob controle do firmware no uso diário."""


def ler(path):
    try:
        return path.read_text().strip()
    except OSError:
        return None


class WmiOcupado(ValueError):
    """O módulo ainda está usando o controlador para outra consulta."""


def ler_wmi(path):
    # A V46 usa trylock em hwmon e platform_profile. No Python, EAGAIN
    # também pode chegar como BlockingIOError sem errno em read_text().
    for espera in (0, 0.025, 0.05, 0.1, 0.15):
        if espera:
            time.sleep(espera)
        try:
            return path.read_text().strip()
        except OSError as exc:
            if not isinstance(exc, BlockingIOError) and exc.errno not in (errno.EBUSY, errno.EAGAIN):
                raise
    raise WmiOcupado(f"Controlador ocupado ao ler {path.name}.")


def conferir_modelo():
    for campo, valor in MODELO.items():
        if ler(SYS / "class/dmi/id" / campo) != valor:
            raise ValueError(f"STORM sem validação para {campo}. Requer NB004703 com EC 1.14.")


def versao_modulo():
    versao = ler(SYS / "module" / DRIVER / "version")
    if versao not in ("46", "47", "48", "49"):
        raise ValueError("Requer o módulo storm570_wmi V46, V47, V48 ou V49. Consulte docs/STORM570.md.")
    return versao


def dispositivo(classe, nome):
    conferir_modelo()
    versao_modulo()
    encontrados = [p for p in (SYS / "class" / classe).glob("*")
                   if ler(p / "name") == nome and (p / "device/driver").resolve().name == DRIVER]
    if len(encontrados) != 1:
        raise ValueError(f"Interface {nome} ausente ou ambígua. Confira o vínculo WMI.")
    return encontrados[0]


def tomada():
    return ler(SYS / "class/power_supply/AC0/online") == "1"


def atual():
    path = dispositivo("platform-profile", "avell-storm570")
    nome = ler_wmi(path / "profile")
    if nome is None or (nome not in NOMES and nome != "custom"):
        raise ValueError("Perfil da plataforma indisponível.")
    return NOMES.get(nome, "custom")


def sensores():
    hw = dispositivo("hwmon", "avell570")
    def valor(campo, maximo):
        n = ler_wmi(hw / campo)
        if not n or not n.isdecimal() or int(n) > maximo:
            raise ValueError(f"Leitura indisponível em {campo}.")
        return round(int(n) * 100 / 255) if campo.startswith("pwm") else round(int(n) / 1000)
    return {"temp_cpu": valor("temp1_input", 254000),
            "temp_gpu": valor("temp2_input", 254000),
            "fan1_pct": valor("pwm1", 255), "fan2_pct": valor("pwm2", 255)}


def estado():
    return dict(sensores(), perfil=atual(), tomada=tomada())


def sessao_curva():
    """fan_session continua legível enquanto a transação ocupa platform_profile."""
    conferir_modelo()
    versao_modulo()
    base = SYS / "bus/wmi/devices/ABBC0F6F-8EA1-11D1-00A0-C90629100000"
    dados = dict(item.split("=") for item in ler_wmi(base / "fan_session").split())
    if dados.get("phase") not in ("idle", "staging", "active", "restoring", "recovery"):
        raise ValueError("Fase da curva desconhecida.")
    for chave in ("attempt", "checks", "total"):
        if not dados.get(chave, "").isdecimal():
            raise ValueError("Leitura incompleta da sessão de curvas.")
    if (int(dados["attempt"]) > 0xffffffff or int(dados["checks"]) > int(dados["total"])
            or (dados["phase"] == "active" and int(dados["total"]) not in range(6, 31, 6))):
        raise ValueError("Contadores inválidos na sessão de curvas.")
    return dados


def estado_painel(sessao):
    if not sessao or sessao["phase"] == "idle":
        return estado()
    if sessao["phase"] != "active" or not int(sessao["checks"]):
        return None
    # Última amostra da própria tentativa. O firmware usa passos de 0,5%.
    try:
        cpu, gpu, p1, p2 = (int(sessao[k]) for k in ("cpu_temp", "gpu_temp", "cpu_duty", "gpu_duty"))
    except (KeyError, ValueError):
        return None
    if not (0 < cpu < 255 and 0 < gpu < 255 and 0 <= p1 <= 200 and 0 <= p2 <= 200):
        return None
    return dict(temp_cpu=cpu, temp_gpu=gpu, fan1_pct=round(p1 / 2), fan2_pct=round(p2 / 2),
                perfil="custom", tomada=tomada())


def solicitar_perfil(ativo, nome, na_tomada):
    alvo = PERFIS[nome][1]
    for tentativa in range(2):
        result = subprocess.run(["/usr/bin/powerprofilesctl", "set", alvo],
                                capture_output=True, text=True, timeout=5)
        if not result.returncode:
            return
        erro = result.stderr.strip()
        # G_IO_ERROR_BUSY (26) na escrita do perfil. A mensagem é localizada.
        if "/sys/firmware/acpi/platform_profile" not in erro or "Code26:" not in erro:
            raise ValueError(erro or "O Ubuntu recusou o perfil.")
        time.sleep(0.25)
        observado = atual()
        if observado == nome:
            # A plataforma pode ter mudado apesar do erro no D-Bus.
            consulta = subprocess.run(["/usr/bin/powerprofilesctl", "get"],
                                      capture_output=True, text=True, timeout=5)
            if not consulta.returncode and consulta.stdout.strip() == alvo:
                return
            raise ValueError("O controlador mudou de perfil, mas o Ubuntu não confirmou a troca.")
        if observado != ativo or tomada() != na_tomada:
            raise ValueError("O perfil ou a alimentação mudou durante a troca. Confira o painel.")
        if tentativa:
            raise WmiOcupado("O controlador continua ocupado. Aguarde e confira o perfil ativo.")


def selecionar(nome):
    ativo = atual()
    if ativo not in PERFIS:
        raise ValueError("Modo personalizado ou ocupado. Retome um perfil nativo pelo botão físico.")
    na_tomada = tomada()
    opcoes = list(PERFIS) if na_tomada else ["economia", "equilibrado"]
    if nome == "proximo":
        nome = opcoes[(opcoes.index(ativo) + 1) % len(opcoes)] if ativo in opcoes else "equilibrado"
    if nome not in PERFIS:
        raise ValueError("Escolha economia, equilibrado ou desempenho.")
    if nome not in opcoes:
        raise ValueError("Desempenho exige a fonte AC0 conectada.")
    if ativo != nome:
        solicitar_perfil(ativo, nome, na_tomada)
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
        print(f"STORM 570 TI · NB004703 · EC 1.14 · storm570_wmi V{versao_modulo()}")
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
