"""Simula os dois modelos em GTK3, sem alterar o hardware."""
from unittest.mock import patch
import subprocess
import sys
from test_storm570 import load


def exercise(storm):
    # O detector é executado na importação. Forçar o modelo pelo leitor de DMI.
    real_open = open
    def fake_open(path, *args, **kwargs):
        if str(path).startswith("/sys/class/dmi/id/"):
            import io
            return io.StringIO("STORM 570 TI" if storm else "C62 LIV")
        return real_open(path, *args, **kwargs)
    with patch("builtins.open", side_effect=fake_open):
        gui = load("gui", "avell-fan-gui")
    assert bool(gui.STORM) == storm
    with patch.object(gui, "set_perfil") as change, patch.object(gui.App, "criar_bandeja"):
        app = gui.App()
        app.set_application_id("co.rotalabs.AvellFan.TestStorm" if storm else "co.rotalabs.AvellFan.TestC62")
        assert app.register(None)
        w = gui.Janela(app)
        panel = gui.PainelBandeja(app)
        if storm:
            assert not hasattr(w, "editor")
            for profile, ac in (("equilibrado", False), ("desempenho", True), ("custom", True), (None, False)):
                state = dict(temp_cpu=56, temp_gpu=40, fan1_pct=30, fan2_pct=40,
                             perfil=profile, tomada=ac) if profile else None
                w.atualizar(state)
                panel.atualizar(state)
                for buttons in (w.radios, panel.items):
                    assert buttons["desempenho"].get_sensitive() == (profile == "desempenho")
                    assert [k for k,b in buttons.items() if b.get_active()] == ([profile] if profile in gui.NOME else [])
        else:
            assert hasattr(w, "editor") and "auto" in w.radios
        change.assert_not_called()
        w.destroy()
        panel.destroy()
        app.quit()
    print("GTK OK", "STORM" if storm else "C62")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        for modelo in ("c62", "storm"):
            subprocess.run([sys.executable, __file__, modelo], check=True)
    else:
        exercise(sys.argv[1] == "storm")
