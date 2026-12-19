"""Compara os comandos das tabelas GX com as leituras do EC do STORM 570 TI."""
import argparse
import json
import os
from tempfile import NamedTemporaryFile
import re
from pathlib import Path
from zipfile import BadZipFile, ZipFile

PISO_OEM = (0, 30, 35, 40, 50, 55, 60, 70, 80, 90, 100, 100, 100, 100, 100, 100)
# Limiares ativos de EC 1.14, na mesma ordem de gx_base no módulo.
LIMIARES = {
    "CPU": bytes.fromhex("3034383c4044484c5055ffffffffffff002e32363a3e42464a4e52ffffffffff"),
    "GPU": bytes.fromhex("2e32363a3e42464a4e51ffffffffffff002c3034383c4044484c50ffffffffff"),
}


def ler_capturas(caminho):
    if caminho.suffix.lower() == ".zip":
        with ZipFile(caminho) as arquivo:
            for nome in arquivo.namelist():
                if nome.lower().endswith(".jsonl"):
                    yield nome, arquivo.read(nome).decode("utf-8-sig")
    else:
        yield caminho.name, caminho.read_text(encoding="utf-8-sig")


def ler_perfis(caminho):
    if caminho.is_file() and caminho.suffix.lower() == ".json":
        yield caminho.name, json.loads(caminho.read_text(encoding="utf-8-sig"))
    elif caminho.is_dir():
        for perfil in sorted(caminho.glob("*.json")):
            yield perfil.name, json.loads(perfil.read_text(encoding="utf-8-sig"))
    else:
        with ZipFile(caminho) as arquivo:
            for nome in sorted(arquivo.namelist()):
                item = Path(nome.replace('\\', "/"))
                if item.parent.name == "UserFanTables" and item.suffix.lower() == ".json":
                    yield item.name, json.loads(arquivo.read(nome))


def bloco_ec(perfil, canal):
    pontos = sorted(perfil[canal], key=lambda ponto: ponto["ID"])
    if [p["ID"] for p in pontos] != list(range(16)):
        raise ValueError(f"{canal} precisa ter os pontos 0 a 15")
    if any(type(p["Duty"]) is not int or not 0 <= p["Duty"] <= 100 for p in pontos):
        raise ValueError(f"Duty de {canal} fora da escala inteira de 0 a 100")
    # Disposição observada nos perfis instalados do STORM 570 TI, EC 1.14.
    subida = [p["UpT"] for p in pontos[1:]] + [255]
    descida = [0] + [p["DownT"] for p in pontos[:-1]]
    return bytes(subida + descida + [2 * p["Duty"] for p in pontos])


