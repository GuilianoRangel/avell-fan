"""Simula o registro da sessão e a reversão sem alterar o desktop."""
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import oomd
import video

g = runpy.run_path(str(Path(__file__).with_name("fluidez")))["apply"].__globals__
g["UID"] = 1000  # UID dos arquivos de referência, independente da conta da CI.
base = g["load"]("05-video")
assert g["load"]("06-oomd") == dict(base, oomd=True)
assert not any(g["load"](n)["oomd"] for n in (
    "original", "01-cpu", "02-aplicativos", "03-sessao", "04-kiro", "05-video"))
header = f"""Dry Run: no
Swap Monitored CGroups:
    Path: {oomd.GROUP}
Memory Pressure Monitored CGroups:
"""
entry = f"""    Path: {oomd.GROUP}
        Memory Pressure Limit: 50.00%
        Memory Pressure Duration: 20s
"""
child = entry.replace(oomd.GROUP, oomd.GROUP + "/app.slice")
assert oomd.parse_dump(header + child + entry + child)[0]
for text in (header, header + child, (header + entry).replace("no", "yes"),
             header + entry.replace("20s", "30s"), header + entry.replace("50.", "60.") + child, ""):
    assert not oomd.parse_dump(text)[0]

with (TemporaryDirectory() as tmp,
      patch.object(oomd, "DROPIN", Path(tmp)/"-.slice.d"/"70-fluidez-oomd.conf"),
      patch.object(oomd, "reload_user") as reload,
      patch.object(oomd, "status", return_value=(True, "OK")) as status,
      patch.object(video, "supported", return_value=True),
      patch.object(video, "status", return_value="active"),
      patch("subprocess.run", side_effect=AssertionError)):
    g["current"] = lambda: dict(base, oomd=oomd.configured())
    g["apply"]("06-oomd")
    g["apply"]("06-oomd")
    assert oomd.configured() and reload.call_count == 1
    status.side_effect = [(False,"ausente"), (True,"OK")]
    g["apply"]("06-oomd")
    assert reload.call_count == 2
    g["apply"]("05-video")
    assert not oomd.DROPIN.exists()
    with patch.object(oomd, "verify", side_effect=RuntimeError("falha simulada")):
        try:
            g["apply"]("06-oomd")
        except RuntimeError as exc:
            assert str(exc) == "falha simulada"
        else:
            raise AssertionError("Falha de registro ignorada")
    assert not oomd.DROPIN.exists()
    oomd.DROPIN.write_text("externo")
    for enabled in (True, False):
        try:
            oomd.configure(enabled)
        except RuntimeError:
            assert oomd.DROPIN.read_text() == "externo"
        else:
            raise AssertionError("Arquivo externo alterado")
print("OK — detecção da sessão, reaplicação, reversão e preservação de configuração externa.")
