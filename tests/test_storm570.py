"""Testes offline em sysfs descartável. Nenhuma troca de perfil na máquina."""
import errno
import importlib.machinery
import importlib.util
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


core = load("core", "avell-fan")
backend = load("backend", "storm570/backend.py")
OCUPADO = CompletedProcess([], 1, stderr="GDBus.Error:...Code26: Error writing "
                           "'/sys/firmware/acpi/platform_profile': Dispositivo ou recurso está ocupado (26)")


class Storm(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(backend, "SYS", self.root))
        self.run = self.enterContext(patch.object(backend.subprocess, "run"))
        self.run.return_value.returncode = 0
        for name, value in backend.MODELO.items():
            self.write("class/dmi/id/" + name, value)
        self.write("module/storm570_wmi/version", "46")
        self.write("class/power_supply/AC0/online", "1")
        for folder, name in [("hwmon/hwmon9", "avell570"), ("platform-profile/profile1", "avell-storm570")]:
            self.write("class/" + folder + "/name", name)
            d = self.root / "class" / folder / "device"
            d.mkdir()
            (d / "driver").symlink_to(self.root / "module/storm570_wmi")
        self.profile = self.write("class/platform-profile/profile1/profile", "balanced")
        for field, value in zip(("temp1_input", "temp2_input", "pwm1", "pwm2"), ("51000", "43000", "128", "255")):
            self.write("class/hwmon/hwmon9/" + field, value)

    def write(self, path, value):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(value + "\n")
        return p

    def test_c62(self):
        with patch.object(core, "_ler", return_value="C62 LIV"):
            self.assertIsNone(core.detectar_storm())
        self.assertEqual(core.validar_teclado({"brilho": 2, "cor": "#FF0000"})["cor"], "#ff0000")
        core.validate_user_config({"carga": "stationary"})
        with self.assertRaises(ValueError):
            core.validate_user_config({"temp_failsafe": 120})

    def test_storm_sem_comandos_tuxedo(self):
        with patch.object(core, "_ler", return_value="STORM 570 TI"):
            self.assertIsNotNone(core.detectar_storm())
        for args in [["daemon"], ["testar", "100"], ["auto"], ["perfil", "maximo"], ["carga"], ["botao"]]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                backend.main(args)
        self.run.assert_not_called()

    def test_monitor(self):
        self.assertEqual(backend.estado(), dict(temp_cpu=51, temp_gpu=43, fan1_pct=50, fan2_pct=100,
                                              perfil="equilibrado", tomada=True))
        self.write("class/hwmon/hwmon9/pwm2", "256")
        with self.assertRaises(ValueError):
            backend.estado()
        self.run.assert_not_called()

    def test_versao_do_modulo_carregado(self):
        for numero in ("46", "47"):
            self.write("module/storm570_wmi/version", numero)
            with patch("builtins.print") as saida:
                backend.main(["status"])
                saida.assert_any_call(f"STORM 570 TI · NB004703 · EC 1.14 · storm570_wmi V{numero}")
        for numero in ("45", "48", "47-rc1"):
            self.write("module/storm570_wmi/version", numero)
            with self.assertRaises(ValueError):
                backend.estado()
        self.run.assert_not_called()

    def test_ocupado_repete_apenas_o_campo_afetado(self):
        original = Path.read_text
        campos = []
        def ler(path):
            campos.append(path.name)
            if campos.count(path.name) == 1:
                if path.name == "temp2_input":
                    raise BlockingIOError("Read returned None.")
                if path.name == "profile":
                    raise OSError(errno.EBUSY, "ocupado")
            return original(path)
        with patch.object(Path, "read_text", ler), patch.object(backend.time, "sleep") as espera:
            self.assertEqual(backend.estado()["perfil"], "equilibrado")
        self.assertEqual(espera.call_count, 2)
        self.assertEqual([campos.count(c) for c in ("temp1_input", "temp2_input", "pwm1", "pwm2", "profile")],
                         [1, 2, 1, 1, 2])
        self.run.assert_not_called()

    def test_falha_persistente_ou_definitiva(self):
        with patch.object(backend.time, "sleep"), patch.object(Path, "read_text", side_effect=BlockingIOError) as ler:
            with self.assertRaises(backend.WmiOcupado):
                backend.ler_wmi(self.profile)
            self.assertEqual(ler.call_count, 5)
        with patch.object(Path, "read_text", side_effect=PermissionError) as ler:
            with self.assertRaises(PermissionError):
                backend.ler_wmi(self.profile)
            ler.assert_called_once()
        self.run.assert_not_called()

    def test_modelo_e_driver(self):
        for path in ("class/dmi/id/product_sku", "class/dmi/id/ec_firmware_release",
                     "module/storm570_wmi/version", "class/platform-profile/profile1/name"):
            p = self.root / path
            old = p.read_text()
            p.write_text("outro")
            with self.subTest(path=path), self.assertRaises(ValueError):
                backend.selecionar("economia")
            p.write_text(old)
        (self.root / "class/platform-profile/profile1/device/driver").unlink()
        with self.assertRaises(ValueError):
            backend.selecionar("desempenho")
        self.run.assert_not_called()

    def test_custom_sem_escrita(self):
        self.profile.write_text("custom")
        self.assertEqual(backend.estado()["perfil"], "custom")
        with self.assertRaises(ValueError):
            backend.selecionar("proximo")
        self.run.assert_not_called()

    def test_bateria_e_ac_desconhecido(self):
        for value in ("0", ""):
            self.write("class/power_supply/AC0/online", value)
            with self.assertRaises(ValueError):
                backend.selecionar("desempenho")
        self.run.assert_not_called()

    def test_ciclo(self):
        def set_profile(args, **kw):
            self.assertEqual(args[:2], ["/usr/bin/powerprofilesctl", "set"])
            self.profile.write_text({"power-saver": "low-power"}.get(args[-1], args[-1]))
            return self.run.return_value
        self.run.side_effect = set_profile
        self.assertEqual(backend.selecionar("proximo"), "desempenho")
        self.write("class/power_supply/AC0/online", "0")
        self.assertEqual(backend.selecionar("proximo"), "equilibrado")
        self.assertEqual(backend.selecionar("proximo"), "economia")
        self.assertEqual(backend.selecionar("proximo"), "equilibrado")

    def test_confirmacao_obrigatoria(self):
        with patch.object(backend.time, "sleep"), self.assertRaisesRegex(ValueError, "não confirmou"):
            backend.selecionar("desempenho")

    def test_escrita_ocupada_transitoria(self):
        def solicitar(args, **kwargs):
            if self.run.call_count == 1:
                return OCUPADO
            self.profile.write_text("performance")
            return CompletedProcess(args, 0)
        self.run.side_effect = solicitar
        with patch.object(backend.time, "sleep"):
            self.assertEqual(backend.selecionar("desempenho"), "desempenho")
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual(self.run.call_args_list[0], self.run.call_args_list[1])

    def test_ocupado_com_troca_ja_efetivada(self):
        def solicitar(args, **kwargs):
            if args[1] == "set":
                self.profile.write_text("performance")
                return OCUPADO
            return CompletedProcess(args, 0, stdout="performance\n")
        self.run.side_effect = solicitar
        with patch.object(backend.time, "sleep"):
            self.assertEqual(backend.selecionar("desempenho"), "desempenho")
        self.assertEqual([c.args[0][1] for c in self.run.call_args_list], ["set", "get"])

    def test_ocupado_com_divergencia_do_ubuntu_nao_repete_escrita(self):
        def solicitar(args, **kwargs):
            if args[1] == "set":
                self.profile.write_text("performance")
                return OCUPADO
            return CompletedProcess(args, 0, stdout="balanced\n")
        self.run.side_effect = solicitar
        with patch.object(backend.time, "sleep"), self.assertRaisesRegex(ValueError, "Ubuntu não confirmou"):
            backend.selecionar("desempenho")
        self.assertEqual([c.args[0][1] for c in self.run.call_args_list], ["set", "get"])

    def test_nao_repete_erros_de_outros_atributos_ou_codigos(self):
        for erro in (OCUPADO.stderr.replace("platform_profile", "outro"),
                     OCUPADO.stderr.replace("Code26:", "Code14:")):
            with self.subTest(erro=erro):
                self.run.reset_mock()
                self.run.return_value = CompletedProcess([], 1, stderr=erro)
                with self.assertRaises(ValueError):
                    backend.selecionar("desempenho")
                self.run.assert_called_once()

    def test_ocupado_nao_insiste_se_mudar_o_perfil_ou_fonte(self):
        for caminho, valor in [(self.profile, "low-power"), (self.profile, "custom"),
                               (self.root / "class/power_supply/AC0/online", "0")]:
            original = caminho.read_text()
            self.run.reset_mock()
            self.run.return_value = OCUPADO
            with patch.object(backend.time, "sleep", side_effect=lambda _: caminho.write_text(valor)):
                with self.assertRaisesRegex(ValueError, "alimentação mudou"):
                    backend.selecionar("desempenho")
            self.run.assert_called_once()
            caminho.write_text(original)

    def test_ocupado_persistente_e_recusa(self):
        self.run.return_value = OCUPADO
        with patch.object(backend.time, "sleep"), self.assertRaises(backend.WmiOcupado):
            backend.selecionar("desempenho")
        self.assertEqual(self.run.call_count, 2)
        self.run.reset_mock()
        self.run.return_value = CompletedProcess([], 1, stderr="Sem autorização")
        with self.assertRaisesRegex(ValueError, "Sem autorização"):
            backend.selecionar("desempenho")
        self.run.assert_called_once()

    def test_luz(self):
        with patch.object(backend.os, "execv", side_effect=SystemExit) as start:
            with self.assertRaises(ValueError):
                backend.main(["luz", "welcome", "salvar", "barra", "single"])
            start.assert_not_called()
            with self.assertRaises(SystemExit):
                backend.main(["luz", "barra", "raindrop"])
            start.assert_called_once_with("/usr/bin/avell-luz", ["avell-luz", "barra", "raindrop"])
