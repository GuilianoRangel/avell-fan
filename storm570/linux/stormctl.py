#!/usr/bin/env python3
"""Controle experimental das ventoinhas e do teclado do Avell STORM 570 TI, Linux x86-64."""
import argparse
from collections import defaultdict
from contextlib import ExitStack, contextmanager
from datetime import datetime
import errno
import fcntl
import json
import os
from pathlib import Path
import re
from statistics import median
import struct
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time

DMI = Path("/sys/class/dmi/id")
WMI = Path("/sys/bus/wmi/devices/ABBC0F6F-8EA1-11D1-00A0-C90629100000")
AC_ONLINE = Path("/sys/class/power_supply/AC0/online")
HID_ID = "0003:0000048D:0000600B"
BARRA_HID_ID = "0003:0000048D:00007001"
BARRA_DESCRIPTOR = bytes.fromhex("0603ff0902a101150026ff0075089540092081020921910209229508b102c0")
DESCRIPTOR = bytes.fromhex("0603ff0901a101150026ff0075089540092081020921910209229508b102c0")

KEY_POSITIONS = {
    "esc": (5, 0),
    **{f"f{i}": (5, i) for i in range(1, 13)},
    "camera": (5, 13), "prtsc": (5, 14), "del": (5, 15),
    "home": (5, 16), "pgup": (5, 17), "pgdn": (5, 18), "end": (5, 19),
    "aspas": (4, 0),
    **{str(i): (4, i) for i in range(1, 10)},
    "0": (4, 10), "hifen": (4, 11), "igual": (4, 12), "backspace": (4, 14),
    "numlock": (4, 15), "num_dividir": (4, 16), "num_multiplicar": (4, 17),
    "num_subtrair": (4, 18),
    "tab": (3, 0), **{key: (3, col) for col, key in enumerate("qwertyuiop", 2)},
    "agudo": (3, 12), "abre_colchete": (3, 13), "enter": (3, 14),
    "num7": (3, 15), "num8": (3, 16), "num9": (3, 17), "num_somar": (3, 18),
    "capslock": (2, 0), **{key: (2, col) for col, key in enumerate("asdfghjkl", 2)},
    "ç": (2, 11), "til": (2, 12), "fecha_colchete": (2, 13),
    "num4": (2, 15), "num5": (2, 16), "num6": (2, 17),
    "shift_esquerdo": (1, 1), "barra_invertida": (1, 2),
    **{key: (1, col) for col, key in enumerate("zxcvbnm", 3)},
    "virgula": (1, 10), "ponto": (1, 11), "ponto_virgula": (1, 12),
    "shift_direito": (1, 14), "num1": (1, 15), "num2": (1, 16),
    "num3": (1, 17), "num_enter": (1, 18),
    "ctrl_esquerdo": (0, 0), "fn": (0, 2), "windows": (0, 3),
    "alt_esquerdo": (0, 4), "espaco": (0, 7), "altgr": (0, 10),
    "menu": (0, 12), "esquerda": (0, 13), "cima": (0, 14),
    "direita": (0, 15), "num0": (0, 16), "num_decimal": (0, 17),
    "baixo": (0, 18),
}

# Pares 046c/046b que coincidiram com System/FanInfo no STORM 570 TI, EC 1.14.
# 033800 usou a mensagem mais próxima da janela de leitura. O kit v0.1.3
# também releu o byte alto e excluiu as amostras em que ele mudou.
LOTES_GPU_GX = {
    0x0555: "v0.1.3",
    0x0655: "033800",
    0x0755: "033800 e v0.1.3",
    0x0855: "v0.1.3",
    0x1255: "v0.1.3",
}


def interface_hid(hid_id, descritor):
    dispositivos = [d for d in Path("/sys/class/hidraw").glob("hidraw*/device")
                    if f"HID_ID={hid_id}" in (d / "uevent").read_text().splitlines()
                    and (d / "report_descriptor").read_bytes() == descritor]
    if len(dispositivos) != 1:
        raise ValueError(f"Interface HID {hid_id} incompatível, ausente ou ambígua.")
    return dispositivos[0]


def keyboard():
    return interface_hid(HID_ID, DESCRIPTOR)


ESTADO_TECLADO = Path("/run/storm570-rgb.json")
ESTADO_BARRA = Path("/run/storm570-barra.json")
ACOES_MEMORIA = ("apagar", "restaurar", "retomar")


def ler_configuracao(caminho, inicializar):
    try:
        estado = json.loads(caminho.read_text())
    except FileNotFoundError:
        raise ValueError(f"Configuração ausente. Aplique primeiro {inicializar}.") from None
    if not isinstance(estado, dict):
        raise ValueError(f"Configuração inválida em {caminho}.")
    return estado


@contextmanager
def publicar_json_apos(caminho, estado):
    # O leitor vê a versão anterior até o bloco terminar com sucesso.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=caminho.parent, prefix=caminho.name + ".",
                            delete=False) as arquivo:
        temporario = Path(arquivo.name)
        try:
            json.dump(estado, arquivo, ensure_ascii=False, indent=2)
            arquivo.write("\n")
            arquivo.flush()
            yield
            temporario.replace(caminho)
        finally:
            temporario.unlink(missing_ok=True)


@contextmanager
def abrir_iluminacao(node, produto):
    with node.open("r+b", buffering=0) as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = bytearray(8)
        fcntl.ioctl(stream, 0x80084803, info)
        if struct.unpack("=IHH", info) != (3, 0x048d, produto):
            raise ValueError("A identidade HID mudou durante a abertura.")
        yield stream


# Modo HID e quantidade de cores ativas, conforme HIDLightbar4.RunEffct.
MODOS_BARRA = {"single": (1, 1), "breathing": (2, 9), "impact": (4, 9), "raindrop": (6, 1)}
CORES_BARRA = {"single": "00ff00", "breathing": "ff0000", "impact": "ff0000", "raindrop": "0000ff"}
BARRA_APAGADA = (bytes.fromhex("00 08 22 06 03 00 01 00 00"),)
VELOCIDADES_GX = (10, 7, 5, 3, 1)


def perfil_barra(nome, cor=None, brilho=75, velocidade=3):
    return {"efeito": nome, "paleta": [cor or CORES_BARRA[nome]] * MODOS_BARRA[nome][1],
            "brilho": brilho, "velocidade": VELOCIDADES_GX[velocidade], "direcao": 0}


def pacotes_barra(estado, *, welcome=False):
    nome = estado.get("efeito")
    cores = estado.get("paleta")
    if not isinstance(nome, str) or nome not in MODOS_BARRA:
        raise ValueError("Efeito salvo da barra inválido.")
    modo, quantidade = MODOS_BARRA[nome]
    if not isinstance(cores, list) or len(cores) != quantidade or not all(cor_rgb(c) for c in cores):
        raise ValueError("Paleta salva da barra inválida.")
    for chave, minimo, maximo in (("brilho", 0, 100), ("velocidade", 1, 10), ("direcao", 0, 2)):
        valor = estado.get(chave)
        if type(valor) is not int or not minimo <= valor <= maximo:
            raise ValueError(f"Parâmetro inválido da barra: {chave}.")
    pacotes = []
    slots = range(1, quantidade + 1) if welcome else range(quantidade, 0, -1)
    for slot in slots:
        pacotes.append(bytes([0, 0x14, 2, slot]) + bytes.fromhex(cores[slot - 1]) + bytes([0, int(welcome)]))
    seletor = 1 if quantidade == 1 else 8
    pacotes.append(bytes([0, 8, 0x22, modo, estado["velocidade"], estado["brilho"],
                          seletor, estado["direcao"], int(welcome)]))
    return pacotes


def aplicar_efeito_barra(stream, estado):
    pacotes = pacotes_barra(estado)
    with publicar_json_apos(ESTADO_BARRA, estado):
        enviar_features_rgb(stream, pacotes)


def cor_rgb(valor):
    return isinstance(valor, str) and re.fullmatch("[0-9a-fA-F]{6}", valor) is not None


def enviar_features_rgb(stream, pacotes, pausas=None):
    for indice, pacote in enumerate(pacotes):
        if fcntl.ioctl(stream, 0xc0094806, bytearray(pacote)) != len(pacote):
            raise OSError("Transferência de feature HID incompleta.")
        time.sleep(0.125 if pausas is None else pausas[indice])


def consultar_barra(stream, comandos=(0x80, 0x88)):
    for comando in comandos:
        try:
            enviar_features_rgb(stream, [bytes([0, comando]) + bytes(7)])
            resposta = bytearray(9)
            tamanho = fcntl.ioctl(stream, 0xc0094807, resposta)
        except OSError as exc:
            if exc.errno not in (errno.EPIPE, errno.EOPNOTSUPP):
                raise
            yield f"Consulta {comando:02x} recusada pelo dispositivo: {exc}"
            continue
        if tamanho != len(resposta):
            raise OSError("Resposta HID incompleta na consulta da barra.")
        yield f"Consulta {comando:02x}, resposta bruta {resposta.hex(' ')}"


def ensaiar_barra(stream, registrar):
    observacao = input("Descreva a cor, o sentido e o ritmo atuais da barra: ").strip()
    if not observacao:
        return
    registrar(f"Observação antes do ensaio: {observacao}")
    print("A primeira aplicação substitui o efeito atual. A resposta bruta não é um backup.")
    if input("Aplicar a referência candidata Raindrop azul? [s/N] ").strip().lower() != "s":
        return
    aplicar_efeito_barra(stream, perfil_barra("raindrop"))
    registrar("Referência candidata Raindrop azul enviada.")
    if input("Cor, sentido, ritmo e brilho coincidem com o início? [s/N] ").strip().lower() != "s":
        registrar("Referência sem confirmação. Ensaio encerrado antes do apagamento.")
        return
    registrar("Operador confirmou a referência. Iniciando apagamento por 4 segundos.")
    try:
        enviar_features_rgb(stream, BARRA_APAGADA)
        for resposta in consultar_barra(stream, (0x88,)):
            registrar(resposta)
        time.sleep(4)
        registrar("Aplicando Impact vermelho por 5 segundos.")
        aplicar_efeito_barra(stream, perfil_barra("impact"))
        for resposta in consultar_barra(stream, (0x88,)):
            registrar(resposta)
        time.sleep(5)
    finally:
        aplicar_efeito_barra(stream, perfil_barra("raindrop"))
        registrar("Referência Raindrop azul reenviada.")
    for resposta in consultar_barra(stream, (0x88,)):
        registrar(resposta)
    observacao = input("O que observou no apagamento, no Impact e no retorno ao azul? ")
    registrar(f"Resultado visual: {observacao}")


