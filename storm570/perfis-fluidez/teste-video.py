"""Testes isolados do perfil. Sem escrever no kernel ou chamar o systemd."""
import contextlib
import io
from pathlib import Path
import runpy
import tempfile
from unittest.mock import patch
import video
import oomd

g = runpy.run_path(str(Path(__file__).with_name("fluidez")))["apply"].__globals__
g["UID"] = 1000  # UID dos arquivos de referência, independente da conta da CI.
profiles = {name:g["load"](name) for name in (
    "original", "01-cpu", "02-aplicativos", "03-sessao", "04-kiro", "05-video", "06-oomd", "07-cargas")}
assert profiles["05-video"] == dict(profiles["04-kiro"], video="on")
assert profiles["07-cargas"] == dict(profiles["06-oomd"], cargas=True)
assert profiles["original"]["video"] == "auto"
with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    temp = Path(folder)
    g["APPS"] = temp
    (temp/"memory.current").write_text("1")
    fake = temp/"gpu"
    fake.mkdir()
    for key, value in video.IDENTITY.items():
        (fake/key).write_text(value)
    (temp/"nvidia").mkdir()
    (fake/"driver").symlink_to(temp/"nvidia")
    control, status = fake/"control", fake/"status"
    control.write_text("auto")
    status.write_text("active")
    with patch.multiple(video, GPU=fake, CONTROL=control, STATUS=status), patch('subprocess.run') as run:
        def fake_tee(args, **kwargs):
            assert args[-2:] == ["/usr/bin/tee", str(control)]
            assert kwargs["input"] in ("auto\n","on\n")
            control.write_text(kwargs["input"])
        run.side_effect=fake_tee
        for mode in ("on","auto"):
            video.set_policy(mode)
            assert video.policy()==mode
        (fake/"vendor").write_text("0x8086")
        try: video.set_policy("on")
        except RuntimeError: pass
        else: raise AssertionError("GPU indevida aceita")
        assert run.call_count==2

    g["current"]=lambda:state.copy()
    g["change"]=lambda k,v:state.__setitem__(k,v)
    with (patch.object(video,"supported",return_value=True), patch.object(video,"status",return_value="active"),
          patch.object(oomd,"status",return_value=(True,"OK"))):
        for base in profiles.values():
            for name,target in profiles.items():
                state=base.copy()
                g["apply"](name)
                assert state==target
        state=profiles["original"].copy()
        def fail(key,value):
            state[key]=value
            if key=="video" and value=="on":
                raise RuntimeError("simulada")
        g["change"]=fail
        try: g["apply"]("05-video")
        except RuntimeError as e: assert str(e)=="simulada"
        else: raise AssertionError("falha não detectada")
        assert state==profiles["original"]
print(f"OK: {len(profiles)**2} trocas simuladas, herança, on/auto, identidade PCI e reversão após falha.")
