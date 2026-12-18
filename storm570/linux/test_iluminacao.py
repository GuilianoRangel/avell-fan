"""Recuperação das configurações RGB pela CLI com transporte HID simulado."""
from contextlib import nullcontext, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import stormctl as cli


ENVIAR_TECLADO = cli.enviar_teclado
ENVIAR_BARRA = cli.enviar_features_rgb


class TestMemoriaIluminacao(unittest.TestCase):
    def setUp(self):
        pasta = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for campo, valor in (("sys_vendor", "Avell"), ("product_name", "570 TI"), ("board_name", "STORM 570 TI"),
                             ("product_sku", "NB004703"), ("ec_firmware_release", "1.14")):
            (pasta / campo).write_text(valor)
        self.teclado = pasta / "teclado.json"
        self.barra = pasta / "barra.json"
        self.enterContext(patch.multiple(cli, DMI=pasta, ESTADO_TECLADO=self.teclado, ESTADO_BARRA=self.barra))
        (pasta / "driver").symlink_to(pasta / "hid-generic")
        self.enterContext(patch.object(cli, "interface_hid", return_value=pasta))
        self.enterContext(patch.object(cli, "abrir_iluminacao", side_effect=lambda node, produto: nullcontext(produto)))
        self.rgb = self.enterContext(patch.object(cli, "enviar_teclado"))
        self.lb = self.enterContext(patch.object(cli, "enviar_features_rgb"))

    def comando(self, *args):
        with patch.object(sys, "argv", ["stormctl.py", *args]), redirect_stdout(io.StringIO()):
            cli.main()

    def test_repetir_apagamento_e_restaurar_padroes(self):
        for opcoes in ([], ["--foto-nomes"], ["--padrao", "colunas-2"], ["--marcar", "0", "20"],
                       ["--iniciar", "--tecla", "q", "123456"]):
            with self.subTest(opcoes=opcoes):
                self.comando("rgb", "0088ff", "17", *opcoes)
                original = self.rgb.call_args
                self.comando("teclado", "apagar")
                self.comando("teclado", "apagar")
                self.assertEqual(self.rgb.call_args.args, (0x600b, list(cli.frames("000000", 0))))
                self.comando("teclado", "restaurar")
                self.assertEqual(self.rgb.call_args, original)
        self.lb.assert_not_called()

    def test_salvar_usb_breathing_azul(self):
        args = ("welcome", "salvar-usb", "barra", "breathing")
        self.comando(*args)
        cli.interface_hid.assert_not_called()
        self.lb.assert_not_called()
        self.comando(*args, "--aplicar")
        cli.interface_hid.assert_called_once_with(cli.BARRA_HID_ID, cli.BARRA_DESCRIPTOR)
        stream, pacotes = self.lb.call_args.args
        self.assertEqual(stream, 0x7001)
        self.assertEqual([p.hex() for p in pacotes], [
            "001a00010400000001",
            *(f"001402{slot:02x}0000ff0001" for slot in range(1, 10)),
            "00082202034b080001",
        ])
        self.assertFalse(self.barra.exists())
        self.rgb.assert_not_called()

    def test_welcome_gaming_teclado(self):
        args = ("welcome", "salvar-usb", "teclado", "gaming", "--cor")
        self.comando(*args, "ff0000")
        cli.interface_hid.assert_not_called()
        self.lb.assert_not_called()
        for cor in ("0000ff", "ff0000"):
            self.comando(*args, cor, "--aplicar")
            cli.interface_hid.assert_called_with(cli.HID_ID, cli.DESCRIPTOR)
            stream, pacotes = self.lb.call_args.args
            self.assertEqual(stream, 0x600b)
            self.assertEqual([p.hex() for p in pacotes], [
                *(f"001400{slot:02x}{cor}0000" for slot in (9, 10, 11, 12)),
                "001a00010400000001",
                *(f"001400{slot:02x}{cor}0000" for slot in (1, 2, 3, 4)),
                "000802150332080001",
            ])
            self.assertEqual(len(self.lb.call_args.kwargs["pausas"]), len(pacotes))
        self.assertFalse(self.teclado.exists())
        self.assertFalse(self.barra.exists())

    def test_salvar_usb_raindrop_azul(self):
        self.comando("welcome", "salvar-usb", "barra", "raindrop", "--aplicar")
        stream, pacotes = self.lb.call_args.args
        self.assertEqual(stream, 0x7001)
        self.assertEqual([p.hex() for p in pacotes], [
            "001a00010400000001", "001402010000ff0001", "00082206034b010001",
        ])
        self.assertEqual(len(self.lb.call_args.kwargs["pausas"]), len(pacotes))
        self.assertFalse(self.barra.exists())
        self.rgb.assert_not_called()

    def test_parametros_da_barra_e_restauracao(self):
        self.comando("barra", "breathing", "--cor", "00Ff80", "--brilho", "25", "--velocidade", "1")
        pacotes = self.lb.call_args.args[1]
        self.assertEqual([p.hex() for p in pacotes], [
            *(f"001402{slot:02x}00ff800000" for slot in range(9, 0, -1)),
            "000822020719080000",
        ])
        self.comando("barra", "apagar")
        self.comando("barra", "restaurar")
        self.assertEqual(self.lb.call_args.args[1], pacotes)
        self.comando("barra", "single", "--brilho", "0", "--velocidade", "0")
        self.assertEqual(self.lb.call_args.args[1][-1].hex(), "000822010a00010000")
        self.rgb.assert_not_called()

    def test_ensaio_ajustes_retorna_ao_raindrop_apos_interrupcao(self):
        for interrupcao in (False, True):
            with self.subTest(interrupcao=interrupcao):
                self.lb.reset_mock()
                with patch.object(cli, "NamedTemporaryFile", side_effect=lambda **kw:
                                  tempfile.NamedTemporaryFile(**{**kw, "dir": self.barra.parent})), \
                     patch.object(cli.time, "sleep", side_effect=KeyboardInterrupt if interrupcao else None), \
                     patch.object(sys.stdin, "isatty", return_value=False):
                    if interrupcao:
                        with self.assertRaises(KeyboardInterrupt):
                            self.comando("barra", "ensaio-ajustes")
                    else:
                        self.comando("barra", "ensaio-ajustes")
                enviados = [c.args[1] for c in self.lb.call_args_list]
                self.assertEqual(enviados[-1], cli.pacotes_barra(cli.perfil_barra("raindrop")))
                esperados = [(3, 75)] if interrupcao else [(3, 75), (3, 25), (7, 25)]
                self.assertEqual([(p[-1][4], p[-1][5]) for p in enviados[:-1]], esperados)
                self.assertTrue(all(p[4:7] == bytes.fromhex("00ff00") for etapa in enviados[:-1] for p in etapa[:-1]))
                self.assertEqual(json.loads(self.barra.read_text()), cli.perfil_barra("raindrop"))
                self.rgb.assert_not_called()

    def test_quatro_efeitos_da_barra(self):
        for efeito, codigo in (("single", 1), ("breathing", 2), ("impact", 4), ("raindrop", 6)):
            self.comando("barra", efeito)
            original = self.lb.call_args
            self.assertEqual(original.args[0], 0x7001)
            self.assertEqual(original.args[1][-1][3], codigo)
            self.comando("barra", "apagar")
            self.comando("barra", "apagar")
            self.assertEqual(self.lb.call_args.args[1][0], bytes.fromhex("00 08 22 06 03 00 01 00 00"))
            self.comando("barra", "restaurar")
            self.assertEqual(self.lb.call_args, original)
        self.rgb.assert_not_called()

    def test_falha_de_transferencia_preserva_referencia(self):
        for grupo, envio, base, nova in (
            ("teclado", self.rgb, ["rgb", "000000", "15", "--foto-nomes"], ["rgb", "ff0000", "30"]),
            ("barra", self.lb, ["barra", "breathing"], ["barra", "impact"]),
        ):
            self.comando(*base)
            original = envio.call_args
            # O primeiro relatório chega ao transporte. O segundo retorna curto.
            transmitir = ENVIAR_TECLADO if grupo == "teclado" else ENVIAR_BARRA
            stream = Mock()
            envio.side_effect = lambda _, pacotes: transmitir(stream, pacotes)
            tamanho = 8 if grupo == "teclado" else 9
            with patch.object(cli.fcntl, "ioctl", side_effect=[tamanho, tamanho - 1]) as ioctl, \
                    patch.object(cli.time, "sleep"), self.assertRaisesRegex(OSError, "incompleta"):
                self.comando(*nova)
            self.assertEqual(ioctl.call_count, 2)
            envio.side_effect = None
            self.comando(grupo, "restaurar")
            self.assertEqual(envio.call_args, original)

    def test_retomada_respeita_estado_independente_e_formato_anterior(self):
        self.comando("teclado", "retomar")
        self.comando("barra", "retomar")
        self.rgb.assert_not_called()
        self.lb.assert_not_called()
        self.comando("rgb", "000000", "15", "--foto-nomes")
        padrao = self.rgb.call_args
        self.comando("barra", "raindrop")
        azul = self.lb.call_args
        self.comando("teclado", "apagar")
        teclado_apagado = self.rgb.call_args
        self.comando("teclado", "retomar")
        self.comando("barra", "retomar")
        self.assertEqual(self.rgb.call_args, teclado_apagado)
        self.assertEqual(self.lb.call_args, azul)
        self.comando("teclado", "restaurar")
        self.comando("barra", "apagar")
        barra_apagada = self.lb.call_args
        self.comando("teclado", "retomar")
        self.comando("barra", "retomar")
        self.assertEqual(self.rgb.call_args, padrao)
        self.assertEqual(self.lb.call_args, barra_apagada)
        self.comando("barra", "restaurar")
        self.assertEqual(self.lb.call_args, azul)

    def test_perfil_completo_apos_novo_boot_e_apagamento(self):
        perfil = self.teclado.parent / "jogo.json"
        self.comando("rgb", "000000", "20", "--iniciar", "--tecla", "w", "ff0000")
        aceso = self.rgb.call_args
        self.comando("teclado", "apagar")
        apagado = self.rgb.call_args
        self.comando("barra", "breathing", "--cor", "00ff00", "--velocidade", "1")
        verde = self.lb.call_args
        self.comando("perfil-luz", "salvar", str(perfil))
        self.teclado.unlink()
        self.barra.unlink()
        cli.interface_hid.reset_mock()
        self.comando("perfil-luz", "aplicar", str(perfil), "--simular")
        cli.interface_hid.assert_not_called()
        self.comando("perfil-luz", "aplicar", str(perfil))
        self.assertEqual(self.rgb.call_args, apagado)
        self.assertEqual(self.lb.call_args, verde)
        self.assertEqual(json.loads(self.barra.read_text())["velocidade"], 7)
        self.assertTrue(json.loads(self.teclado.read_text())["apagado"])
        self.comando("teclado", "restaurar")
        self.assertEqual(self.rgb.call_args, aceso)

    def test_perfil_individual_e_salvar_sem_base(self):
        perfil = self.teclado.parent / "barra-somente.json"
        self.comando("barra", "raindrop")
        self.comando("perfil-luz", "salvar", str(perfil), "--dispositivo", "barra")
        original = perfil.read_bytes()
        with self.assertRaisesRegex(ValueError, "ausente"):
            self.comando("perfil-luz", "salvar", str(perfil))
        self.assertEqual(perfil.read_bytes(), original)
        self.comando("perfil-luz", "aplicar", str(perfil))
        self.rgb.assert_not_called()
        with self.assertRaisesRegex(ValueError, "não contém teclado"):
            self.comando("perfil-luz", "aplicar", str(perfil), "--dispositivo", "teclado")

    def test_perfil_prevalida_e_recupera_primeiro_dispositivo(self):
        exemplo = Path(__file__).resolve().parents[1] / "perfis-iluminacao/wasd-vermelho-raindrop.json"
        self.comando("rgb", "abcdef", "5")
        original = self.rgb.call_args
        self.comando("barra", "single")
        base = [p.read_bytes() for p in (self.teclado, self.barra)]
        self.lb.side_effect = [OSError("falha no USB"), None]
        with self.assertRaisesRegex(OSError, "teclado: estado anterior reaplicado"):
            self.comando("perfil-luz", "aplicar", str(exemplo))
        self.assertEqual(self.rgb.call_args, original)
        self.assertEqual([p.read_bytes() for p in (self.teclado, self.barra)], base)
        self.rgb.reset_mock()
        self.lb.reset_mock(side_effect=True)
        self.comando("perfil-luz", "aplicar", str(exemplo), "--dispositivo", "barra")
        self.rgb.assert_not_called()
        self.assertEqual(self.lb.call_count, 1)
        errado = json.loads(exemplo.read_text())
        errado["dispositivos"]["barra"]["apagado"] = "sim"
        invalido = self.teclado.parent / "invalido.json"
        invalido.write_text(json.dumps(errado))
        cli.interface_hid.reset_mock()
        with self.assertRaisesRegex(ValueError, "inválido"):
            self.comando("perfil-luz", "aplicar", str(invalido))
        cli.interface_hid.assert_not_called()

    def test_sem_base_recusa_apagamento_e_formato_anterior_restauravel(self):
        for grupo in ("teclado", "barra"):
            with self.assertRaisesRegex(ValueError, "ausente"):
                self.comando(grupo, "apagar")
        self.rgb.assert_not_called()
        self.lb.assert_not_called()
        self.teclado.write_text(json.dumps({"background": "112233", "brightness": 17, "keys": {"esc": "abcdef"}}))
        self.comando("teclado", "restaurar")
        self.assertEqual(self.rgb.call_args.args[1], list(cli.frames("112233", 17, keys={(5, 0): "abcdef"})))
        self.comando("rgb", "112233", "17", "--tecla", "q", "ff0000")
        self.assertEqual(json.loads(self.teclado.read_text())["keys"], {"esc": "abcdef", "q": "ff0000"})


