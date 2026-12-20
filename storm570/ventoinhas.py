# SPDX-License-Identifier: GPL-3.0-or-later
"""Editor M4T1 e sessões temporárias do STORM. As escritas passam pela CLI do port."""
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
import threading

from gi.repository import Gdk, GLib, Gtk

RAIZ = Path(__file__).resolve().parent
CLI = RAIZ / "linux/stormctl.py"
MODELO = RAIZ / "perfis-linux/M4T1-GPU30-T1-35.json"
spec = importlib.util.spec_from_file_location("tabelas_oem", RAIZ / "linux/comparar-tabelas-oem.py")
OEM = importlib.util.module_from_spec(spec)
spec.loader.exec_module(OEM)
CANAIS = ("CPU", "GPU")


def carregar(caminho):
    if caminho.suffix.lower() != ".json" or not caminho.is_file() or caminho.stat().st_size > 65536:
        raise ValueError("Escolha uma tabela de ventoinhas .json de até 64 KiB.")
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8-sig"))
        for canal in CANAIS:
            pontos = dados[canal]
            if not isinstance(pontos, list) or len(pontos) != 16 or not all(
                    type(p[chave]) is int for p in pontos for chave in ("ID", "UpT", "DownT", "Duty")):
                raise ValueError(f"{canal} requer 16 pontos inteiros.")
            # Os dois extremos não entram na serialização do banco do EC.
            ordenados = sorted(pontos, key=lambda p: p["ID"])
            if ordenados[0]["UpT"] != 0 or ordenados[-1]["DownT"] != 255:
                raise ValueError(f"{canal} tem limiares reservados inválidos.")
        return {c: OEM.validar_canal(dados, c) for c in CANAIS}
    except (TypeError, KeyError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("Perfil inválido. Escolha uma tabela M4T1 com CPU e GPU.") from exc


def salvar(caminho, curvas):
    # Reconstruir do modelo evita propagar campos externos ou ativar o perfil OEM.
    if caminho.suffix != ".json":
        raise ValueError("Use a extensão .json.")
    modelo = json.loads(MODELO.read_text())
    modelo["Name"] = caminho.stem
    for canal in CANAIS:
        for p, valor in zip(modelo[canal], curvas[canal], strict=True):
            p["Duty"] = valor
        OEM.validar_canal(modelo, canal)
    with NamedTemporaryFile("w", dir=caminho.parent, encoding="utf-8") as arq:
        json.dump(modelo, arq, indent=2, ensure_ascii=False)
        arq.write("\n")
        arq.flush()
        # Nunca sobrescrever o modelo, um perfil anterior ou um link.
        try:
            os.link(arq.name, caminho)
        except FileExistsError:
            raise ValueError("Já existe um arquivo com esse nome. Escolha outro.") from None


def limites(curva, i):
    return max(OEM.PISO_OEM[i], curva[i - 1] if i else 0), curva[i + 1]


def nivel_previsto(canal, temperatura, anterior):
    """Simula a histerese da tabela editada. O primeiro ponto segue a subida."""
    if type(temperatura) is not int or not 0 < temperatura < 255:
        return None
    tabela = OEM.LIMIARES[canal]
    nivel = anterior if anterior is not None else 0
    while nivel < 10 and temperatura >= tabela[nivel]:
        nivel += 1
    while nivel > 0 and temperatura <= tabela[16 + nivel]:
        nivel -= 1
    return nivel


def bloqueio(estado, sessao):
    if not sessao:
        return "Sessão indisponível. Confira o módulo WMI."
    fase = sessao["phase"]
    if fase == "recovery":
        return "Recuperação pendente. Confira o estado do controlador antes de continuar."
    if fase == "active":
        return f"Curva temporária · medição {sessao['checks']} de {sessao['total']}"
    if fase != "idle":
        return "Restaurando o firmware…" if fase == "restoring" else "Preparando a curva…"
    if not estado:
        return "Aguardando leitura do controlador."
    if estado["perfil"] != "custom":
        return "O firmware segue o perfil de energia acima. Curvas temporárias exigem o modo de bancada M4T1."
    if not estado["tomada"]:
        return "Conecte a fonte para testar uma curva."
    if not all(0 < estado[k] < 75 for k in ("temp_cpu", "temp_gpu")):
        return "O teste exige CPU e GPU em repouso abaixo de 75 °C."
    return ""


def executar(*args):
    proc = subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True,
                          env=dict(os.environ, AVELL_CURVA_GTK="1"))
    if proc.returncode:
        if proc.returncode in (126, 127):
            raise ValueError("Autorização cancelada ou indisponível. Confira o estado da sessão.")
        linhas = (proc.stderr.strip() or proc.stdout.strip()).splitlines()
        raise ValueError(linhas[-1][:240] if linhas else "O controlador recusou a operação.")
    return proc.stdout


