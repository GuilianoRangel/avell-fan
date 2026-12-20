"""Testes offline em sysfs descartável. Nenhuma troca de perfil na máquina."""
import errno
import importlib.machinery
import importlib.util
from contextlib import redirect_stdout
from io import StringIO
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
ctl = load("stormctl", "storm570/linux/stormctl.py")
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

    def test_diagnostico_curvas(self):
        self.enterContext(patch.object(ctl, "WMI", self.root))
        sessao = self.write("fan_session", "phase=idle attempt=0 checks=0 total=0")
        nativo = "mode_0751=30 split_07c5=08 enable_07c6=00 profile_0741=80 flags_0727=80"
        self.write("fan_profile_state", nativo)
        # O observador deve funcionar sem consultar fan_control_state.
        self.assertIn("0751, 07c5, 0741, 0727", ctl.diagnostico_curvas(completo=False))
        base = "mode_0751=00 split_07c5=20 enable_07c6=00"
        self.write("fan_profile_state", base + " profile_0741=04 flags_0727=c0")
        self.assertIn("tabela não conferida", ctl.diagnostico_curvas(completo=False))
        cabecalho = base + " direct_1804=40 direct_1809=41"
        zeros = [f"{a:04x}:" + " 00" * 16 for a in range(0xf00, 0xf60, 16)]
        self.write("fan_control_state", "\n".join([cabecalho, *zeros]))
        self.assertIn("base M4T1 compatível", ctl.diagnostico_curvas())
        ctl.conferir_banco_inativo([cabecalho, *zeros], "Base")
        with patch.object(ctl, "ler_perfil_nativo", side_effect=[ctl.ler_perfil_nativo(), (nativo, {})]):
            with self.assertRaises(BlockingIOError):
                ctl.diagnostico_curvas()
        zeros[-1] = zeros[-1][:-2] + "01"
        self.write("fan_control_state", "\n".join([cabecalho, *zeros]))
        self.assertIn("95/96 bytes zerados", ctl.diagnostico_curvas())
        for linhas in ([cabecalho, *zeros], [cabecalho, *zeros[:-1]], [cabecalho, *reversed(zeros)]):
            with self.assertRaises(ValueError):
                ctl.conferir_banco_inativo(linhas, "Base")
        sessao.write_text("phase=recovery attempt=1 checks=0 total=6")
        with self.assertRaises(ValueError):
            ctl.diagnostico_curvas()
        self.run.assert_not_called()

    def preparar_sonda(self):
        self.enterContext(patch.object(ctl, "WMI", self.root))
        self.enterContext(patch.object(ctl, "AC_ONLINE", self.root / "class/power_supply/AC0/online"))
        self.enterContext(patch.object(ctl, "DMI", self.root / "class/dmi/id"))
        (self.root / "driver").symlink_to(self.root / "storm570_wmi")
        self.write("storm570_wmi/module/version", "47")
        (self.root / "hwmon").symlink_to(self.root / "class/hwmon")
        self.write("hwmon/hwmon9/temp1_label", "CPU")
        self.write("hwmon/hwmon9/temp2_label", "GPU")
        self.write("fan_session", "phase=idle attempt=0 checks=0 total=0")
        self.write("fan_curve_phase", "idle")
        self.write("fan_curve_error", "attempt=0 operation=none")
        self.write("fan_capabilities", "model_0740=1a status_078e=fc bit6=1")

    def seletores_sonda(self, valores, ultimo="00"):
        modo, split, banco, perfil, flags = valores.split("/")
        base = f"mode_0751={modo} split_07c5={split} enable_07c6={banco}"
        self.write("fan_profile_state", f"{base} profile_0741={perfil} flags_0727={flags}")
        linhas = [base + " direct_1804=38 direct_1809=38"]
        linhas.extend(f"{a:04x}:" + " 00" * 16 for a in range(0xf00, 0xf60, 16))
        linhas[-1] = linhas[-1][:-2] + ultimo
        self.write("fan_control_state", "\n".join(linhas))

    def executar_sonda(self):
        abrir = Path.open
        def somente_leitura(path, mode="r", *args, **kwargs):
            self.assertEqual(mode, "r")
            self.assertTrue(path.resolve().is_relative_to(self.root))
            self.assertNotEqual(path.name, "fan_custom_probe")
            return abrir(path, mode, *args, **kwargs)

        with (patch.object(Path, "open", somente_leitura),
              patch.object(ctl.sys, "argv", ["stormctl", "perfil", "sonda-custom"]),
              redirect_stdout(StringIO()) as saida):
            ctl.main()
        self.run.assert_not_called()
        return saida.getvalue()

    def test_sonda_custom_bases(self):
        self.preparar_sonda()
        for nome, trio in (("GX", "20/04/01"), ("Linux de bancada", "20/00/04"),
                           ("V47 após retomada", "08/00/80"), ("V48 ciclo nativo", "08/00/00")):
            for fase, inicio, fim in (("Office", "a0", "80"), ("Custom", "00", "c0")):
                alvo = f"{inicio}/{trio}/{fim}"
                self.seletores_sonda(alvo, "fe" if nome == "GX" else "00")
                texto = self.executar_sonda()
                self.assertIn(f"{nome} · {fase} {alvo} · coincide", texto)
                self.assertEqual(texto.count("· coincide"), 1)
                self.assertEqual("Curvas M4T1 · pré-condições observadas" in texto,
                                 alvo == "00/20/00/04/c0")
        self.write("storm570_wmi/module/version", "49")
        self.seletores_sonda("20/08/00/00/80")
        texto = self.executar_sonda()
        self.assertIn("divergências restantes para M4T1 · 07c5", texto)
        self.assertNotIn("pré-condições observadas", texto)
        self.seletores_sonda("30/08/00/80/80")
        texto = self.executar_sonda()
        self.assertIn("V47 após retomada · Office a0/08/00/80/80 · diverge em 0751\n", texto)
        self.assertIn("divergências restantes para M4T1 · 07c5, 0741", texto)
        self.assertNotIn("pré-condições observadas", texto)
        self.seletores_sonda("00/60/00/04/80")
        self.assertIn("Ensaio de flag 00/60/00/04/80 · pré-condições observadas", self.executar_sonda())

    def test_diagnostico_rapido_sem_banco(self):
        self.preparar_sonda()
        self.seletores_sonda("20/08/00/00/80")
        (self.root / "fan_control_state").unlink()
        with (patch.object(ctl.sys, "argv", ["stormctl", "perfil", "diagnostico", "--seletores"]),
              redirect_stdout(StringIO()) as saida):
            ctl.main()
        self.assertIn("divergências M4T1 em 0751, 07c5, 0727", saida.getvalue())
        self.run.assert_not_called()

    def test_sonda_custom_guardas(self):
        self.preparar_sonda()
        self.seletores_sonda("00/20/00/04/c0", "01")
        self.assertIn("diverge em 0f00–0f5f", self.executar_sonda())
        self.seletores_sonda("00/20/00/04/c0")
        for campo, valor in (("hwmon/hwmon9/temp1_input", "75000"), ("hwmon/hwmon9/temp2_input", "0"),
                             ("class/power_supply/AC0/online", "0"), ("fan_curve_error", "attempt=1 operation=guard"),
                             ("fan_capabilities", "model_0740=1a status_078e=bc bit6=0")):
            original = (self.root / campo).read_text().strip()
            self.write(campo, valor)
            self.assertNotIn("pré-condições observadas", self.executar_sonda())
            self.write(campo, original)
        with patch.object(ctl, "contexto_custom", side_effect=[ctl.contexto_custom(), ()]):
            with self.assertRaises(BlockingIOError):
                self.executar_sonda()
        self.write("fan_curve_phase", "recovery")
        with patch.object(ctl, "ler_perfil_nativo", side_effect=AssertionError("EC ocupado")):
            with self.assertRaises(ValueError):
                self.executar_sonda()

    def test_sessao_curvas(self):
        path = "bus/wmi/devices/ABBC0F6F-8EA1-11D1-00A0-C90629100000/fan_session"
        self.write(path, "phase=idle attempt=1 checks=6 total=6")
        self.assertEqual(backend.estado_painel(backend.sessao_curva()), backend.estado())
        self.write(path, "phase=active attempt=2 checks=1 total=6 cpu_temp=53 gpu_temp=44 cpu_duty=60 gpu_duty=70")
        with patch.object(backend, "estado", side_effect=AssertionError("EC ocupado")):
            sessao = backend.sessao_curva()
            self.assertEqual(backend.estado_painel(sessao), dict(
                temp_cpu=53, temp_gpu=44, fan1_pct=30, fan2_pct=35, perfil="custom", tomada=True))
            for alteracao in (dict(phase="restoring"), dict(checks="0"), dict(gpu_duty="201")):
                self.assertIsNone(backend.estado_painel(dict(sessao, **alteracao)))
        for campos in ("phase=active", "phase=active attempt=1 checks=7 total=6",
                       "phase=invalid attempt=1 checks=0 total=0"):
            self.write(path, campos)
            with self.assertRaises(ValueError):
                backend.sessao_curva()
        self.run.assert_not_called()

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
        for numero in ("46", "47", "48", "49"):
            self.write("module/storm570_wmi/version", numero)
            with patch("builtins.print") as saida:
                backend.main(["status"])
                saida.assert_any_call(f"STORM 570 TI · NB004703 · EC 1.14 · storm570_wmi V{numero}")
        for numero in ("45", "50", "49-rc1"):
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
