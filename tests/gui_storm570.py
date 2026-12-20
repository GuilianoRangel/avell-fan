"""Simula os dois modelos em GTK3, sem alterar o hardware."""
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
import time
from unittest.mock import patch
import subprocess
import sys
from test_storm570 import load


def testar_partida(gui, painel, aguardar):
    """Exercita o diálogo real sem executar a CLI nem gravar o controlador."""
    gtk = gui.Gtk
    aceitar = gtk.ResponseType.ACCEPT
    opcoes = [
        ("Teclado · WASD e setas em vermelho", ("teclado", "gaming", "--cor", "ff0000")),
        ("Teclado · WASD e setas em azul", ("teclado", "gaming", "--cor", "0000ff")),
        ("Barra · Raindrop azul", ("barra", "raindrop")),
        ("Barra · Breathing azul", ("barra", "breathing")),
    ]

    def responder(dialogo):
        gravar = dialogo.get_widget_for_response(aceitar)
        lista = next(c for c in dialogo.get_content_area().get_children()
                     if isinstance(c, gtk.ComboBoxText))
        assert lista.get_active() == -1 and not gravar.get_sensitive()
        lista.set_active(indice)
        assert lista.get_active_text() == titulo and gravar.get_sensitive()
        return resposta

    # O GTK usa -1 quando não há seleção. Mesmo uma confirmação programática
    # nessa situação não pode escolher a última opção da lista.
    with patch.object(gui.LUZ, "executar") as cli, patch.object(gtk.Dialog, "run", return_value=aceitar):
        painel.partida()
        aguardar()
        cli.assert_not_called()

    with patch.object(gui.LUZ, "executar") as cli, patch.object(gtk.Dialog, "run", responder):
        for indice, (titulo, argumentos) in enumerate(opcoes):
            for resposta in (gtk.ResponseType.CANCEL, aceitar):
                cli.reset_mock()
                painel.partida()
                aguardar()
                if resposta == aceitar:
                    cli.assert_called_once_with("welcome", "salvar-usb", *argumentos, "--aplicar")
                else:
                    cli.assert_not_called()