class TestPermissaoIluminacao(unittest.TestCase):
    def chamar(self, *args, ajudante=False):
        with patch.object(sys, "argv", ["avell-luz", *args]), redirect_stdout(io.StringIO()):
            cli.main(ajudante=ajudante, iluminacao=True)

    def test_cli_usuario_solicita_politicas_distintas(self):
        with patch.object(cli.os, "geteuid", return_value=1000), patch.object(cli.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.chamar("barra", "breathing", "--cor", "00ff00")
            self.assertEqual(run.call_args.args[0], ["/usr/bin/pkexec", cli.AJUDANTE, "sessao",
                                                     "barra", "breathing", "--cor", "00ff00"])
            self.chamar("welcome", "salvar-usb", "teclado", "gaming", "--cor", "ff0000", "--aplicar")
            self.assertEqual(run.call_args.args[0][2], "partida")
            run.return_value.returncode = 127
            with self.assertRaisesRegex(ValueError, "recusada"):
                self.chamar("teclado", "apagar")

    def test_ajudante_recusa_escopo_incorreto_e_arquivo(self):
        for args in (("sessao", "welcome", "salvar-usb", "barra", "raindrop", "--aplicar"),
                     ("partida", "teclado", "apagar"), ("sessao", "barra", "ensaio")):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "escopo"):
                self.chamar(*args, ajudante=True)
        with patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit):
            self.chamar("sessao", "perfil-luz", "salvar", "/arquivo-fornecido.json", ajudante=True)

    def test_arquivo_pessoal_aberto_pelo_cliente(self):
        exemplo = Path(__file__).resolve().parents[1] / "perfis-iluminacao/wasd-vermelho-raindrop.json"
        with tempfile.TemporaryDirectory() as pasta, patch.object(cli.os, "geteuid", return_value=1000), \
                patch.object(cli.subprocess, "run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = exemplo.read_bytes()
            destino = Path(pasta) / "meu perfil.json"
            self.chamar("perfil-luz", "salvar", str(destino))
            self.assertEqual(json.loads(destino.read_text()), json.loads(exemplo.read_text()))
            self.assertNotIn(str(destino), run.call_args.args[0])
            self.chamar("perfil-luz", "aplicar", str(destino))
            self.assertNotIn(str(destino), run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["input"], destino.read_bytes())


    def test_sem_escrita_uefi(self):
        with patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit):
            self.chamar("partida", "welcome", "salvar", "teclado", "single", "--aplicar", ajudante=True)


if __name__ == "__main__":
    unittest.main()