def validar_canal(perfil, canal):
    """Mesmos limites no editor, na importação e antes da transação."""
    bloco = bloco_ec(perfil, canal)
    if bloco[:32] != LIMIARES[canal]:
        raise ValueError(f"{canal}: limiares incompatíveis com a tabela M4T1.")
    duty = [valor // 2 for valor in bloco[32:]]
    if duty != sorted(duty) or any(v < piso for v, piso in zip(duty, PISO_OEM)):
        raise ValueError(f"{canal}: use uma curva crescente ou constante acima dos mínimos do firmware.")
    return duty


def curvas_linux(caminho, nome, piso_cpu=0, piso_gpu=0, pontos_cpu=(), pontos_gpu=(), salvar=None):
    """Emite apenas curvas representáveis pelo pulso M4T1 da V31."""
    nome = nome.removesuffix(".json") + ".json"
    perfis = [perfil for item, perfil in ler_perfis(caminho) if item == nome]
    if len(perfis) != 1:
        raise ValueError(f"Esperava um perfil {nome}, encontrei {len(perfis)}.")
    pisos = {"CPU": piso_cpu, "GPU": piso_gpu}
    if any(type(p) is not int or not 0 <= p <= 100 for p in pisos.values()):
        raise ValueError("Cada piso deve ser uma porcentagem inteira de 0 a 100.")
    ajustes = {"CPU": pontos_cpu, "GPU": pontos_gpu}
    curvas = []
    for canal in LIMIARES:
        duty = validar_canal(perfis[0], canal)
        duty = [max(v, pisos[canal]) for v in duty]
        editados = set()
        for ajuste in ajustes[canal]:
            ponto = re.fullmatch(r"T([0-9]|1[0-5])=(100|[1-9]?[0-9])", ajuste)
            if not ponto:
                raise ValueError(f"{canal}: use T0 a T15 e porcentagem inteira, por exemplo T1=35.")
            indice, valor = map(int, ponto.groups())
            if indice in editados or valor < max(PISO_OEM[indice], pisos[canal]):
                raise ValueError(f"{canal}: ajuste repetido ou abaixo do piso em T{indice}.")
            editados.add(indice)
            duty[indice] = valor
        if duty != sorted(duty):
            raise ValueError(f"{canal}: os pontos ajustados precisam manter a curva não decrescente.")
        curvas.append(",".join(map(str, duty)))
        if salvar is not None:
            for ponto in perfis[0][canal]:
                ponto["Duty"] = duty[ponto["ID"]]
    if salvar is not None:
        if salvar.suffix != ".json":
            raise ValueError("Use um arquivo de destino .json.")
        perfis[0]["Name"] = salvar.stem
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=salvar.parent) as temp:
            json.dump(perfis[0], temp, indent=2, ensure_ascii=False)
            temp.write("\n")
            temp.flush()
            os.link(temp.name, salvar)
    return curvas


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captura", type=Path, help="ZIP ou JSONL do coletor Windows")
    parser.add_argument("--curvas-linux", metavar="PERFIL", help="converte as duas curvas de um perfil GX para a V31")
    parser.add_argument("pasta", nargs="?", type=Path, help="diretório UserFanTables ou ZIP do exportador GX")
    parser.add_argument("--piso-cpu", type=int, metavar="%", help="piso da curva CPU importada")
    parser.add_argument("--piso-gpu", type=int, metavar="%", help="piso da curva GPU importada")
    for canal in ("cpu", "gpu"):
        parser.add_argument(f"--ponto-{canal}", action="append", default=[], metavar="Tn=%")
    parser.add_argument("--salvar", type=Path, help="grava a tabela ajustada em um novo arquivo JSON")
    args = parser.parse_args()
    if not args.curvas_linux and (args.piso_cpu is not None or args.piso_gpu is not None or args.ponto_cpu or args.ponto_gpu or args.salvar):
        parser.error("pisos exigem --curvas-linux")
    if args.curvas_linux:
        if args.pasta:
            parser.error("informe apenas o ZIP de perfis ou a pasta UserFanTables")
        try:
            print(*curvas_linux(args.captura, args.curvas_linux, args.piso_cpu or 0, args.piso_gpu or 0,
                                args.ponto_cpu, args.ponto_gpu, args.salvar), sep="/")
        except (OSError, BadZipFile, KeyError, ValueError, TypeError) as erro:
            parser.error(str(erro))
        return
    if not args.pasta:
        parser.error("informe a captura e o ZIP ou pasta dos perfis")
    tabelas = {}
    for nome, linhas in ler_capturas(args.captura):
        for linha in linhas.splitlines():
            registro = json.loads(linha)
            if registro["type"] != "table":
                continue
            dados = bytes(registro["bytes"])
            if registro["base"] != "0f00" or len(dados) != 96:
                raise ValueError(f"Tabela inesperada em {nome}, fase {registro['phase']}")
            tabelas.setdefault(dados, []).append(f"{Path(nome).stem}/{registro['phase']}")
    perfis = list(ler_perfis(args.pasta))
    if not tabelas or not perfis:
        parser.error("informe uma captura com tabelas e perfis em UserFanTables")
    for dados, fases in tabelas.items():
        print("Capturas:", ", ".join(fases))
        print("Perfil\tCPU Duty/16\tGPU Duty/16\tBloco EC/96")
        for nome, perfil in perfis:
            imagem = bloco_ec(perfil, "CPU") + bloco_ec(perfil, "GPU")
            iguais = [a == b for a, b in zip(imagem, dados)]
            print(f"{nome}\t{sum(iguais[32:48])}\t{sum(iguais[80:96])}\t{sum(iguais)}")


if __name__ == "__main__":
    main()