def testar_ventoinhas(gui, w):
    painel, vent = w.ventoinhas, gui.VENT
    falha = TestCase().assertRaises
    estado = dict(temp_cpu=53, temp_gpu=44, fan1_pct=29, fan2_pct=30, perfil="desempenho", tomada=True)
    idle = dict(phase="idle", checks="0", total="0", attempt="0")
    w.secoes["curvas"].set_active(True)
    w.atualizar(estado, idle)
    assert painel.niveis == {"CPU": 2, "GPU": 0}
    assert "T2 · 35%" in painel.previa["CPU"].get_text()
    for temp, esperado in [(51, 2), (50, 1), (51, 1), (52, 2), (85, 10), (0, None), (46, 0)]:
        painel.atualizar(dict(estado, temp_cpu=temp), idle)
        assert painel.niveis == {"CPU": esperado, "GPU": 0}
    painel.atualizar(dict(estado, temp_cpu=48, temp_gpu=46), idle)
    assert painel.niveis == {"CPU": 1, "GPU": 1}
    with patch.object(vent, "executar") as cli:
        painel.minimo.set_value(42)
        painel.elevar.clicked()
        assert painel.valores[:5] == [42, 42, 42, 42, 50]
        assert painel.curvas["GPU"] == painel.padrao["GPU"]
        assert "T1 · 42%" in painel.previa["CPU"].get_text()
        painel.minimo.set_value(31)
        painel.elevar.clicked()
        assert painel.valores[0] == painel.minimo.get_value_as_int() == 42
        painel.abas["GPU"].set_active(True)
        assert painel.minimo.get_value_as_int() == 30
        painel.ponto.set_active(0)
        painel.percentual.set_value(32)
        assert painel.minimo.get_value_as_int() == 32
        painel.minimo.set_value(55)
        painel.elevar.clicked()
        assert painel.valores[:7] == [55] * 6 + [60]
        assert painel.curvas["CPU"][0] == 42
        painel.abas["CPU"].set_active(True)
        painel.ponto.set_active(1)
        painel.desfazer.clicked()
        assert painel.curvas == painel.padrao
        cli.assert_not_called()
        cli.return_value = "seletores lidos"
        painel.verificar.clicked()
        prazo = time.monotonic() + 3
        while painel.ocupado:
            assert time.monotonic() < prazo
            gui.GLib.MainContext.default().iteration(False)
            time.sleep(.005)
        cli.assert_called_once_with("perfil", "diagnostico", "--seletores")
        assert painel.resultado.get_text() == "seletores lidos"
    assert not painel.aplicar.get_sensitive() and not painel.parar.get_sensitive()
    assert "29%" in painel.telemetria["CPU"].get_text() and w.radios["desempenho"].get_active()
    assert painel.valores[1] == 30
    painel.percentual.set_value(33)
    painel.abas["GPU"].set_active(True)
    assert painel.valores[1] == 35
    grafico = painel.grafico
    with patch.object(grafico, "get_allocated_width", return_value=800), \
            patch.object(grafico, "get_allocated_height", return_value=218):
        x, y = grafico.xy(1, 35)
        grafico.pressionar(None, SimpleNamespace(button=1, x=x, y=y))
        grafico.mover(None, SimpleNamespace(y=grafico.xy(1, 12)[1]))
        assert painel.valores[1] == 30
        grafico.mover(None, SimpleNamespace(y=grafico.xy(1, 32)[1]))
        grafico.soltar()
    assert painel.valores[1] == 32 and painel.curvas["CPU"][1] == 33
    painel.ponto.set_active(10)
    assert not painel.percentual.get_sensitive() and painel.valores[10] == 100
    with TemporaryDirectory() as pasta:
        arq = Path(pasta) / "teste.json"
        vent.salvar(arq, painel.curvas)
        assert vent.carregar(arq) == painel.curvas
        with falha(ValueError):
            vent.salvar(arq, painel.padrao)
        for i, chave, valor in [(0, "UpT", 1), (1, "UpT", 49), (1, "Duty", 29),
                                (1, "Duty", 36), (1, "Duty", 30.5), (2, "ID", 1)]:
            dados = json.loads(vent.MODELO.read_text())
            dados["CPU"][i][chave] = valor
            arq.write_text(json.dumps(dados))
            with falha(ValueError):
                vent.carregar(arq)
    assert "Simulação concluída" in vent.testar(painel.curvas, 1)
    custom = dict(estado, perfil="custom")
    with patch.object(vent, "executar") as cli, patch.object(gui.STORM, "sessao_curva", return_value=idle), \
            patch.object(gui.STORM, "estado_painel", return_value=estado) as ler:
        with falha(ValueError):
            vent.testar(painel.curvas, 1, gui.STORM)
        assert cli.call_count == 1 and cli.call_args.args[-1] == "--simular"
        ler.return_value = custom
        cli.reset_mock()
        cli.side_effect = ["", ValueError("base recusada")]
        with falha(ValueError):
            vent.testar(painel.curvas, 1, gui.STORM)
        assert cli.call_count == 2 and cli.call_args.args == ("base-bancada",)
        cli.side_effect = None
        cli.reset_mock()
        vent.testar(painel.curvas, 5, gui.STORM)
        previa, base, escrita = cli.call_args_list
        assert previa.args == (*escrita.args, "--simular") and base.args == ("base-bancada",)
        assert escrita.args[-2:] == ("--minutos", "5")
        vent.encerrar("7")
        cli.assert_called_with("perfil", "automatico", "--tentativa", "7")
    painel.atualizar(custom, idle)
    assert painel.aplicar.get_sensitive()
    for s in (None, dict(custom, tomada=False), dict(custom, temp_cpu=75), dict(custom, temp_gpu=75)):
        painel.atualizar(s, idle)
        assert not painel.aplicar.get_sensitive()
    for fase, checks in (("recovery", "1"), ("active", "0"), ("active", "1"), ("active", "6")):
        w.atualizar(custom, dict(phase=fase, checks=checks, total="6", attempt="7"))
        assert not painel.verificar.get_sensitive()
        assert not painel.aplicar.get_sensitive() and not any(b.get_sensitive() for b in w.radios.values())
        assert painel.parar.get_sensitive() == (fase == "active" and checks == "1")
    painel.restaurar.clicked()
    assert painel.valores[1] == 35 and painel.curvas["CPU"][1] == 33
    painel.desfazer.clicked()
    assert painel.curvas == painel.padrao
    w.secoes["ventoinhas"].set_active(True)