def pacotes_estado_luz(dispositivo, estado):
    if not isinstance(estado, dict) or type(estado.get("apagado", False)) is not bool:
        raise ValueError(f"Estado de iluminação inválido para {dispositivo}.")
    if dispositivo == "barra":
        pacotes = pacotes_barra(estado)
        return BARRA_APAGADA if estado.get("apagado") else pacotes
    pacotes = pacotes_teclado(estado)
    return list(frames("000000", 0)) if estado.get("apagado") else pacotes


def caminho_estado_luz(dispositivo):
    return ESTADO_BARRA if dispositivo == "barra" else ESTADO_TECLADO


def ler_estado_luz(dispositivo):
    comando = "barra referencia" if dispositivo == "barra" else "uma configuração com rgb"
    return ler_configuracao(caminho_estado_luz(dispositivo), comando)


def memoria_luz(dispositivo, acao, stream=None):
    estado = ler_estado_luz(dispositivo)
    if acao != "retomar":
        estado["apagado"] = acao == "apagar"
    pacotes = pacotes_estado_luz(dispositivo, estado)
    if stream is None:
        return pacotes
    enviar = enviar_features_rgb if dispositivo == "barra" else enviar_teclado
    if acao == "retomar":
        enviar(stream, pacotes)
    else:
        with publicar_json_apos(caminho_estado_luz(dispositivo), estado):
            enviar(stream, pacotes)


# NVRAM_STRUCT do GX 5.24.51.53. Os deslocamentos não incluem os quatro
# bytes de atributos que o efivarfs antepõe ao conteúdo da variável.
def node_barra():
    dispositivo = interface_hid(BARRA_HID_ID, BARRA_DESCRIPTOR)
    if (dispositivo / "driver").resolve().name != "hid-generic":
        raise ValueError("A interface da barra requer hid-generic.")
    return Path("/dev") / dispositivo.parent.name


def operar_welcome_barra(efeito, aplicar):
    # O GX salvou Breathing azul nos quadros 45–65. Raindrop usa uma cor.
    estado = perfil_barra(efeito)
    quantidade = len(estado["paleta"])
    estado["paleta"] = ["0000ff"] * quantidade
    pacotes = [bytes.fromhex("00 1a 00 01 04 00 00 00 01")]
    pacotes.extend(pacotes_barra(estado, welcome=True))
    if not aplicar:
        for pacote in pacotes:
            print(pacote.hex(" "))
        return
    with abrir_iluminacao(node_barra(), 0x7001) as stream:
        enviar_features_rgb(stream, pacotes, pausas=(0.122, *([0.143] * (quantidade - 1)), 0.031, 0))
    print(f"{len(pacotes)} relatórios Welcome de {efeito.capitalize()} azul enviados à barra.")


def operar_welcome_teclado(cor, aplicar):
    # O Gaming do GX usa a mesma paleta antes e depois do controle 1A.
    rgb = bytes.fromhex(cor)

    def paleta(slots):
        return [bytes((0, 0x14, 0, slot)) + rgb + bytes(2) for slot in slots]

    pacotes = [
        *paleta(range(9, 13)),
        bytes.fromhex("00 1a 00 01 04 00 00 00 01"),
        *paleta(range(1, 5)),
        bytes.fromhex("00 08 02 15 03 32 08 00 01"),
    ]
    if not aplicar:
        for pacote in pacotes:
            print(pacote.hex(" "))
        return
    dispositivo = keyboard()
    if (dispositivo / "driver").resolve().name != "hid-generic":
        raise ValueError("A interface do teclado requer hid-generic.")
    node = Path("/dev") / dispositivo.parent.name
    with abrir_iluminacao(node, 0x600b) as stream:
        enviar_features_rgb(stream, pacotes, pausas=(0.016,) * 5 + (0.032,) * 4 + (0,))
    print(f"10 relatórios Welcome do efeito Gaming enviados ao teclado com a cor {cor}.")


def operar_barra(args):
    acao = args.acao
    nome = "raindrop" if acao == "referencia" else acao
    if nome in MODOS_BARRA:
        estado = perfil_barra(nome, args.cor, 75 if args.brilho is None else args.brilho,
                              3 if args.velocidade is None else args.velocidade)
    ensaio = ()
    if acao == "ensaio-efeitos":
        ensaio = (("Single verde", perfil_barra("single"), 5),
                  ("Breathing vermelho", perfil_barra("breathing"), 12))
    elif acao == "ensaio-ajustes":
        ensaio = (("Breathing verde, brilho 75%, velocidade 3", perfil_barra("breathing", "00ff00", 75, 3), 12),
                  ("Breathing verde, brilho 25%, velocidade 3", perfil_barra("breathing", "00ff00", 25, 3), 12),
                  ("Breathing verde, brilho 25%, velocidade 1", perfil_barra("breathing", "00ff00", 25, 1), 12))
    if args.simular:
        if acao in ACOES_MEMORIA:
            for pacote in memoria_luz("barra", acao):
                print(acao, pacote.hex(" "))
            return
        if nome in MODOS_BARRA:
            etapas = [(nome, pacotes_barra(estado))]
        elif ensaio:
            etapas = [(rotulo, pacotes_barra(perfil)) for rotulo, perfil, _ in ensaio]
            etapas.append(("Raindrop azul", pacotes_barra(perfil_barra("raindrop"))))
        else:
            print("Consulta de firmware e de efeito: SET 80 / GET, SET 88 / GET, ID zero.")
            if acao == "consulta":
                return
            referencia = pacotes_barra(perfil_barra("raindrop"))
            etapas = [("referência", referencia), ("apagamento", BARRA_APAGADA),
                      ("Impact", pacotes_barra(perfil_barra("impact"))), ("retorno", referencia)]
        for etapa, pacotes in etapas:
            for pacote in pacotes:
                print(etapa, pacote.hex(" "))
            if acao == "ensaio" and etapa != "referência":
                print("Consulta 88 / GET, ID zero.")
        return
    if acao in ("ensaio", "ensaio-efeitos") and not sys.stdin.isatty():
        raise ValueError("O ensaio requer um terminal para registrar a comparação visual.")
    node = node_barra()
    with abrir_iluminacao(node, 0x7001) as stream:
        if acao in ACOES_MEMORIA:
            memoria_luz("barra", acao, stream)
            print("Barra apagada." if acao == "apagar" else "Estado da barra reaplicado.")
            return
        if nome in MODOS_BARRA:
            aplicar_efeito_barra(stream, estado)
            print(f"Efeito {nome} aplicado à barra.")
            return
        with NamedTemporaryFile(mode="w", dir="/var/tmp", prefix="storm570-barra-",
                                suffix=".log", delete=False) as log:
            print(f"Registro do ensaio em {log.name}", flush=True)

            def registrar(mensagem):
                print(mensagem, flush=True)
                print(datetime.now().astimezone().isoformat(), mensagem, file=log, flush=True)

            registrar(f"Dispositivo {node} USB 048d:7001")
            if ensaio:
                try:
                    for nome, perfil, segundos in ensaio:
                        registrar(f"Aplicando {nome} por {segundos} segundos.")
                        aplicar_efeito_barra(stream, perfil)
                        time.sleep(segundos)
                finally:
                    aplicar_efeito_barra(stream, perfil_barra("raindrop"))
                    registrar("Referência Raindrop azul reenviada.")
                if sys.stdin.isatty():
                    observacao = input("Como ficaram a cor, o brilho, o ritmo, o retorno ao azul e o teclado? ")
                    registrar(f"Resultado visual: {observacao}")
                return
            for resposta in consultar_barra(stream):
                registrar(resposta)
            if acao == "ensaio":
                try:
                    ensaiar_barra(stream, registrar)
                except (EOFError, KeyboardInterrupt):
                    registrar("Ensaio interrompido pelo operador.")
                    raise SystemExit(1)


