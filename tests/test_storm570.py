"""Testes offline em sysfs descartável. Nenhuma troca de perfil na máquina."""
import importlib.machinery
import importlib.util
from pathlib import Path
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

    def test_luz(self):
        with patch.object(backend.os, "execv", side_effect=SystemExit) as start:
            with self.assertRaises(ValueError):
                backend.main(["luz", "welcome", "salvar", "barra", "single"])
            start.assert_not_called()
            with self.assertRaises(SystemExit):
                backend.main(["luz", "barra", "raindrop"])
            start.assert_called_once_with("/usr/bin/avell-luz", ["avell-luz", "barra", "raindrop"])