def testar(curvas, minutos, backend=None):
    with TemporaryDirectory() as pasta:
        arquivo = Path(pasta) / "curva.json"
        salvar(arquivo, curvas)
        args = ("perfil", "aplicar", str(arquivo), "--minutos", str(minutos))
        executar(*args, "--simular")
        if backend is None:
            return "Simulação concluída · 16 pontos por canal validados. Nenhuma alteração no controlador."
        sessao = backend.sessao_curva()
        motivo = bloqueio(backend.estado_painel(sessao), sessao)
        if motivo:
            raise ValueError(motivo)
        # Revalidar a base completa. O script repete a leitura sob trava e o
        # módulo confere os registradores na própria transação após a autorização.
        executar("base-bancada")
        executar(*args)
        return "Sessão concluída. Retorno ao firmware verificado."


def encerrar(tentativa):
    executar("perfil", "automatico", "--tentativa", tentativa)
    return "Retorno antecipado ao firmware verificado."


def estilo(widget, nome):
    widget.get_style_context().add_class(nome)
    return widget


def texto(valor, classe="muted"):
    return estilo(Gtk.Label(label=valor, xalign=0), classe)


def adicionar(caixa, widget, expandir=False):
    caixa.pack_start(widget, expandir, True, 0)
    return widget


def botao(titulo, acao, classe="secondary"):
    b = estilo(Gtk.Button(label=titulo), classe)
    b.connect("clicked", lambda _: acao())
    return b