def frames(color, brightness, position=None, pattern=None, keys=None):
    red, green, blue = bytes.fromhex(color)
    palette = [(255, 0, 0), (0, 255, 0), (0, 0, 255),
               (255, 255, 0), (255, 0, 255), (0, 255, 255)]
    yield "feature", bytes([8, 2, 0x33, 0, brightness, 0, 0, 0])
    for row in range(6):
        colors = [(red, green, blue)] * 21
        if pattern == "linhas":
            colors = [palette[row]] * 21
        elif pattern == "colunas-1":
            colors = [palette[column % 5] for column in range(21)]
        elif pattern == "colunas-2":
            colors = [palette[column // 5] for column in range(21)]
        for marked_row, marked_column in position or []:
            if row == marked_row:
                colors[marked_column] = (255, 0, 0)
        for (key_row, key_column), key_color in (keys or {}).items():
            if row == key_row:
                colors[key_column] = tuple(bytes.fromhex(key_color))
        pixels = bytes(2) + bytes(c[2] for c in colors) + bytes(c[1] for c in colors) + bytes(c[0] for c in colors)
        yield "feature", bytes([0x16, 0, row, 0, 0, 0, 0, 0])
        yield "output", pixels


def pacotes_teclado(estado):
    fundo = estado.get("background")
    brilho = estado.get("brightness")
    teclas = estado.get("keys")
    padrao = estado.get("pattern")
    marcas = estado.get("marks", [])
    if not cor_rgb(fundo) or type(brilho) is not int or not 0 <= brilho <= 50:
        raise ValueError("Cor de fundo ou brilho inválido no estado RGB.")
    if not isinstance(teclas, dict) or not all(k in KEY_POSITIONS and cor_rgb(v) for k, v in teclas.items()):
        raise ValueError("Mapa de teclas inválido no estado RGB.")
    if padrao not in (None, "linhas", "colunas-1", "colunas-2"):
        raise ValueError("Padrão inválido no estado RGB.")
    if not isinstance(marcas, list) or not all(
        isinstance(m, list) and len(m) == 2 and all(type(v) is int for v in m)
        and 0 <= m[0] < 6 and 0 <= m[1] < 21 for m in marcas
    ):
        raise ValueError("Posição marcada inválida no estado RGB.")
    cores = {KEY_POSITIONS[nome]: cor for nome, cor in teclas.items()}
    return list(frames(fundo, brilho, marcas, padrao, cores))


def enviar_teclado(stream, pacotes):
    for tipo, pacote in pacotes:
        if tipo == "feature":
            written = fcntl.ioctl(stream, 0xc0084806, bytearray(pacote))
        else:
            written = os.write(stream.fileno(), pacote)
        if written != len(pacote):
            raise OSError("Transferência HID incompleta. Reaplique a configuração.")


def validar_perfil_luz(perfil):
    if not isinstance(perfil, dict) or type(perfil.get("versao")) is not int or perfil["versao"] != 1:
        raise ValueError("Formato de perfil de iluminação desconhecido.")
    estados = perfil.get("dispositivos")
    if not isinstance(estados, dict) or not estados or estados.keys() - {"teclado", "barra"}:
        raise ValueError("Dispositivos inválidos no perfil de iluminação.")
    for nome, estado in estados.items():
        pacotes_estado_luz(nome, estado)
    return estados


def gravar_estado_luz(nome, stream, estado):
    pacotes = pacotes_estado_luz(nome, estado)
    enviar = enviar_teclado if nome == "teclado" else enviar_features_rgb
    with publicar_json_apos(caminho_estado_luz(nome), estado):
        enviar(stream, pacotes)


def operar_perfil_luz(args):
    salvar = args.acao == "salvar"
    nomes = ("teclado", "barra")
    estados = {}
    if not salvar:
        if args.arquivo is None:
            dados = sys.stdin.buffer.read(65537)
            if len(dados) > 65536:
                raise ValueError("O perfil excede 64 KiB.")
        else:
            dados = args.arquivo.read_text(encoding="utf-8")
        estados = validar_perfil_luz(json.loads(dados))
    if args.dispositivo:
        nomes = (args.dispositivo,)
        if not salvar and args.dispositivo not in estados:
            raise ValueError(f"O perfil não contém {args.dispositivo}.")
    elif not salvar:
        nomes = tuple(nome for nome in nomes if nome in estados)

    if not salvar and args.simular:
        for nome in nomes:
            print(f"{nome} ({len(pacotes_estado_luz(nome, estados[nome]))} relatórios):",
                  json.dumps(estados[nome], ensure_ascii=False))
        return

    with ExitStack() as pilha:
        streams = {}
        for nome in nomes:
            if nome == "teclado":
                dispositivo = keyboard()
                if (dispositivo / "driver").resolve().name != "hid-generic":
                    raise ValueError("A interface do teclado requer hid-generic.")
                node, produto = Path("/dev") / dispositivo.parent.name, 0x600b
            else:
                node, produto = node_barra(), 0x7001
            streams[nome] = pilha.enter_context(abrir_iluminacao(node, produto))

        anteriores = {}
        for nome in nomes:
            if salvar or caminho_estado_luz(nome).exists():
                anteriores[nome] = ler_estado_luz(nome)
                pacotes_estado_luz(nome, anteriores[nome])
        if salvar:
            if args.arquivo is None:
                print(json.dumps({"versao": 1, "dispositivos": anteriores}))
                return
            if args.arquivo.resolve() in (ESTADO_TECLADO.resolve(), ESTADO_BARRA.resolve()):
                raise ValueError("Escolha um arquivo de perfil fora dos estados de sessão.")
            with publicar_json_apos(args.arquivo, {"versao": 1, "dispositivos": anteriores}):
                pass
            print(f"Perfil salvo em {args.arquivo} ({', '.join(nomes)}).")
            return

        tentados = []
        concluidos = []
        try:
            for nome in nomes:
                tentados.append(nome)
                gravar_estado_luz(nome, streams[nome], estados[nome])
                concluidos.append(nome)
        except (OSError, KeyboardInterrupt) as exc:
            resultado = []
            for nome in reversed(tentados):
                if nome not in anteriores:
                    situacao = "perfil aplicado" if nome in concluidos else "estado físico incerto"
                    resultado.append(f"{nome}: {situacao}, sem estado anterior neste boot")
                    continue
                try:
                    gravar_estado_luz(nome, streams[nome], anteriores[nome])
                    resultado.append(f"{nome}: estado anterior reaplicado")
                except OSError as falha:
                    resultado.append(f"{nome}: falha na recuperação ({falha}), estado físico incerto")
            raise OSError(f"Aplicação interrompida ({exc}). " + ". ".join(resultado)) from exc
    print(f"Perfil aplicado ({', '.join(nomes)}).")


def ler_bytes_gpu():
    caminho = WMI / "fan2_candidates"
    if not caminho.exists():
        raise ValueError("A leitura dos dois pares da GPU requer a sonda V2 ou posterior carregada.")
    for _ in range(3):
        campos = dict(item.split("=") for item in caminho.read_text().split())
        if campos["high"] == campos["high_after"]:
            return tuple(int(campos[n], 16) for n in ("high", "low_046b", "low_046d"))
    raise ValueError("O byte alto da GPU mudou nas três leituras. Repita a consulta.")


def referencia_gpu_gx(par):
    origem = LOTES_GPU_GX.get(par)
    if origem is None:
        return "Sem correspondência medida no GX para estes bytes."
    return f"O GX indicou {par} RPM para estes bytes (referência {origem})."


def mostrar_comparacao_gx(alto, baixo_b, baixo_d):
    candidato = alto * 256 + baixo_b
    print(f"GPU · 046c/046b={alto:02x}/{baixo_b:02x} ({candidato})"
          f" · 046c/046d={alto:02x}/{baixo_d:02x} (contador {alto*256 + baixo_d})")
    print(referencia_gpu_gx(candidato))


def resumir_comandos_gpu(leituras):
    # O byte alto da GPU já foi conferido. O comando vem de duas chamadas
    # sysfs, uma de cada lado da leitura dos contadores.
    por_comando = defaultdict(list)
    mudaram = 0
    indefinidos = 0
    for antes, depois, par, contador in leituras:
        if max(antes, depois) > 200:
            indefinidos += 1
        elif antes != depois:
            mudaram += 1
        else:
            por_comando[(antes, par)].append(contador)
    for (comando, par), contadores in sorted(por_comando.items()):
        print(f"  Comando GPU {comando / 2:g}% (1809={comando}) · 046c/046b={par >> 8:02x}/{par & 255:02x}"
              f" · {len(contadores)}/{len(leituras)} leituras · contador 046c/046d {min(contadores)}–{max(contadores)}"
              f" (mediana {median(contadores):g})")
    if mudaram or indefinidos:
        print(f"  Leituras sem associação de comando · {mudaram} com mudança · {indefinidos} fora da escala 0–200")


def summarize_fan_log(path):
    lines = path.read_text().splitlines()
    if len(lines) < 2 or not lines[0].startswith("fase="):
        raise ValueError(f"{path}: coleta vazia ou cabeçalho inválido.")
    pattern = re.compile(r"(\S+) cpu_mC=(\d+|indisponível) main_bytes=([0-9a-f]{2}),([0-9a-f]{2}) "
                         r"second_bytes=([0-9a-f]{2}),([0-9a-f]{2}) mode=([0-9a-f]{2})"
                         r"(?: high=([0-9a-f]{2}) low_046b=([0-9a-f]{2}) low_046d=([0-9a-f]{2}) high_after=([0-9a-f]{2})"
                         r"(?: cmd_1809_antes=(\d{1,3}) cmd_1809_depois=(\d{1,3}))?)?")
    channels = [[], []]
    candidates = []
    comandos_gpu = []
    unstable = 0
    has_v2 = False
    secondary_low = set()
    modes = set()
    temperatures = []
    for number, line in enumerate(lines[1:], 2):
        match = pattern.fullmatch(line)
        if not match:
            raise ValueError(f"{path}:{number}: amostra inválida.")
        _, temp, high1, low1, high2, low2, mode, high, oem, alt, after, antes, depois = match.groups()
        if high is not None:
            has_v2 = True
            if high == after:
                par, contador = int(high + oem, 16), int(high + alt, 16)
                candidates.append((par, contador))
                channels[1].append(contador)
                if antes is not None:
                    comandos_gpu.append((int(antes), int(depois), par, contador))
                secondary_low.add(alt)
            else:
                unstable += 1
        channels[0].append(int(high1 + low1, 16))
        if high is None:
            channels[1].append(int(high2 + low2, 16))
            secondary_low.add(low2)
        modes.add(mode)
        if temp != "indisponível":
            temperatures.append(int(temp) / 1000)
    print(f"{path}: {lines[0]}, {len(lines)-1} amostras, modo={','.join(sorted(modes))}")
    for name, values in zip(("principal", "segundo (046d)" if has_v2 else "segundo legado (046b)"), channels):
        if not values:
            print(f"  {name}: sem amostras estáveis")
            continue
        print(f"  {name}: início={values[0]} fim={values[-1]} mínimo={min(values)} "
              f"mediana={median(values):g} máximo={max(values)} (contagem bruta)")
    print("  Segundo canal, bytes baixos observados:", ", ".join(sorted(secondary_low)))
    if candidates:
        for address, column in zip(("046b", "046d"), zip(*candidates)):
            print(f"  Candidato 0x{address}: faixa={min(column)}..{max(column)} "
                  f"mediana={median(column):g} valores distintos={len(set(column))}")
        por_par = defaultdict(list)
        for par, contador in candidates:
            por_par[par].append(contador)
        for par, contadores in sorted(por_par.items()):
            print(f"  GPU 046c/046b={par >> 8:02x}/{par & 255:02x} · {len(contadores)}/{len(candidates)} leituras estáveis"
                  f" · contador 046c/046d {min(contadores)}–{max(contadores)}"
                  f" · {referencia_gpu_gx(par)}")
    resumir_comandos_gpu(comandos_gpu)
    if unstable:
        print(f"  Amostras excluídas da comparação de endereços por mudança do byte alto: {unstable}")
    if temperatures:
        print(f"  CPU: {min(temperatures):g} a {max(temperatures):g} °C")


def ler_banco(linhas, secao):
    cabecalho = linhas[0] if linhas else ""
    seletores = re.fullmatch(
        r"mode_0751=([0-9a-f]{2}) split_07c5=([0-9a-f]{2}) enable_07c6=([0-9a-f]{2}) "
        r"direct_1804=[0-9a-f]{2} direct_1809=[0-9a-f]{2}", cabecalho)
    if not seletores:
        raise ValueError(f"{secao}: leitura dos seletores incompleta.")
    if len(linhas) != 7:
        raise ValueError(f"{secao}: imagem de 96 bytes incompleta.")
    banco = bytearray()
    for addr, linha in zip(range(0xf00, 0xf60, 16), linhas[1:]):
        if not re.fullmatch(f"{addr:04x}:" + r"( [0-9a-f]{2}){16}", linha):
            raise ValueError(f"{secao}: linha inválida em {addr:04x}.")
        banco.extend(bytes.fromhex(linha[5:]))
    return seletores.groups(), banco


def conferir_banco_inativo(linhas, secao):
    seletores, banco = ler_banco(linhas, secao)
    if seletores != ("00", "20", "00"):
        raise ValueError(f"{secao}: 0751/07c5/07c6 em {'/'.join(seletores)}. "
                         "A bancada de duas curvas requer 00/20/00.")
    if any(banco):
        raise ValueError(f"{secao}: imagem de 96 bytes incompleta ou diferente de zero.")


def consultar_base_bancada():
    fase = WMI / "fan_curve_phase"
    if not fase.exists():
        raise ValueError("Carregue a sonda V39 para ler a base da bancada.")
    atual = fase.read_text().strip()
    if atual != "idle":
        raise ValueError(f"Sonda em {atual}. A bancada requer fase idle.")
    estado = (WMI / "fan_control_state").read_text()
    print(estado, end="", flush=True)
    if (WMI / "fan_profile_state").exists():
        conferir_perfil_bancada()
    conferir_banco_inativo(estado.splitlines(), "Base")
    print("Base de duas curvas conferida em leitura. Seletores 00/20/00 e 96 bytes zerados.")


def ler_perfil_nativo():
    linha = (WMI / "fan_profile_state").read_text().strip()
    registro = re.fullmatch(r"mode_0751=(?P<modo>[0-9a-f]{2}) split_07c5=(?P<split>[0-9a-f]{2}) "
                            r"enable_07c6=(?P<banco>[0-9a-f]{2}) profile_0741=(?P<perfil>[0-9a-f]{2}) "
                            r"flags_0727=(?P<flags>[0-9a-f]{2})", linha)
    if not registro:
        raise ValueError("Leitura de fan_profile_state incompleta.")
    return linha, registro.groupdict()


BASE_M4T1 = {"modo": ("00",), "split": ("20",), "banco": ("00",),
             "perfil": ("00", "04"), "flags": ("c0",)}


def divergencias_base(campos):
    return [k for k, aceitos in BASE_M4T1.items() if campos[k] not in aceitos]


def conferir_perfil_bancada(perfil_de_retorno=None):
    linha, campos = ler_perfil_nativo()
    print(linha, flush=True)
    if divergencias_base(campos):
        raise ValueError("A bancada requer 0751/07c5/07c6=00/20/00, 0741=00 ou 04 e 0727=c0.")
    if perfil_de_retorno is not None and campos["perfil"] != perfil_de_retorno:
        raise ValueError(f"O EC devolveu 0741={campos['perfil']}. O perfil de entrada era {perfil_de_retorno}.")


def ler_sessao():
    return dict(item.split("=") for item in (WMI / "fan_session").read_text().split())


REGISTROS = dict(modo="0751", split="07c5", banco="07c6", perfil="0741", flags="0727")


def amostra_curvas(*, completo):
    """O monitor leve não toma a trava do EC por uma leitura de 96 bytes."""
    sessao = ler_sessao()
    if sessao.get("phase") != "idle" or not sessao.get("attempt", "").isdecimal():
        raise ValueError("A coleta de seletores exige uma sessão em repouso.")
    if (not all(sessao.get(k, "").isdecimal() for k in ("checks", "total"))
            or int(sessao["checks"]) > int(sessao["total"])):
        raise ValueError("Contadores da sessão inválidos.")
    linha, campos = ler_perfil_nativo()
    banco = None
    if completo:
        linhas = (WMI / "fan_control_state").read_text().splitlines()
        seletores, banco = ler_banco(linhas, "Diagnóstico")
        if ler_perfil_nativo()[0] != linha or seletores != (campos["modo"], campos["split"], campos["banco"]):
            raise BlockingIOError(errno.EAGAIN, "Seletores mudaram durante a leitura.")
    if ler_sessao() != sessao:
        raise BlockingIOError(errno.EAGAIN, "Sessão mudou durante a leitura.")
    return sessao, linha, campos, banco


def diagnostico_curvas(*, completo=True):
    sessao, linha, campos, banco = amostra_curvas(completo=completo)
    diferencas = [REGISTROS[k] for k in divergencias_base(campos)]
    resumo = f"{linha} · tentativa {sessao['attempt']}"
    if completo:
        resumo += f" · {banco.count(0)}/96 bytes zerados"
        if any(banco):
            diferencas.append("0f00–0f5f")
    if diferencas:
        return resumo + " · divergências M4T1 em " + ", ".join(diferencas)
    return resumo + (" · base M4T1 compatível" if completo else " · seletores M4T1, tabela não conferida")


# Mesmas bases de tests/test-transacao-custom.c. O conteúdo do banco GX
# é desconhecido. Os bytes sentinela do ensaio nunca são uma referência física.
BASES_CUSTOM = {
    "GX": ("20", "04", "01"),
    "Linux de bancada": ("20", "00", "04"),
    "V47 após retomada": ("08", "00", "80"),
    "V48 ciclo nativo": ("08", "00", "00"),
}


def contexto_custom():
    if (WMI / "driver").resolve().name != "storm570_wmi":
        raise ValueError("Vínculo WMI inesperado.")
    versao = (WMI / "driver/module/version").read_text().strip()
    if versao not in ("47", "48", "49"):
        raise ValueError("A comparação requer a V47, V48 ou V49.")
    if (WMI / "fan_curve_phase").read_text().strip() != "idle":
        raise ValueError("A comparação requer a fase idle.")
    fonte = AC_ONLINE.read_text().strip()
    capacidades = (WMI / "fan_capabilities").read_text().strip()
    erro = (WMI / "fan_curve_error").read_text().strip()
    if fonte not in ("0", "1") or not re.fullmatch(
            r"model_0740=[0-9a-f]{2} status_078e=[0-9a-f]{2} bit6=[01]", capacidades):
        raise ValueError("Alimentação ou identificação do EC inválida.")
    if not re.fullmatch(r"attempt=[0-9]+ operation=\S+(?: .*)?", erro):
        raise ValueError("Registro de tentativas incompleto.")
    return versao, fonte, capacidades, erro


def temperaturas_custom(sensor):
    return tuple(int((sensor / f"temp{i}_input").read_text()) for i in (1, 2))


def comparar_custom(campos, banco):
    atual = tuple(campos[k] for k in REGISTROS)
    for nome, (split, enable, perfil) in BASES_CUSTOM.items():
        for fase, modo, flags in (("Office", "a0", "80"), ("Custom", "00", "c0")):
            alvo = (modo, split, enable, perfil, flags)
            dif = [addr for addr, a, b in zip(REGISTROS.values(), atual, alvo) if a != b]
            if enable == "00" and any(banco):
                dif.append("0f00–0f5f")
            resultado = "diverge em " + ", ".join(dif) if dif else "coincide"
            if enable == "04":
                resultado += " (só seletores, tabela GX desconhecida)"
            yield f"{nome} · {fase} {'/'.join(alvo)} · {resultado}"


def sonda_custom():
    """Leitura pontual. O atributo fan_custom_probe contém um experimento de escrita."""
    contexto = contexto_custom()
    versao, fonte, capacidades, erro = contexto
    sensor = sensor_hwmon()
    antes = temperaturas_custom(sensor)
    sessao, linha, campos, banco = amostra_curvas(completo=True)
    depois = temperaturas_custom(sensor)
    if contexto_custom() != contexto or ler_sessao() != sessao or ler_perfil_nativo()[0] != linha:
        raise BlockingIOError(errno.EAGAIN, "Contexto mudou durante a coleta. Amostra descartada.")

    bloqueios = []
    if capacidades != "model_0740=1a status_078e=fc bit6=1":
        bloqueios.append("identificação esperada 0740/078e=1a/fc")
    if fonte != "1":
        bloqueios.append("sem fonte conectada")
    if not all(0 < t < 75000 for t in antes + depois):
        bloqueios.append("temperatura inválida ou a partir de 75 °C")
    if not re.fullmatch(r"attempt=[0-9]+ operation=none", erro):
        bloqueios.append("falha registrada no módulo")

    def graus(par):
        return "/".join(f"{t / 1000:g}" for t in par)

    print(f"V{versao} · {'tomada' if fonte == '1' else 'bateria'} · idle · sessão {sessao['attempt']} · {erro}")
    print(f"{capacidades} · CPU/GPU {graus(antes)} → {graus(depois)} °C")
    print(f"{linha} · {banco.count(0)}/96 bytes zerados")
    print("Referências em " + "/".join(REGISTROS.values()))
    for comparacao in comparar_custom(campos, banco):
        print(comparacao)
    projetado = dict(campos, modo="00", flags="c0")
    restantes = [REGISTROS[k] for k in divergencias_base(projetado)]
    if any(banco):
        restantes.append("0f00–0f5f")
    print("Hipótese 0751/0727=00/c0 · divergências restantes para M4T1 · "
          + (", ".join(restantes) or "nenhuma nos seletores e no banco"))
    print("Restrições adicionais · " + (", ".join(bloqueios) or "nenhuma detectada"))
    # A base do antigo ensaio de flag é distinta da base para curvas M4T1.
    flag = tuple(campos[k] for k in REGISTROS) == ("00", "60", "00", "04", "80")
    for nome, coincide in (("Ensaio de flag 00/60/00/04/80", flag),
                           ("Curvas M4T1", not divergencias_base(campos))):
        print(f"{nome} · " + ("pré-condições observadas" if coincide and not any(banco) and not bloqueios
                             else "pré-condições ausentes"))
    print("Somente leitura. A transição física para Custom continua sem validação.")


def observar_curvas(segundos):
    if not 0 <= segundos <= 900:
        raise ValueError("Use de 0 a 900 segundos.")
    fim = time.monotonic() + segundos
    anterior = None
    leituras = disputas = 0
    while True:
        try:
            resumo = diagnostico_curvas(completo=not segundos)
            leituras += 1
            if resumo != anterior:
                print(datetime.now().astimezone().isoformat(timespec="seconds"), resumo, flush=True)
                anterior = resumo
        except OSError as exc:
            if not segundos or (not isinstance(exc, BlockingIOError) and exc.errno not in (errno.EBUSY, errno.EAGAIN)):
                raise
            disputas += 1
            anterior = None
        if time.monotonic() >= fim:
            break
        time.sleep(min(2, max(0, fim - time.monotonic())))
    if not leituras:
        raise ValueError("Nenhuma leitura estável durante a coleta.")
    if segundos:
        print(f"Leituras estáveis: {leituras} · ocupações ou transições: {disputas}")


def verificar_retorno(tentativa=None, *, exigir_parada=False):
    sessao = ler_sessao()
    if not exigir_parada:
        if sessao["phase"] != "idle" or int(sessao["checks"]) == 0:
            raise ValueError("Aguarde o término de uma sessão temporizada com medições.")
    if tentativa is None:
        tentativa = sessao["attempt"]
    esperado = f"attempt={tentativa} operation=none"
    # fan_curve_error takes snapshot_lock and waits for the writer's cleanup.
    erro = WMI / "fan_curve_error"
    if erro.read_text().strip() != esperado or sessao["attempt"] != tentativa:
        raise ValueError("A sonda registra outra tentativa ou uma falha de controle.")
    amostras = (WMI / "fan_m4t1_samples").read_text().splitlines()
    base = [l.removeprefix("profile_base_0741=") for l in amostras if l.startswith("profile_base_0741=")]
    perfis = [l for l in amostras if l.startswith("profile[")]
    if (len(base) != 1 or base[0] not in ("00", "04") or not perfis or
            not re.fullmatch(rf"profile\[\d+\] 0741={base[0]} 0727=c0", perfis[-1]) or
            "active_image_checks=2/2" not in amostras or not any(l.startswith("return 00 20 00 ") for l in amostras)):
        raise ValueError("Perfil, imagem ativa ou amostra de retorno sem confirmação.")
    if exigir_parada and "session_stopped=1" not in amostras:
        raise ValueError("O registro da tentativa não confirma o encerramento antecipado.")
    conferir_banco_inativo((WMI / "fan_control_state").read_text().splitlines(), "Estado atual")
    if (WMI / "fan_profile_state").exists():
        conferir_perfil_bancada(base[0])
    if erro.read_text().strip() != esperado or (WMI / "fan_curve_phase").read_text().strip() != "idle":
        raise ValueError("O estado da sonda mudou durante a conferência.")
    print(f"Tentativa {tentativa} em idle. Perfil de retorno 0x{base[0]}, seletores 00/20/00 e 96 bytes zerados.")


def verificar_pulso(path, curvas_esperadas=None, mostrar_amostras=False):
    """Confere um único pulso split-curves da V31, inclusive logs já existentes."""
    lines = path.read_text().splitlines()
    if sum(line.startswith("Operacao ") for line in lines) != 1 or not re.match(r"Operacao split-curves(?:-60s|-[2-5]min)?=", lines[0]):
        raise ValueError("Esperado um único pulso V31 de duas curvas.")
    curves = lines[0].split("=", 1)[1].split("/")
    if len(curves) != 2 or any(not re.fullmatch(r"(?:[0-9]{1,3},){15}[0-9]{1,3}", c) for c in curves):
        raise ValueError("Curvas incompletas no registro da operação.")
    cpu, gpu = ([int(p) for p in c.split(",")] for c in curves)
    if any(p > 100 for p in cpu + gpu):
        raise ValueError("Porcentagem fora da escala.")
    if curvas_esperadas is not None:
        for canal, observados, esperados in zip(("CPU", "GPU"), (cpu, gpu), curvas_esperadas):
            for indice, (observado, esperado) in enumerate(zip(observados, map(int, esperados.split(",")))):
                if observado != esperado:
                    raise ValueError(f"{canal} T{indice} diverge: log {observado}%, perfil solicitado {esperado}%.")
    for section in ("Base", "Retorno"):
        if lines.count(section) != 1:
            raise ValueError(f"Seção {section} ausente ou duplicada.")
        start = lines.index(section) + 1
        conferir_banco_inativo(lines[start:start + 7], section)
    if ("idle" not in lines or "active_image_checks=2/2" not in lines or
            not any(re.fullmatch(r"attempt=\d+ operation=none", line) for line in lines) or
            "Pulso concluido, seletores restaurados e banco zerado." not in lines):
        raise ValueError("O log não confirma a conclusão e as duas verificações da imagem.")
    previstas = [l.removeprefix("profile_attempt=") for l in lines if l.startswith("profile_attempt=")]
    if previstas and (len(previstas) != 1 or not previstas[0].isdecimal() or
                      f"attempt={previstas[0]} operation=none" not in lines):
        raise ValueError("O retorno no log pertence a outra tentativa de perfil.")
    confirmadas = [l.removeprefix("profile_return_verified=") for l in lines if l.startswith("profile_return_verified=")]
    if previstas != confirmadas:
        raise ValueError("Falta a releitura final do firmware para a tentativa de perfil.")
    base = [line.split("=")[1] for line in lines if line.startswith("profile_base_0741=")]
    if len(base) != 1 or base[0] not in ("00", "04"):
        raise ValueError("Perfil inicial ausente ou inesperado.")
    minutos = re.match(r"Operacao split-curves-([2-5])min=", lines[0])
    stride = int(minutos[1]) if minutos else 1
    nominal = 6 * stride
    history = [line for line in lines if line.startswith("timed[")]
    stopped = "session_stopped=1" in lines
    total = len(history) if stopped else nominal
    if stopped and (not 0 < total < nominal or "timed_history=1" not in lines):
        raise ValueError("Histórico do encerramento antecipado inválido.")
    pedidos = [line for line in lines if line.startswith("stop_test_attempt=")]
    if pedidos:
        attempt = pedidos[0].partition("=")[2]
        if (len(pedidos) != 1 or not attempt.isdecimal() or
                f"attempt={attempt} operation=none" not in lines or not stopped):
            raise ValueError("O log não confirma o encerramento antecipado da tentativa solicitada.")
    grupos = total // stride
    profiles = [f"profile[{i}] 0741={v} 0727=c0" for i, v in enumerate([base[0]] * 7 + ["01"] * grupos + base)]
    if [line for line in lines if line.startswith("profile[")] != profiles:
        raise ValueError("Sequência de perfil diferente da esperada.")
    points = " ".join(f"{v*2:02x}" for v in gpu[:4])
    if [line for line in lines if line.startswith("gpu_T0_T3[")] != [
            f"gpu_T0_T3[{i}] {points}" for i in range(1, 7 + grupos)]:
        raise ValueError("Leituras T0–T3 da GPU ausentes ou divergentes.")
    active = [bytes.fromhex(line[8:]) for line in lines if line.startswith("enabled ")]
    if len(active) != 6 + grupos or any(len(row) != 11 or row[:3] != bytes.fromhex("00 a0 04") for row in active):
        raise ValueError("Amostras ativas incompletas ou seletores inesperados.")
    checks = [line for line in lines if line.startswith("session_checks=")]
    samples = active[6:]
    tempos_ms = []
    exige_historico = "timed_history=1" in lines or (minutos and minutos[1] in ("2", "3", "4"))
    if mostrar_amostras and not history:
        raise ValueError("Este log não contém medições com tempo registrado.")
    if minutos or checks or history or exige_historico:
        match = re.fullmatch(rf"session_checks={total} cpu_peak=(\d+) gpu_peak=(\d+)", checks[0]) if len(checks) == 1 else None
        if not match:
            raise ValueError("Registro de verificações térmicas incompleto.")
        if history or exige_historico:
            if len(history) != total:
                raise ValueError("Histórico temporizado incompleto.")
            samples = []
            previous_ms = 0
            for index, line in enumerate(history, 1):
                entry = re.fullmatch(rf"timed\[{index}\] (\d+) ((?:[0-9a-f]{{2}} ){{10}}[0-9a-f]{{2}})", line)
                if not entry or int(entry[1]) <= previous_ms:
                    raise ValueError("Índice ou tempo inválido no histórico temporizado.")
                previous_ms = int(entry[1])
                tempos_ms.append(previous_ms)
                row = bytes.fromhex(entry[2])
                if row[:3] != bytes.fromhex("00 a0 04") or any(not 0 < t < 75 for t in row[3:5]):
                    raise ValueError("Estado do EC inesperado no histórico.")
                samples.append(row)
            if samples[stride - 1::stride] != active[6:]:
                raise ValueError("Histórico diverge das seis amostras de referência.")
            desvio = previous_ms / 1000 - total * 10
            print(f"Histórico de {total} leituras, última em {previous_ms / 1000:.3f} s "
                  f"(diferença para o tempo nominal {desvio:+.3f} s)")
        for coluna, campo in ((3, 1), (4, 2)):
            pico = int(match[campo])
            observado = max(row[coluna] for row in samples)
            if not observado <= pico < 75 or ((history or not minutos) and observado != pico):
                raise ValueError("Pico térmico incompatível com as amostras.")
        if stopped:
            print(f"Sessão encerrada a pedido após {total}/{nominal} verificações.")
        print(f"{total} verificações térmicas, máximas CPU {match[1]} °C e GPU {match[2]} °C")
    if mostrar_amostras:
        print("Tempo (s)   CPU °C   GPU °C   CPU %   GPU %   Cont. CPU   Cont. GPU")
        for tempo, row in zip(tempos_ms, samples):
            print(f"{tempo / 1000:9.3f} {row[3]:8} {row[4]:8} {row[5]/2:7g} {row[6]/2:7g}"
                  f" {int.from_bytes(row[7:9], 'big'):11} {int.from_bytes(row[9:11], 'big'):11}")
    for label, cmd, counter in (("CPU", 5, 7), ("GPU", 6, 9)):
        values = [row[cmd] / 2 for row in samples]
        counts = [int.from_bytes(row[counter:counter + 2], "big") for row in samples]
        if history:
            print(f"{label}, {len(samples)} leituras: comando {min(values):g}–{max(values):g}%"
                  f" | contador {min(counts)}–{max(counts)}")
        else:
            commands = ", ".join(f"{v:g}%" for v in values)
            print(f"{label}, amostras 7–12: {commands} | contador {min(counts)}–{max(counts)}")
    print("Imagem ativa 2/2; perfil e seletores restaurados; 96 bytes zerados.")


def mostrar_sessao(fields):
    print(f"Fase atual {fields['phase']}")
    if fields["total"] == "0":
        print("Nenhuma sessão temporizada registrada.")
        return
    print(f"Última sessão temporizada {fields['attempt']} · verificações {fields['checks']}/{fields['total']}")
    if fields["checks"] != "0":
        for canal in ("cpu", "gpu"):
            duty = int(fields[f"{canal}_duty"]) / 2
            print(f"{canal.upper()}  {fields[f'{canal}_temp']} °C  {duty:g}%  contador {fields[f'{canal}_count']}")


def sensor_hwmon():
    for path in (WMI / "hwmon").glob("hwmon*"):
        if (path / "name").read_text().strip() == "avell570":
            labels = [(path / f"temp{i}_label").read_text().strip() for i in (1, 2)]
            if labels != ["CPU", "GPU"]:
                raise ValueError(f"Canais hwmon inesperados: {labels}")
            return path
    raise ValueError("Sensor avell570 ausente. Carregue a V38 com --hwmon.")


def ler_hwmon(sensor):
    return [int((sensor / campo).read_text()) for campo in ("temp1_input", "pwm1", "temp2_input", "pwm2")]


def comparar_hwmon(sensor, sessao, reler):
    try:
        valores = ler_hwmon(sensor)
    except BlockingIOError:
        return None
    if reler() != sessao:
        return None
    esperados = []
    for canal in ("cpu", "gpu"):
        esperados.append(1000 * int(sessao[f"{canal}_temp"]))
        esperados.append((255 * int(sessao[f"{canal}_duty"]) + 100) // 200)
    if valores != esperados:
        raise ValueError(f"hwmon (temp1_input, pwm1, temp2_input, pwm2): lido {valores}, esperado {esperados}")
    print(f"hwmon amostra {sessao['checks']} · PWM CPU {valores[1]}/255 · GPU {valores[3]}/255", flush=True)
    return valores[1] != valores[3]


def acompanhar_pulso(comando, validar_hwmon=False):
    node = WMI / "fan_session"

    def ler():
        try:
            return dict(item.split("=") for item in node.read_text().split())
        except FileNotFoundError:
            return {}

    sensor = sensor_hwmon() if validar_hwmon else None
    comparadas = 0
    distintos = 0
    erro = None
    anterior = ler()
    tentativa = anterior.get("attempt")
    ultimo = None
    with subprocess.Popen(comando) as proc:
        while True:
            try:
                status = proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                status = None
            atual = ler()
            if not atual:
                tentativa = None
            elif atual["attempt"] != tentativa and atual["total"] != "0" and atual != ultimo:
                mostrar_sessao(atual)
                sys.stdout.flush()
                if sensor and not erro and atual["phase"] == "active" and int(atual["checks"]):
                    try:
                        distinto = comparar_hwmon(sensor, atual, ler)
                    except (OSError, ValueError) as exc:
                        erro = str(exc)
                    else:
                        if distinto is None and status is None:
                            continue
                        if distinto is not None:
                            comparadas += 1
                            distintos += int(distinto)
                ultimo = atual
            if status is not None:
                if sensor and status == 0:
                    if erro:
                        raise ValueError(erro)
                    if not distintos:
                        raise ValueError(f"{comparadas} comparações hwmon, nenhuma com PWM distinto nos dois canais.")
                    print(f"hwmon conferido em {comparadas} amostras, {distintos} com comandos distintos.")
                return status


def caminho_log(valor):
    caminho = Path(valor)
    if caminho.parent == Path(".") and not caminho.exists():
        pasta = Path(__file__).resolve().parents[1] / "logs" / "linux"
        for candidato in (pasta / "novos" / caminho.name, pasta / caminho.name):
            if candidato.is_file():
                return candidato
    return caminho


def opcoes_curva(parser):
    for canal in ("cpu", "gpu"):
        parser.add_argument(f"--piso-{canal}", type=int, default=0, metavar="%",
                            help=f"piso da curva {canal.upper()} em porcentagem")
        parser.add_argument(f"--ponto-{canal}", action="append", default=[], metavar="Tn=%",
                            help="ajusta um ponto do perfil importado; pode ser repetido")


def preparar_curvas(args, nome):
    pasta = Path(__file__).resolve().parent
    ajustes = []
    for canal in ("cpu", "gpu"):
        for ponto in getattr(args, f"ponto_{canal}"):
            ajustes.extend([f"--ponto-{canal}", ponto])
    if getattr(args, "salvar", None) is not None:
        ajustes.extend(["--salvar", str(args.salvar)])
    conversao = subprocess.run(
        [sys.executable, pasta / "comparar-tabelas-oem.py", "--curvas-linux", nome,
         "--piso-cpu", str(args.piso_cpu), "--piso-gpu", str(args.piso_gpu), *ajustes, "--", args.arquivo],
        stdout=subprocess.PIPE, text=True)
    if conversao.returncode:
        raise SystemExit(conversao.returncode)
    cpu, gpu = conversao.stdout.strip().split("/")
    print(f"{nome} — porcentagens de T0 a T15\nCPU  {cpu}\nGPU  {gpu}", flush=True)
    return cpu, gpu


def voltar_ao_firmware(tentativa=None, *, exigir_ativa=False, aguardar_inicio=True):
    sessao = ler_sessao()
    alvo_explicito = tentativa is not None
    if tentativa is None:
        tentativa = sessao["attempt"]
    if sessao["attempt"] != tentativa:
        raise ValueError(f"Tentativa {tentativa} desatualizada. A sonda informa {sessao['attempt']}.")
    if sessao["phase"] == "idle" and not exigir_ativa:
        if alvo_explicito or int(sessao["checks"]):
            verificar_retorno(tentativa)
        else:
            # O escritor pode estar verificando a base, antes de existir tentativa.
            dispositivo = os.open(WMI, os.O_RDONLY | os.O_DIRECTORY)
            try:
                fcntl.flock(dispositivo, fcntl.LOCK_SH | fcntl.LOCK_NB)
                if ler_sessao() != sessao:
                    raise ValueError("A sessão mudou durante a consulta. Confira o estado.")
                print("Sonda em idle, sem sessão de curvas ativa.")
            except BlockingIOError as exc:
                raise ValueError("Bancada em uso. Consulte o estado para identificar a tentativa.") from exc
            finally:
                os.close(dispositivo)
        return
    if (aguardar_inicio and sessao["phase"] in ("staging", "active") and
            sessao["checks"] == "0" and int(sessao["total"])):
        print(f"Aguardando a primeira medição da tentativa {tentativa} para pedir a parada.", flush=True)
        limite = time.monotonic() + 120
        while sessao["phase"] in ("staging", "active") and sessao["checks"] == "0":
            if time.monotonic() >= limite:
                raise ValueError("Primeira medição ainda pendente. Consulte o estado da sonda.")
            time.sleep(0.25)
            sessao = ler_sessao()
            if sessao["attempt"] != tentativa:
                raise ValueError("A tentativa mudou durante a espera pela primeira medição.")
    if sessao["phase"] != "active" or not 0 < int(sessao["checks"]) < int(sessao["total"]):
        raise ValueError(f"Tentativa {tentativa} em {sessao['phase']} · {sessao['checks']}/{sessao['total']}. "
                         "A parada antecipada está disponível a partir da primeira medição ativa.")
    if os.environ.get("AVELL_CURVA_GTK") == "1":
        escritor = ["/usr/bin/pkexec", "--disable-internal-agent", "/usr/bin/dd"]
    else:
        escritor = ["sudo", "-n", "dd"] if os.environ.get("AVELL_SUDO_NAO_INTERATIVO") == "1" else ["sudo", "dd"]
    pedido = subprocess.run([*escritor, f"of={WMI / 'fan_session_stop'}", "bs=4096", "count=1",
                             "iflag=fullblock", "conv=nocreat,notrunc", "status=none"],
                            input=tentativa + "\n", text=True)
    if pedido.returncode:
        raise SystemExit(pedido.returncode)
    print(f"Parada solicitada para a tentativa {tentativa}. Conferindo o retorno ao firmware.", flush=True)
    verificar_retorno(tentativa, exigir_parada=True)


def aplicar_perfil(args):
    if not args.arquivo.is_file() or args.arquivo.suffix != ".json":
        raise ValueError("Informe o arquivo .json do perfil de ventoinhas.")
    cpu, gpu = preparar_curvas(args, args.arquivo.stem)
    print(f"O driver inicia o retorno ao firmware após {args.minutos} min de perfil ativo.", flush=True)
    if args.simular:
        print("Prévia concluída.")
        return
    if not (WMI / "fan_profile_state").exists():
        raise ValueError("O controle de perfis requer a V40 ou posterior carregada.")
    if args.substituir is not None:
        voltar_ao_firmware(args.substituir, exigir_ativa=True)
    modo = "--curvas-60s" if args.minutos == 1 else f"--curvas-{args.minutos}min"
    script = Path(__file__).resolve().with_name("testar-gpu-t1-linux.sh")
    returncode = acompanhar_pulso(["bash", script, "--perfil-temporario", args.substituir or "nova", modo, cpu, gpu])
    if returncode:
        raise SystemExit(returncode)


def adicionar_comandos_bancada(commands):
    commands.add_parser("status")
    commands.add_parser("base-bancada", help="confere em leitura a fase, os seletores e os 96 bytes antes do pulso")
    retorno = commands.add_parser("verificar-retorno", help="confere o retorno da última sessão e relê o banco do EC")
    retorno.add_argument("--tentativa", help="exige que o retorno pertença a esta tentativa")
    commands.add_parser("encerrar-sessao", help="solicita a restauração da sessão temporizada em andamento")
    fan = commands.add_parser("fan", help="lê a telemetria das duas ventoinhas")
    leitura = fan.add_mutually_exclusive_group()
    leitura.add_argument("--hwmon", action="store_true", help="mostra temperaturas e comandos PWM do sensor avell570")
    leitura.add_argument("--sessao", action="store_true", help="lê a última amostra da sessão temporizada, requer a V34")
    leitura.add_argument("--decodificar", action="store_true", help="mostra os dois canais em contagens, requer a sonda V2")
    leitura.add_argument("--comparar-gx", action="store_true", help="compara os bytes da GPU com a indicação observada no GX")
    logs = commands.add_parser("comparar", help="resume coletas por fase, sem acessar o hardware")
    logs.add_argument("arquivos", type=caminho_log, nargs="+")
    verify = commands.add_parser("verificar-pulso", help="confere um log de duas curvas da V31")
    verify.add_argument("log", type=caminho_log)
    verify.add_argument("--amostras", action="store_true", help="mostra todas as medições com tempo registrado")
    controle = commands.add_parser("perfil", help="controla perfis temporários de ventoinhas em porcentagem")
    acoes = controle.add_subparsers(dest="acao_perfil", required=True)
    acoes.add_parser("estado", help="consulta a fase do driver, a tentativa e as últimas medições")
    acoes.add_parser("sonda-custom", help="compara as quatro bases de entrada e saída de Custom, somente leitura")
    diagnostico = acoes.add_parser("diagnostico", help="compara seletores e tabela com a base M4T1, sem escrita")
    leitura_curta = diagnostico.add_mutually_exclusive_group()
    leitura_curta.add_argument("--seletores", action="store_true", help="consulta única sem ler a tabela")
    leitura_curta.add_argument("--observar", type=int, default=0, metavar="SEGUNDOS",
                               help="acompanha só os seletores por até 900 segundos, sem ler a tabela")
    automatico = acoes.add_parser("automatico", help="devolve as curvas ao firmware e confere o retorno")
    automatico.add_argument("--tentativa", help="aceita apenas o identificador informado")
    aplicar = acoes.add_parser("aplicar", help="aplica as duas curvas até o fim do prazo")
    aplicar.add_argument("arquivo", type=Path, help="tabela GX ou perfil Linux salvo em JSON")
    aplicar.add_argument("--minutos", required=True, type=int, choices=range(1, 6))
    aplicar.add_argument("--substituir", metavar="TENTATIVA", help="encerra esta tentativa antes de aplicar o perfil")
    aplicar.add_argument("--simular", action="store_true", help="valida e mostra as curvas sem acessar o EC")
    opcoes_curva(aplicar)


AJUDANTE = "/usr/libexec/avell-luz-controle"


def via_polkit(args, escopo):
    comando = ["/usr/bin/pkexec", AJUDANTE, escopo]
    if args.command != "perfil-luz":
        return subprocess.run(comando + sys.argv[1:]).returncode
    comando.extend(["perfil-luz", args.acao])
    if args.dispositivo:
        comando.extend(["--dispositivo", args.dispositivo])
    if args.acao == "aplicar":
        dados = args.arquivo.read_bytes()
        if len(dados) > 65536:
            raise ValueError("O perfil excede 64 KiB.")
        validar_perfil_luz(json.loads(dados))
        return subprocess.run(comando, input=dados).returncode
    resultado = subprocess.run(comando, stdout=subprocess.PIPE)
    if resultado.returncode == 0:
        perfil = json.loads(resultado.stdout)
        validar_perfil_luz(perfil)
        with publicar_json_apos(args.arquivo, perfil):
            pass
        print(f"Perfil salvo em {args.arquivo}.")
    return resultado.returncode


def main(*, ajudante=False, iluminacao=False):
    escopo = None
    if ajudante:
        if len(sys.argv) < 2 or sys.argv[1] not in ("sessao", "partida"):
            raise ValueError("Operação de iluminação desconhecida.")
        escopo = sys.argv.pop(1)
    descricao = "Controle de iluminação do Avell STORM 570 TI no Linux." if iluminacao else __doc__
    parser = argparse.ArgumentParser(description=descricao)
    commands = parser.add_subparsers(dest="command", required=True)
    if not iluminacao:
        adicionar_comandos_bancada(commands)
    luz = commands.add_parser("perfil-luz", help="salva e aplica perfis de iluminação da sessão")
    acoes_luz = luz.add_subparsers(dest="acao", required=True)
    salvar_luz = acoes_luz.add_parser("salvar", help="salva a última composição aplicada pela CLI")
    aplicar_luz = acoes_luz.add_parser("aplicar", help="reaplica as composições do perfil")
    for acao_luz in (salvar_luz, aplicar_luz):
        if ajudante:
            acao_luz.set_defaults(arquivo=None)
        else:
            acao_luz.add_argument("arquivo", type=Path, help="arquivo JSON do perfil")
        acao_luz.add_argument("--dispositivo", choices=("teclado", "barra"), help="seleciona um dispositivo")
    aplicar_luz.add_argument("--simular", action="store_true", help="valida e mostra o perfil offline")
    welcome = commands.add_parser("welcome", help="prepara a iluminação de partida por USB")
    acoes = welcome.add_subparsers(dest="acao", required=True)
    usb = acoes.add_parser("salvar-usb", help="prepara o perfil Welcome por USB")
    usb.add_argument("--aplicar", action="store_true", help="envia a sequência USB ao controlador")
    alvos = usb.add_subparsers(dest="dispositivo", required=True)
    usb_barra = alvos.add_parser("barra")
    usb_barra.add_argument("efeito", choices=("breathing", "raindrop"), help="azul, brilho e velocidade GX 3")
    usb_teclado = alvos.add_parser("teclado")
    usb_teclado.add_argument("efeito", choices=("gaming",))
    usb_teclado.add_argument("--cor", type=str.lower, choices=("ff0000", "0000ff"), required=True,
                             help="vermelho de teste ou azul registrado no GX")
    for alvo in (usb_barra, usb_teclado):
        alvo.add_argument("--aplicar", action="store_true", default=argparse.SUPPRESS,
                          help="envia a sequência USB ao controlador")
    barra = commands.add_parser("barra", help="consulta ou testa a animação da barra ITE")
    barra.add_argument("acao", choices=("consulta", "referencia", "ensaio", "ensaio-efeitos", "ensaio-ajustes", *MODOS_BARRA, *ACOES_MEMORIA))
    barra.add_argument("--cor", metavar="RRGGBB", type=str.lower, help="cor dos slots do efeito")
    barra.add_argument("--brilho", type=int, choices=range(101), metavar="0..100", help="brilho em porcentagem")
    barra.add_argument("--velocidade", type=int, choices=range(5), help="nível GX de 0 a 4")
    barra.add_argument("--simular", action="store_true", help="mostra a sequência offline")
    teclado = commands.add_parser("teclado", help="apaga ou restaura a configuração RGB do teclado")
    teclado.add_argument("acao", choices=ACOES_MEMORIA)
    teclado.add_argument("--simular", action="store_true", help="mostra a sequência a partir da configuração salva")
    rgb = commands.add_parser("rgb")
    rgb.add_argument("cor", help="cor hexadecimal RRGGBB")
    rgb.add_argument("brilho", type=int, choices=range(51), metavar="0..50")
    rgb.add_argument("--simular", action="store_true")
    rgb_mapa = rgb.add_mutually_exclusive_group()
    rgb_mapa.add_argument("--marcar", nargs=2, type=int, action="append", metavar=("LINHA", "COLUNA"),
                          help="marca uma posição em vermelho; pode ser repetido")
    rgb_mapa.add_argument("--padrao", choices=("linhas", "colunas-1", "colunas-2"),
                          help="aplica um padrão para fotografar e identificar a matriz")
    rgb_mapa.add_argument("--foto-nomes", action="store_true",
                          help="aplica um padrão de cores às teclas mapeadas")
    rgb.add_argument("--tecla", nargs=2, action="append", metavar=("NOME", "RRGGBB"),
                     help="define a cor de uma tecla mapeada; pode ser repetido")
    rgb.add_argument("--listar-teclas", action="store_true",
                     help="lista os nomes e as posições mapeadas")
    rgb.add_argument("--iniciar", action="store_true",
                     help="inicia o estado de cores por tecla a partir da cor de fundo")
    args = parser.parse_args()
    if args.command == "barra":
        if args.cor is not None and not cor_rgb(args.cor):
            parser.error("--cor requer seis dígitos hexadecimais (RRGGBB).")
        if args.acao not in MODOS_BARRA and any(v is not None for v in (args.cor, args.brilho, args.velocidade)):
            parser.error("Escolha single, breathing, impact ou raindrop para ajustar o efeito.")
    sessao = (args.command in ("rgb", "perfil-luz", "teclado") or
              (args.command == "barra" and args.acao in (*MODOS_BARRA, *ACOES_MEMORIA, "referencia")))
    partida = args.command == "welcome" and args.acao == "salvar-usb"
    if ajudante:
        if not ((escopo == "sessao" and sessao) or (escopo == "partida" and partida)):
            raise ValueError("Operação fora do escopo autorizado.")
    elif iluminacao and os.geteuid() != 0:
        previa = getattr(args, "simular", False) or getattr(args, "listar_teclas", False)
        if (sessao and not previa) or (partida and args.aplicar):
            codigo = via_polkit(args, "sessao" if sessao else "partida")
            if codigo in (126, 127):
                raise ValueError("A autorização foi cancelada ou recusada. Use a sessão local ativa.")
            if codigo:
                raise SystemExit(codigo)
            return
    if args.command == "verificar-pulso":
        verificar_pulso(args.log, mostrar_amostras=args.amostras)
        return
    if args.command == "comparar":
        for path in args.arquivos:
            summarize_fan_log(path)
        return
    if args.command == "perfil" and args.acao_perfil == "aplicar" and args.simular:
        aplicar_perfil(args)
        return
    if args.command in ("teclado", "barra") and args.acao == "retomar":
        caminho = ESTADO_TECLADO if args.command == "teclado" else ESTADO_BARRA
        if not caminho.exists():
            print(f"{args.command}: sem configuração neste boot.")
            return
    if args.command == "barra" and args.simular:
        operar_barra(args)
        return
    if args.command == "teclado" and args.simular:
        for tipo, pacote in memoria_luz("teclado", args.acao):
            print(tipo, pacote.hex())
        return
    if args.command == "perfil-luz" and args.acao == "aplicar" and args.simular:
        operar_perfil_luz(args)
        return
    previa_usb = args.command == "welcome" and args.acao == "salvar-usb" and not args.aplicar
    if not previa_usb:
        identity = [(DMI / field).read_text().strip() for field in ("sys_vendor","product_name","board_name")]
        if (identity != ["Avell", "570 TI", "STORM 570 TI"] or
                (DMI / "product_sku").read_text().strip() != "NB004703" or
                (DMI / "ec_firmware_release").read_text().strip() != "1.14"):
            raise ValueError(f"Modelo incompatível: {identity}")
    if args.command == "perfil-luz":
        operar_perfil_luz(args)
        return
    if args.command == "welcome":
        if args.dispositivo == "teclado":
            operar_welcome_teclado(args.cor, args.aplicar)
        else:
            operar_welcome_barra(args.efeito, args.aplicar)
        return
    if args.command == "barra":
        operar_barra(args)
        return
    if args.command == "perfil":
        if args.acao_perfil == "aplicar":
            aplicar_perfil(args)
        elif args.acao_perfil == "diagnostico":
            if args.seletores:
                print(diagnostico_curvas(completo=False))
            else:
                observar_curvas(args.observar)
        elif args.acao_perfil == "sonda-custom":
            sonda_custom()
        elif args.acao_perfil == "automatico":
            voltar_ao_firmware(args.tentativa)
        else:
            sessao = ler_sessao()
            mostrar_sessao(sessao)
            if sessao["phase"] == "recovery":
                print((WMI / "fan_curve_error").read_text().strip())
            elif sessao["phase"] == "active" and sessao["checks"] == "0":
                print("Aguardando a primeira medição com o perfil aplicado.")
        return
    if args.command == "base-bancada":
        consultar_base_bancada()
        return
    if args.command == "verificar-retorno":
        verificar_retorno(args.tentativa)
        return
    if args.command == "encerrar-sessao":
        stop = WMI / "fan_session_stop"
        if not stop.exists():
            raise ValueError("Encerrar a sessão requer a sonda V39 carregada.")
        voltar_ao_firmware(exigir_ativa=True, aguardar_inicio=False)
        return
    snapshot = WMI / "fan_snapshot"
    if args.command == "fan":
        if args.hwmon:
            try:
                temp_cpu, pwm_cpu, temp_gpu, pwm_gpu = ler_hwmon(sensor_hwmon())
            except BlockingIOError as exc:
                raise ValueError("EC ocupado. Repita a leitura na próxima amostra.") from exc
            for nome, temp, pwm in (("CPU", temp_cpu, pwm_cpu), ("GPU", temp_gpu, pwm_gpu)):
                print(f"{nome}  {temp / 1000:g} °C  PWM {pwm}/255  ({100 * pwm / 255:.1f}%)")
            return
        if args.sessao:
            node = WMI / "fan_session"
            if not node.exists():
                raise ValueError("A leitura da sessão requer a sonda V34 carregada.")
            fields = dict(item.split("=") for item in node.read_text().split())
            mostrar_sessao(fields)
            return
        if args.comparar_gx:
            mostrar_comparacao_gx(*ler_bytes_gpu())
            return
        if not snapshot.exists():
            raise ValueError("A sonda storm570_wmi precisa estar carregada e vinculada ao WMI BC.")
        raw = snapshot.read_text()
        if not args.decodificar:
            print(raw, end="")
            return
        first = dict(field.split("=") for field in raw.split())
        alto, _, baixo = ler_bytes_gpu()
        main_value = int(first["main_bytes"].replace(",", ""), 16)
        print(f"principal={main_value} segundo={alto*256 + baixo} modo=0x{first['mode']} (contagens)")
        return
    device = keyboard()
    node = Path("/dev") / device.parent.name
    driver = (device / "driver").resolve().name
    if args.command == "status":
        print(f"{identity[-1]} | teclado {node} ({driver}) | WMI BC: {WMI.exists()} | sonda: {snapshot.exists()}")
        return
    if args.command == "teclado":
        if driver != "hid-generic":
            raise ValueError(f"O teclado está sob controle de {driver}.")
        with abrir_iluminacao(node, 0x600b) as stream:
            memoria_luz("teclado", args.acao, stream)
        print("Teclado apagado." if args.acao == "apagar" else "Estado do teclado reaplicado.")
        return
    if not cor_rgb(args.cor):
        parser.error("Informe seis dígitos hexadecimais para a cor.")
    if args.marcar and any(not (0 <= row < 6 and 0 <= column < 21)
                           for row, column in args.marcar):
        parser.error("Linha deve estar entre 0 e 5 e coluna entre 0 e 20.")
    key_positions = KEY_POSITIONS
    if args.listar_teclas:
        for name, (row, column) in key_positions.items():
            print(f"{name} {row},{column}")
        return
    if (args.tecla or args.iniciar) and (args.marcar or args.padrao or args.foto_nomes):
        parser.error("O estado por tecla não pode ser combinado com padrões ou marcações.")
    for name, color in args.tecla or []:
        if name.lower() not in key_positions or not cor_rgb(color):
            parser.error("Nome de tecla desconhecido ou cor inválida. Use --listar-teclas.")
    if args.tecla and not args.iniciar and args.simular:
        parser.error("Para simular uma configuração por tecla, use --iniciar.")
    teclas = {name.lower(): color.lower() for name, color in args.tecla or []}
    if args.foto_nomes:
        palette = ("ff0000", "00ff00", "ff00ff", "ffff00", "00ffff", "ffffff")
        teclas = {nome: palette[(linha + coluna) % len(palette)]
                  for nome, (linha, coluna) in key_positions.items()}
    estado = {"background": args.cor.lower(), "brightness": args.brilho, "keys": teclas,
              "pattern": args.padrao, "marks": args.marcar or []}
    if args.simular:
        for kind, packet in pacotes_teclado(estado):
            print(kind, packet.hex())
        return
    if driver != "hid-generic":
        raise ValueError(f"O teclado está sob controle de {driver}.")
    with abrir_iluminacao(node, 0x600b) as stream:
        if args.tecla and not args.iniciar:
            estado = ler_configuracao(ESTADO_TECLADO, "rgb com --iniciar")
            pacotes_teclado(estado)  # Valida também os arquivos da versão anterior.
            if estado["background"] != args.cor.lower() or estado["brightness"] != args.brilho:
                raise ValueError("Cor de fundo ou brilho diferentes da sessão. Use --iniciar.")
            estado["keys"].update(teclas)
            estado.pop("apagado", None)
        pacotes = pacotes_teclado(estado)
        with publicar_json_apos(ESTADO_TECLADO, estado):
            enviar_teclado(stream, pacotes)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
