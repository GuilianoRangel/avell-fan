"""Classificação offline. Nenhum processo real é movido."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import cargas


class Classificacao(unittest.TestCase):
    def test_cargas(self):
        for line in [
            'npm test', 'npm run test:cov', 'npm run build:api',
            'pnpm run build', 'yarn test', 'node /tmp/p/node_modules/.bin/jest --coverage',
            'node /usr/local/lib/node_modules/npm/bin/npm-cli.js run test',
            'node /a/@angular/cli/bin/ng.js build', 'node /b/vite/bin/vite.js build',
            'node /tmp/jest-worker/build/workers/processChild.js',
            'python3 -m pytest', 'make -j8', 'ninja -C out', 'cargo test',
            'go build', 'node /tmp/tsc --noEmit', 'bash ./gradlew test',
            'node --require hook.js /p/node_modules/jest/bin/jest.js',
        ]:
            with self.subTest(line=line):
                self.assertTrue(cargas.classify(line.split()))

    def test_interativos(self):
        for line in [
            'chrome --type=renderer', 'webstorm', 'kiro', 'gnome-shell',
            'node server.js test', 'node /a/typescript/lib/tsserver.js', 'node /a/jest.js.backup',
            'npm start', 'npm run dev', 'npm install', 'npm run contest',
            'git commit', 'sh -c npm run test', 'python3 worker.py test', 'bash',
            'node /tmp/@angular/cli/bin/ng.js serve', 'node /b/vite/bin/vite.js',
            'node /opt/esbuild/bin/esbuild --service=0.25', 'gmake --version',
            'node /usr/share/kiro/extensionHostProcess.js', 'java -jar app.jar test',
        ]:
            with self.subTest(line=line):
                self.assertFalse(cargas.classify(line.split()))


class Recursos(unittest.TestCase):
    def test_confere_limites_agregados_no_kernel(self):
        with TemporaryDirectory() as d, patch.object(cargas, "TARGET", Path(d)):
            self.assertFalse(cargas.limited())
            for name, value in cargas.LIMITS.items():
                (Path(d) / name).write_text(value)
            (Path(d) / "cpu.max").write_text("400000 100000")
            self.assertTrue(cargas.limited())
            (Path(d) / "memory.swap.max").write_text("max")
            self.assertFalse(cargas.limited())

    def test_outro_clone_so_para_consulta(self):
        with TemporaryDirectory() as d, patch.object(cargas, "USER", Path(d)), \
                patch.object(cargas, "active", return_value=True), patch.object(cargas, "limited", return_value=True):
            for path, value in cargas.files().items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(value.replace(str(cargas.BASE), "/outro clone"))
            self.assertIsNone(cargas.status())
            self.assertTrue(cargas.other_checkout())
            with self.assertRaises(RuntimeError):
                cargas.configure(False)
            (Path(d) / cargas.WATCH).write_text("externa")
            self.assertFalse(cargas.other_checkout())

    def test_preserva_regra_externa(self):
        with TemporaryDirectory() as d, patch.object(cargas, "USER", Path(d)), patch("subprocess.run") as run:
            unit = Path(d) / cargas.SLICE
            unit.write_text("externa")
            for enabled in (True, False):
                with self.assertRaises(RuntimeError):
                    cargas.configure(enabled)
            self.assertEqual(unit.read_text(), "externa")
            run.assert_not_called()

    def test_historico_apenas_em_pressao_e_com_intervalo(self):
        with patch("kiro.metrics", return_value=(0, 12)) as metrics, patch.object(cargas, "top_memory") as top, patch("builtins.print"):
            self.assertEqual(cargas.log_pressure(-60), -60)
            metrics.return_value = (35, 2)
            last = cargas.log_pressure(-60)
            self.assertEqual(cargas.log_pressure(last), last)
            top.assert_called_once()


if __name__ == '__main__':
    unittest.main()