class Grafico(Gtk.DrawingArea):
    """Um ponto por nível ativo. O eixo horizontal é fixo e usa os limiares de subida."""
    def __init__(self, painel):
        super().__init__()
        self.painel = painel
        self.arraste = None
        self.set_size_request(-1, 218)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK)
        self.connect("draw", self.desenhar)
        self.connect("button-press-event", self.pressionar)
        self.connect("motion-notify-event", self.mover)
        self.connect("button-release-event", self.soltar)
        self.get_accessible().set_name("Curva de ventilação. Use o seletor de ponto e a porcentagem para editar.")

    def xy(self, i, valor):
        return (58 + i * (self.get_allocated_width() - 88) / 10,
                29 + (100 - valor) * (self.get_allocated_height() - 69) / 100)

    def pressionar(self, _, ev):
        if ev.button == 1:
            for i, valor in enumerate(self.painel.valores[:11]):
                x, y = self.xy(i, valor)
                if (ev.x - x)**2 + (ev.y - y)**2 <= 14**2:
                    self.painel.ponto.set_active(i)
                    self.arraste = i
                    break
        return True

    def mover(self, _, ev):
        if self.arraste is not None:
            altura = max(1, self.get_allocated_height() - 69)
            self.painel.percentual.set_value(round(100 - (ev.y - 29) * 100 / altura))
        return True

    def soltar(self, *_):
        self.arraste = None
        return True

    def desenhar(self, _, cr):
        p = self.painel
        cor = "cpu" if p.canal == "CPU" else "gpu"

        def tinta(chave, opacidade=1):
            c = Gdk.RGBA()
            c.parse(p.tema[chave])
            cr.set_source_rgba(c.red, c.green, c.blue, opacidade)

        def legenda(x, y, valor, chave="ink2", tamanho=11):
            p.fonte(cr, tamanho)
            tinta(chave)
            cr.move_to(x - cr.text_extents(valor)[2] / 2, y)
            cr.show_text(valor)
            cr.new_path()

        def linha(valores):
            for i, valor in enumerate(valores[:11]):
                cr.line_to(*self.xy(i, valor))

        nivel = p.niveis[p.canal]
        if nivel is not None:
            x, y = self.xy(nivel, 100)
            tinta(cor, .13)
            cr.rectangle(x - 14, y, 28, self.xy(nivel, 0)[1] - y)
            cr.fill()
        cr.set_line_width(1)
        for v in (0, 25, 50, 75, 100):
            x, y = self.xy(0, v)
            tinta("line")
            cr.move_to(x, y)
            cr.line_to(*self.xy(10, v))
            cr.stroke()
            legenda(20, y + 4, f"{v}%", "ink3")
        limiares = OEM.LIMIARES[p.canal]
        for i in range(11):
            x, y = self.xy(i, 0)
            legenda(x, y + 28, f"{limiares[i-1]}°" if i else f"<{limiares[0]}°")
        cr.move_to(*self.xy(0, 0))
        linha(p.valores)
        cr.line_to(*self.xy(10, 0))
        cr.close_path()
        tinta(cor, .08)
        cr.fill()
        cr.set_line_width(1.5)
        cr.set_dash([4, 4])
        tinta("ink3")
        linha(OEM.PISO_OEM)
        cr.stroke()
        cr.set_dash([])
        cr.set_line_width(2.5)
        tinta(cor)
        linha(p.valores)
        cr.stroke()
        for i, valor in enumerate(p.valores[:11]):
            x, y = self.xy(i, valor)
            selecionado = i == p.ponto.get_active()
            if selecionado:
                tinta(cor, .22)
                cr.arc(x, y, 14, 0, 6.284)
                cr.fill()
            tinta(cor)
            cr.arc(x, y, 8 if selecionado else 6, 0, 6.284)
            cr.fill_preserve()
            tinta("raised")
            cr.set_line_width(2)
            cr.stroke()
            legenda(x, y - 14, f"{valor}%", "ink" if selecionado else "ink2")
        return False


