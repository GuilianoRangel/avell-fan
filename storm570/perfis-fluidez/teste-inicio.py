"""Simula um login sem tocar nos serviços nem nos cgroups ativos."""
from pathlib import Path
import runpy
from unittest.mock import patch
import video
import oomd

g = runpy.run_path(str(Path(__file__).with_name("fluidez")))["startup"].__globals__
g["UID"] = 1000  # UID dos arquivos de referência, independente da conta da CI.
original = g["load"]("original")
expected = g["load"]("07-cargas")
system = {"video", "protecao_gerenciador", "protecao_usuario", "protecao_usuarios"}
calls = []
def simulated_change(key, value):
    assert key not in system, key
    calls.append(key)
    live[key] = value
g["current"] = lambda: live.copy()
g["change"] = simulated_change
with (patch.object(video, "status", return_value="active"),
      patch.object(oomd, "status", return_value=(True, "OK")),
      patch("subprocess.run", side_effect=AssertionError)):
    live = dict(original)
    live.update({key:expected[key] for key in system})
    g["startup"]()
    assert live == expected and set(calls) == {"peso_sessao", "protecao_sessao", "kiro", "oomd", "cargas"}
    assert calls.index("kiro") < calls.index("oomd")
    calls.clear()
    g["startup"]()
    assert not calls
    live = dict(original)
    try:
        g["startup"]()
    except RuntimeError as exc:
        assert all(key in str(exc) for key in system)
        assert live["kiro"] and live["video"] == "auto"
    else:
        raise AssertionError("Falha na parte de sistema não detectada")
print("OK em simulação: login, repetição e falha dos ajustes de sistema sem elevação no login.")