def testar_iluminacao(gui, w):
    stormctl = load("stormctl", "storm570/linux/stormctl.py")
    modulo = gui.LUZ
    painel = w.iluminacao
    posicoes = set()
    for nome, _, x, y, largura, altura in modulo.layout():
        for i in range(x, x + largura):
            for j in range(y, y + altura):
                assert (i, j) not in posicoes and i < 40 and j < 7, nome
                posicoes.add((i, j))
    assert set(painel.teclas) == set(stormctl.KEY_POSITIONS)
    assert len(painel.teclas) == len(list(modulo.layout())) == 102

    def aguardar():
        prazo = time.monotonic() + 4
        while painel.ocupado or painel.pendentes:
            assert time.monotonic() < prazo, "Tempo excedido na interface"
            gui.GLib.MainContext.default().iteration(False)
            time.sleep(0.005)

    exemplo = Path(stormctl.__file__).parents[1] / "perfis-iluminacao/wasd-vermelho-raindrop.json"
    estados = json.loads(exemplo.read_text())["dispositivos"]
    envios = []

    def cli(*args):
        assert args[0] == "perfil-luz"
        destino = args[-1] if "--dispositivo" in args else None
        arquivo = Path(args[2])
        if args[1] == "salvar":
            dados = {destino: estados[destino]} if destino else estados
            arquivo.write_text(json.dumps({"versao": 1, "dispositivos": dados}))
        else:
            dados = stormctl.validar_perfil_luz(json.loads(arquivo.read_text()))
            if destino:
                dados = {destino: dados[destino]}
            envios.append(dados)
            estados.update(dados)

    with patch.object(modulo, "executar", side_effect=cli):
        painel.carregar()
        aguardar()
        assert painel.grupo == "wasd" and not envios
        painel.grupos["virtual"].set_active(True)
        assert not painel.cores_teclado.get_sensitive()
        for n in ("esc", "ç", "num5"):
            painel.teclas[n].clicked()
        assert set(painel.selecao()) == {"esc", "ç", "num5"} and not painel.pendentes
        painel.paletas["teclado"]["00ff00"].clicked()
        aguardar()
        assert list(envios[-1]) == ["teclado"] and not painel.selecao()
        keys = estados["teclado"]["keys"]
        assert all(keys[k] == "ff0000" for k in modulo.WASD)
        assert all(keys[k] == "00ff00" for k in ("esc", "ç", "num5"))
        painel.teclas["ç"].clicked()
        painel.apagar.clicked()
        aguardar()
        keys = estados["teclado"]["keys"]
        assert keys["ç"] == "000000" and keys["num5"] == "00ff00"
        painel.efeitos["breathing"].set_active(True)
        painel.paletas["barra"]["00ff00"].clicked()
        for valor in range(70, 24, -1):
            painel.escalas["brilho"][0].set_value(valor)
        painel.escalas["velocidade"][0].set_value(1)
        aguardar()
        assert len(envios) == 3 and list(envios[-1]) == ["barra"]
        assert estados["barra"] == dict(stormctl.perfil_barra("breathing", "00ff00", 25, 1), apagado=False)
        painel.reler.clicked()
        aguardar()
        assert painel.estados == estados and len(envios) == 3
        for ligar in (False, True):
            painel.chaves["teclado"].set_active(ligar)
            aguardar()
            assert estados["teclado"]["apagado"] != ligar and estados["teclado"]["keys"] == keys
        painel.destino.set_active_id("teclado")
        painel.perfil(False, str(exemplo))
        aguardar()
        assert painel.grupo == "wasd" and estados["barra"]["efeito"] == "breathing"
        with TemporaryDirectory() as pasta:
            salvo = Path(pasta) / "luz.json"
            painel.perfil(True, str(salvo))
            aguardar()
            assert json.loads(salvo.read_text())["dispositivos"] == {"teclado": estados["teclado"]}
        with patch.object(modulo, "executar", side_effect=ValueError("Operação recusada")):
            painel.grupos["todas"].set_active(True)
            painel.paletas["teclado"]["ffffff"].clicked()
            aguardar()
            assert painel.mensagem.get_text() == "Operação recusada"
            assert painel.estados == estados and painel.controles.get_sensitive()
        assert len(envios) == 6
        painel.grupos["todas"].set_active(True)
        cor = gui.Gdk.RGBA()
        cor.parse("#123abc")
        painel.personalizadas["teclado"].set_rgba(cor)
        painel.personalizadas["teclado"].emit("color-set")
        aguardar()
        assert estados["teclado"]["background"] == "123abc" and not estados["teclado"]["keys"]
        painel.grupos["wasd"].set_active(True)
        painel.paletas["teclado"]["ff0000"].clicked()
        aguardar()
        assert estados["teclado"]["keys"] == dict.fromkeys(modulo.WASD, "ff0000")
        assert estados["teclado"]["background"] == "000000"
        assert estados["barra"]["efeito"] == "breathing"
        gui.GLib.idle_add(lambda: next(d for d in gui.Gtk.Window.list_toplevels()
                                       if isinstance(d, gui.Gtk.Dialog)).response(gui.Gtk.ResponseType.CANCEL))
        painel.partida()
        assert not painel.ocupado and not painel.pendentes and len(envios) == 8
        testar_partida(gui, painel, aguardar)

        # Limpar a seleção não pode produzir a escrita que apaga as teclas.
        iniciais = dict(estados["teclado"]["keys"])
        iniciais.update(dict.fromkeys(("esc", "ç", "num5"), "00ff00"))
        iniciais.update(dict.fromkeys(("f1", "f2", "f3"), "00ffff"))
        iniciais.update(dict.fromkeys(("j", "k", "l"), "ff6a00"))
        estados["teclado"] = dict(estados["teclado"], keys=iniciais, brightness=50)
        painel.carregar()
        aguardar()
        assert painel.grupo == "virtual"
        antes = len(envios)
        grupo = ("j", "k", "l", "ç")
        for nome in grupo:
            painel.teclas[nome].clicked()
        painel.limpar.clicked()
        aguardar()
        assert not painel.selecao() and len(envios) == antes
        assert painel.estados["teclado"]["keys"] == iniciais
        for nome in grupo:
            painel.teclas[nome].clicked()
        painel.apagar.clicked()
        aguardar()
        apagadas = iniciais | dict.fromkeys(grupo, "000000")
        assert estados["teclado"]["keys"] == apagadas and not painel.selecao()
        extras = ("espaco", "enter", "num_enter")
        for nome in extras:
            painel.teclas[nome].clicked()
        cor.parse("#ffd700")
        painel.personalizadas["teclado"].set_rgba(cor)
        painel.personalizadas["teclado"].emit("color-set")
        aguardar()
        assert estados["teclado"]["keys"] == apagadas | dict.fromkeys(extras, "ffd700")
        assert estados["teclado"]["brightness"] == 50 and not painel.selecao()
        assert [list(lote) for lote in envios[antes:]] == [["teclado"], ["teclado"]]
    print("GTK OK · ABNT2, envio por dispositivo, perfis e recuperação")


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
        with ExitStack() as stack:
            if storm:
                stack.enter_context(patch.object(gui.STORM, "conferir_modelo"))
                stack.enter_context(patch.object(gui.LUZ, "CLI", sys.executable))
            with patch.object(app, "atualizar", return_value=False):
                assert app.register(None)
            w = gui.Janela(app)
        panel = gui.PainelBandeja(app)
        if storm:
            assert not hasattr(w, "editor")
            testar_ventoinhas(gui, w)
            testar_iluminacao(gui, w)
            for profile, ac in (("equilibrado", False), ("desempenho", True), ("custom", True), (None, False)):
                state = dict(temp_cpu=56, temp_gpu=40, fan1_pct=30, fan2_pct=40,
                             perfil=profile, tomada=ac) if profile else None
                w.atualizar(state)
                panel.atualizar(state)
                for buttons in (w.radios, panel.items):
                    assert buttons["desempenho"].get_sensitive() == (profile == "desempenho")
                    assert [k for k,b in buttons.items() if b.get_active()] == ([profile] if profile in gui.NOME else [])
            app.janela, app.painel = w, panel
            ok = dict(temp_cpu=56, temp_gpu=40, fan1_pct=30, fan2_pct=40, perfil="desempenho", tomada=True)
            with patch.object(app, "activate"):
                app.aviso_storm("Falha ao trocar")
            assert w.banner.get_visible()
            app.limpar_aviso_perfil()
            assert not w.banner.get_visible()
            w.banner.show_msg("Outro aviso", "error")
            app.limpar_aviso_perfil()
            assert w.banner.get_visible()
            app.exibir_status(ok)
            app.bloquear_perfis()
            for grupo in (w.radios, panel.items):
                assert not any(botao.get_sensitive() for botao in grupo.values())
            w.grafico.hist.clear()
            with patch.object(gui.time, "monotonic", side_effect=[10, 11, 13, 14, 15]):
                app.receber_storm(0, ok, False)
                app.receber_storm(0, None, True)
                assert w.pill.get_text() == "Desempenho" and w.card_cpu.valor.get_text() == "56"
                assert len(w.grafico.hist) == 1
                app.receber_storm(0, None, True)
                assert w.pill.get_text() == "WMI indisponível" and not w.radios["economia"].get_sensitive()
                app.receber_storm(0, ok, False)
                assert w.radios["desempenho"].get_active() and len(w.grafico.hist) == 2
                app.receber_storm(0, None, False)
                assert w.pill.get_text() == "WMI indisponível"
            with patch.object(gui.threading, "Thread") as worker:
                app.atualizar()
                app.atualizar()
                worker.return_value.start.assert_called_once()
                app.geracao_perfil += 1
                app.receber_storm(0, ok, False)
                assert len(w.grafico.hist) == 2 and worker.call_count == 2
        else:
            assert hasattr(w, "editor") and "auto" in w.radios
            assert not hasattr(w, "ventoinhas") and "curvas" not in w.secoes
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