class Painel(Gtk.Box):
    def __init__(self, janela, backend, tema, fonte):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.janela, self.backend, self.tema, self.fonte = janela, backend, tema, fonte
        self.estado = self.sessao = None
        self.ocupado = self.parando = self.sincronizando = False
        self.padrao = carregar(MODELO)
        self.salvas = deepcopy(self.padrao)
        self.curvas = deepcopy(self.salvas)
        self.canal = "CPU"
        self.niveis = dict.fromkeys(CANAIS)
        self.previa = {}
        self.nome = MODELO.stem
        self.connect("destroy", self.destruir)
        topo = adicionar(self, Gtk.Box(spacing=12))
        self.telemetria = {}
        for canal in CANAIS:
            caixa = adicionar(topo, estilo(Gtk.Box(spacing=12), "card"), True)
            titulo = texto("", "h3")
            titulo.set_markup(f'<span foreground="{tema[canal.lower()]}">●</span>  {canal}')
            adicionar(caixa, titulo)
            self.telemetria[canal] = adicionar(caixa, texto("—", "mono"))
            self.previa[canal] = adicionar(caixa, texto("—", "ink2"))
            self.previa[canal].set_tooltip_text(
                "Estimativa da curva do editor com a temperatura atual. O PWM vem do controlador.")
        self.editor = adicionar(self, estilo(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9), "card"))
        linha = adicionar(self.editor, Gtk.Box(spacing=12))
        adicionar(linha, texto("Curva", "h3"))
        abas = adicionar(linha, estilo(Gtk.Box(spacing=2), "tabs"))
        self.abas = {}
        grupo = None
        for canal in CANAIS:
            rb = Gtk.RadioButton.new_with_label_from_widget(grupo, canal)
            rb.set_mode(False)
            rb.connect("toggled", self.trocar, canal)
            grupo = rb
            self.abas[canal] = adicionar(abas, rb)
        adicionar(linha, texto("Arraste os pontos para cima ou para baixo", "muted"), True)
        adicionar(linha, texto("┄  Mínimo do firmware", "legend"))
        self.grafico = adicionar(self.editor, Grafico(self))
        linha = adicionar(self.editor, Gtk.Box(spacing=10))
        adicionar(linha, texto("Ponto", "ink2"))
        self.ponto = adicionar(linha, Gtk.ComboBoxText())
        for i in range(11):
            self.ponto.append_text(f"T{i}")
        self.ponto.set_active(1)
        self.ponto.connect("changed", lambda _: self.atualizar_ponto())
        self.percentual = adicionar(linha, Gtk.SpinButton.new_with_range(0, 100, 1))
        self.percentual.set_numeric(True)
        self.percentual.connect("value-changed", self.editar)
        adicionar(linha, texto("%", "ink2"))
        self.faixa = adicionar(linha, texto(""), True)
        self.restaurar = adicionar(linha, botao("Restaurar padrão", self.padrao_canal, "ghost"))
        self.desfazer = adicionar(linha, botao("Desfazer", self.reverter))
        linha = adicionar(self.editor, Gtk.Box(spacing=8))
        adicionar(linha, texto("Mínimo do canal", "ink2"))
        self.minimo = adicionar(linha, Gtk.SpinButton.new_with_range(0, 100, 1))
        self.minimo.set_numeric(True)
        self.minimo.get_accessible().set_name("Mínimo do canal em porcentagem")
        adicionar(linha, texto("%", "ink2"))
        self.elevar = adicionar(linha, botao("Elevar mínimo", self.elevar_minimo))
        adicionar(linha, texto("Eleva só os pontos abaixo do valor. Edição local."))
        adicionar(self.editor, Gtk.Separator())
        linha = adicionar(self.editor, Gtk.Box(spacing=8))
        self.arquivo = adicionar(linha, texto("", "ink2"), True)
        self.arquivo.set_max_width_chars(36)
        self.arquivo.set_ellipsize(3)
        adicionar(linha, botao("Abrir…", lambda: self.escolher(False), "ghost"))
        adicionar(linha, botao("Salvar curva…", lambda: self.escolher(True)))
        self.simular = adicionar(linha, botao("Simular", lambda: self.iniciar(False), "primary"))
        self.resultado = adicionar(self.editor, texto("Salvar e simular não alteram as ventoinhas."))
        self.resultado.set_line_wrap(True)
        self.resultado.set_max_width_chars(94)

        sessao = adicionar(self, estilo(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10), "card"))
        linha = adicionar(sessao, Gtk.Box(spacing=8))
        adicionar(linha, texto("Controle temporário", "h3"), True)
        self.verificar = adicionar(linha, botao("Verificar seletores", self.verificar_base))
        self.verificar.set_tooltip_text("Compara o modo atual com M4T1 sem ler a tabela nem gravar no controlador.")
        self.tempo = adicionar(linha, Gtk.ComboBoxText())
        for n in range(1, 6):
            self.tempo.append_text(f"{n} min")
        self.tempo.set_active(0)
        self.parar = adicionar(linha, botao("Voltar ao automático", self.voltar))
        self.aplicar = adicionar(linha, botao("Aplicar curva", lambda: self.iniciar(True), "primary"))
        self.aviso = adicionar(sessao, texto("", "ink2"))
        self.aviso.set_line_wrap(True)
        self.atualizar_ponto()
        self.atualizar(None, None)

    def destruir(self, *_):
        self.janela = None

    @property
    def valores(self):
        return self.curvas[self.canal]

    def trocar(self, botao, canal):
        if botao.get_active():
            self.canal = canal
            self.minimo.set_value(self.valores[0])
            self.grafico.arraste = None
            self.atualizar_ponto()

    def atualizar_ponto(self):
        i = self.ponto.get_active()
        baixo, alto = limites(self.valores, i)
        self.sincronizando = True
        try:
            self.percentual.set_range(baixo, alto)
            self.percentual.set_value(self.valores[i])
            self.percentual.set_sensitive(baixo < alto)
        finally:
            self.sincronizando = False
        t = OEM.LIMIARES[self.canal]
        faixa = f"Abaixo de {t[0]} °C" if not i else f"Subida a {t[i-1]} °C"
        self.faixa.set_text(f"{faixa}   ·   {baixo}–{alto}%" if baixo < alto else f"{faixa}   ·   fixo")
        self.atualizar_edicao()

    def atualizar_edicao(self):
        alterada = self.curvas != self.salvas
        self.desfazer.set_sensitive(alterada)
        self.restaurar.set_sensitive(self.valores != self.padrao[self.canal])
        self.arquivo.set_text(self.nome + ("  ·  alterações pendentes" if alterada else ""))
        self.mostrar_previa()

    def mostrar_previa(self):
        for canal, nivel in self.niveis.items():
            valor = "—" if nivel is None else f"T{nivel} · {self.curvas[canal][nivel]}%"
            self.previa[canal].set_text(f"Prévia {valor}")
        self.grafico.queue_draw()

    def elevar_minimo(self):
        piso = self.minimo.get_value_as_int()
        self.curvas[self.canal] = [max(piso, valor) for valor in self.valores]
        self.minimo.set_value(self.valores[0])
        self.atualizar_ponto()
        self.resultado.set_text(f"Mínimo no editor · {self.canal} {self.valores[0]}%")

    def editar(self, campo):
        if not self.sincronizando:
            self.valores[self.ponto.get_active()] = campo.get_value_as_int()
            if self.ponto.get_active() == 0:
                self.minimo.set_value(self.valores[0])
            self.atualizar_edicao()
            self.resultado.set_text("Edição local. Salve as duas curvas ou simule os valores.")

    def padrao_canal(self):
        self.curvas[self.canal] = self.padrao[self.canal].copy()
        self.minimo.set_value(self.valores[0])
        self.atualizar_ponto()
        self.resultado.set_text(f"Curva padrão da {self.canal} carregada no editor.")

    def reverter(self):
        self.curvas = deepcopy(self.salvas)
        self.minimo.set_value(self.valores[0])
        self.atualizar_ponto()
        self.resultado.set_text("Edições desfeitas nos dois canais.")

    def escolher(self, gravar):
        dialogo = Gtk.FileChooserNative.new("Salvar curvas" if gravar else "Abrir curvas", self.janela,
            Gtk.FileChooserAction.SAVE if gravar else Gtk.FileChooserAction.OPEN,
            "Salvar" if gravar else "Abrir", "Cancelar")
        filtro = Gtk.FileFilter()
        filtro.set_name("Curvas M4T1 · JSON")
        filtro.add_pattern("*.json")
        dialogo.add_filter(filtro)
        if gravar:
            dialogo.set_current_name("minhas-curvas.json")
        try:
            if dialogo.run() != Gtk.ResponseType.ACCEPT:
                return
            caminho = dialogo.get_filename()
            if not caminho:
                raise ValueError("Escolha um arquivo local.")
            caminho = Path(caminho)
            if gravar:
                salvar(caminho, self.curvas)
            else:
                novas = carregar(caminho)
                if self.curvas != self.salvas and not self.confirmar("Descartar edições?", "Abrir substituirá as duas curvas do editor.", "Abrir"):
                    return
                self.curvas = novas
            self.salvas = deepcopy(self.curvas)
            self.minimo.set_value(self.valores[0])
            self.nome = caminho.stem
            self.atualizar_ponto()
            self.resultado.set_text("Curvas salvas." if gravar else "Curvas abertas apenas no editor.")
        except (OSError, ValueError) as exc:
            self.resultado.set_text(str(exc))
        finally:
            dialogo.destroy()

    def confirmar(self, titulo, mensagem, acao):
        d = Gtk.MessageDialog(transient_for=self.janela, modal=True, text=titulo,
                              message_type=Gtk.MessageType.QUESTION)
        d.format_secondary_text(mensagem)
        d.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        d.add_button(acao, Gtk.ResponseType.ACCEPT)
        d.set_default_response(Gtk.ResponseType.CANCEL)
        try:
            return d.run() == Gtk.ResponseType.ACCEPT
        finally:
            d.destroy()

    def atualizar(self, estado, sessao):
        self.estado, self.sessao = estado, sessao
        for n, canal in enumerate(CANAIS, 1):
            valor = "—" if not estado else f"{estado['temp_'+canal.lower()]} °C    ·    PWM {estado[f'fan{n}_pct']}%"
            self.telemetria[canal].set_text(valor)
            temperatura = estado.get("temp_" + canal.lower()) if estado else None
            self.niveis[canal] = nivel_previsto(canal, temperatura, self.niveis[canal])
        self.mostrar_previa()
        self.botoes()

    def botoes(self):
        motivo = bloqueio(self.estado, self.sessao)
        self.aviso.set_text(motivo or "Modo personalizado. A base será verificada antes da aplicação.")
        self.aplicar.set_sensitive(not motivo and not self.ocupado and not self.parando)
        self.verificar.set_sensitive(bool(self.sessao and self.sessao["phase"] == "idle"
                                         and not self.ocupado and not self.parando))
        ativa = self.sessao and self.sessao["phase"] == "active"
        pode_parar = ativa and 0 < int(self.sessao["checks"]) < int(self.sessao["total"])
        self.parar.set_sensitive(bool(pode_parar and not self.parando))
        self.editor.set_sensitive(not self.ocupado)
        self.tempo.set_sensitive(not self.ocupado)

    def iniciar(self, aplicar):
        if self.ocupado or (aplicar and not self.aplicar.get_sensitive()):
            return
        minutos = self.tempo.get_active() + 1
        curvas = deepcopy(self.curvas)
        if aplicar and not self.confirmar(f"Aplicar as duas curvas por {minutos} min?",
                "Ensaio supervisionado com a fonte conectada. Mantenha o notebook em repouso e não suspenda. "
                "O módulo inicia o retorno ao firmware ao fim do prazo. A escrita exige autorização.", "Aplicar"):
            return
        self.operar(lambda: testar(curvas, minutos, self.backend if aplicar else None), False)

    def voltar(self):
        if self.parar.get_sensitive():
            tentativa = self.sessao["attempt"]
            self.operar(lambda: encerrar(tentativa), True)

    def verificar_base(self):
        if self.verificar.get_sensitive():
            self.operar(lambda: executar("perfil", "diagnostico", "--seletores").strip(),
                        False, "Lendo os seletores do controlador…")

    def operar(self, tarefa, parar, mensagem=None):
        if parar:
            self.parando = True
        else:
            self.ocupado = True
        self.resultado.set_text(mensagem or ("Solicitando retorno…" if parar else "Validando as curvas…"))
        self.botoes()

        def fim(mensagem):
            if self.janela:
                if parar:
                    self.parando = False
                else:
                    self.ocupado = False
                self.resultado.set_text(mensagem)
                self.botoes()
            return False

        def trabalho():
            try:
                mensagem = tarefa()
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                mensagem = str(exc)
            GLib.idle_add(fim, mensagem)

        threading.Thread(target=trabalho, daemon=True).start()
