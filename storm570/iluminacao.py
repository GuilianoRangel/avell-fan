# SPDX-License-Identifier: GPL-3.0-or-later
"""Controles GTK 3 do STORM. Só a CLI instalada acessa o hardware via polkit."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import threading

from gi.repository import Gdk, GLib, Gtk

CLI = "/usr/bin/avell-luz"
WASD = ("w", "a", "s", "d", "cima", "baixo", "esquerda", "direita")
EFEITOS = ("raindrop", "breathing", "single", "impact")
VELOCIDADES = (10, 7, 5, 3, 1)  # níveis GX 0–4 no perfil JSON
PADROES_PARTIDA = (
    ("Teclado · WASD e setas em vermelho", ("teclado", "gaming", "--cor", "ff0000")),
    ("Teclado · WASD e setas em azul", ("teclado", "gaming", "--cor", "0000ff")),
    ("Barra · Raindrop azul", ("barra", "raindrop")),
    ("Barra · Breathing azul", ("barra", "breathing")),
)
PADRAO = {
    "teclado": {"background": "ffffff", "brightness": 20, "keys": {}},
    "barra": {"efeito": "raindrop", "paleta": ["0000ff"], "brilho": 75,
              "velocidade": 3, "direcao": 0},
}

# Posições físicas, independentes da ordem dos LEDs no EC. Unidade = meia tecla.
FILEIRAS = (
    ("esc", *(f"f{i}" for i in range(1, 13)), "camera", "prtsc", "del", "home", "pgup", "pgdn", "end"),
    ("aspas", *"1234567890", "hifen", "igual", "backspace", "numlock",
     "num_dividir", "num_multiplicar", "num_subtrair"),
    ("tab", *"qwertyuiop", "agudo", "abre_colchete", "enter", "num7", "num8", "num9", "num_somar"),
    ("capslock", *"asdfghjklç", "til", "fecha_colchete", None, "num4", "num5", "num6"),
    ("shift_esquerdo", "barra_invertida", *"zxcvbnm", "virgula", "ponto", "ponto_virgula",
     "shift_direito", "num1", "num2", "num3", "num_enter"),
    ("ctrl_esquerdo", "fn", "windows", "alt_esquerdo", "espaco", "altgr", "menu",
     None, "cima", None, "num0", "num_decimal"),
    (None, "esquerda", "baixo", "direita"),
)
LARGURAS = {"backspace": 6, "tab": 4, "capslock": 4, "enter": 4, "shift_esquerdo": 3,
            "shift_direito": 7, "ctrl_esquerdo": 3, "espaco": 11, "altgr": 3, "menu": 3, "num0": 4}
ROTULOS = {
    "esc": "Esc", "camera": "Câm", "prtsc": "PrtSc", "del": "Del", "home": "Home",
    "pgup": "PgUp", "pgdn": "PgDn", "end": "End", "aspas": "'",
    "hifen": "−", "igual": "=", "backspace": "⌫", "numlock": "Num",
    "num_dividir": "/", "num_multiplicar": "*", "num_subtrair": "−", "num_somar": "+",
    "tab": "Tab", "agudo": "´", "abre_colchete": "[", "enter": "Enter", "capslock": "Fixa",
    "til": "~", "fecha_colchete": "]", "shift_esquerdo": "Shift", "shift_direito": "Shift",
    "barra_invertida": "\\", "virgula": ",", "ponto": ".", "ponto_virgula": ";",
    "num_enter": "↵", "ctrl_esquerdo": "Ctrl", "fn": "Fn", "windows": "Win",
    "alt_esquerdo": "Alt", "espaco": "Espaço", "altgr": "AltGr", "menu": "Menu",
    "num_decimal": ",", "esquerda": "←", "cima": "↑", "baixo": "↓", "direita": "→",
}


def layout():
    for y, fila in enumerate(FILEIRAS):
        x = 0
        for nome in fila:
            if nome is None:
                x += {3: 4, 5: 2, 6: 26}[y]
                continue
            largura = LARGURAS.get(nome, 2)
            altura = 2 if nome in ("enter", "num_somar", "num_enter") else 1
            yield nome, ROTULOS.get(nome, nome.removeprefix("num").upper()), x, y, largura, altura
            x += largura


def executar(*args):
    proc = subprocess.run([CLI, *args], capture_output=True, text=True, timeout=90)
    if proc.returncode:
        raise ValueError(proc.stderr.strip() or "O Avell Luz recusou a operação.")


def ler_sessao():
    # Exportação privada do último estado aplicado. Não envia relatórios HID.
    estados = {}
    with TemporaryDirectory() as pasta:
        arquivo = Path(pasta) / "sessao.json"
        for nome in PADRAO:
            try:
                executar("perfil-luz", "salvar", str(arquivo), "--dispositivo", nome)
            except ValueError as exc:
                if "Configuração ausente." in str(exc):
                    continue  # primeiro uso deste dispositivo no boot
                raise
            estados[nome] = json.loads(arquivo.read_text(encoding="utf-8"))["dispositivos"][nome]
    return estados


def aplicar(estados):
    # Enviar somente o dispositivo editado evita reiniciar a animação da barra.
    with TemporaryDirectory() as pasta:
        arquivo = Path(pasta) / "edicao.json"
        arquivo.write_text(json.dumps({"versao": 1, "dispositivos": estados}), encoding="utf-8")
        executar("perfil-luz", "aplicar", str(arquivo))


def pintar(estado, grupo, selecao, cor):
    if grupo == "virtual":
        if not selecao:
            raise ValueError("Selecione pelo menos uma tecla.")
        estado["keys"].update(dict.fromkeys(selecao, cor))
    else:
        estado.update(background=cor if grupo == "todas" else "000000",
                      keys={} if grupo == "todas" else dict.fromkeys(WASD, cor))
        estado.pop("marks", None)
        estado.pop("pattern", None)


def grupo_atual(teclado):
    if teclado.get("pattern") or teclado.get("marks"):
        return "virtual"
    if not teclado["keys"]:
        return "todas"
    if (teclado["background"] == "000000" and set(teclado["keys"]) == set(WASD)
            and len(set(teclado["keys"].values())) == 1):
        return "wasd"
    return "virtual"


CSS = """
.luz scale trough { min-height: 5px; background: @line_strong; border: none; }
.luz scale highlight { background: @orange; min-height: 5px; border: none; }
.luz scale slider { background: @ink; border: 2px solid @raised; min-height: 14px;
  min-width: 14px; box-shadow: none; }
.luz scale { padding: 6px 8px; min-height: 22px; }
.luz .segmented button { min-height: 30px; padding: 5px 12px; }
.luz .segmented button .seg-title { font-size: 13px; }
.luz .overline { color: @ink2; }
.luz .h3 { font-size: 16px; }
.luz button.secondary, .luz button.ghost { min-height: 36px; }
.luz button.color { min-height: 32px; }
.luz button.tecla { background: @sunken; color: @ink; border: 1px solid @line_strong;
  border-radius: 6px; padding: 0 0 3px; font-size: 11px; font-weight: 500;
  min-width: 0; min-height: 28px; text-shadow: none; }
.luz button.tecla:hover { border-color: @ink2; }
.luz button.tecla:checked { border: 2px solid @orange; background: @accent_soft;
  color: @accent; padding-bottom: 1px; }
.luz button.ferramenta { min-height: 24px; padding: 0 8px; font-size: 12px; }
.luz .erro-luz { color: @danger; }
"""


def adicionar(caixa, widget, expandir=False):
    caixa.pack_start(widget, expandir, expandir, 0)
    return widget


def coluna(espaco):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=espaco)


def classe(widget, *nomes):
    for nome in nomes:
        widget.get_style_context().add_class(nome)
    return widget


def texto(valor, *classes):
    return classe(Gtk.Label(label=valor, xalign=0), *classes)


def botao(titulo, acao, *classes):
    b = classe(Gtk.Button(label=titulo, valign=Gtk.Align.CENTER), *classes)
    b.connect("clicked", lambda _: acao())
    return b


def segmentos(opcoes, acao):
    caixa = classe(Gtk.Box(spacing=4, homogeneous=True), "segmented")
    grupo, itens = None, {}
    for nome, titulo in opcoes:
        rb = Gtk.RadioButton.new_from_widget(grupo)
        rb.set_mode(False)
        rb.add(classe(Gtk.Label(label=titulo), "seg-title"))
        rb.connect("toggled", lambda b, n=nome: b.get_active() and acao(n))
        grupo = grupo or rb
        itens[nome] = adicionar(caixa, rb, True)
    return caixa, itens


class Iluminacao(Gtk.Box):
    def __init__(self, janela, cores):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.janela = janela
        self.cores = cores
        self.ocupado = self.sincronizando = False
        self.pendentes = set()
        self.temporizador = None
        self.confirmados = None
        self.estados = deepcopy(PADRAO)
        self.chaves, self.escalas, self.paletas, self.personalizadas = {}, {}, {}, {}
        self.teclas, self.estilos, self.anteriores = {}, {}, {}
        self.grupo = "todas"
        classe(self, "luz")
        self.controles = adicionar(self, coluna(16))
        self.criar_teclado()
        self.criar_barra()
        self.criar_perfis()
        linha = adicionar(self, Gtk.Box(spacing=8))
        self.mensagem = adicionar(linha, texto("", "muted"), True)
        self.mensagem.set_line_wrap(True)
        self.reler = adicionar(linha, botao("Atualizar", self.carregar, "ghost", "ferramenta"))
        self.reler.set_tooltip_text("Reler as cores salvas pelo Avell Luz nesta sessão")
        self.controles.set_sensitive(False)
        self.connect("map", lambda *_: self.carregar())
        self.connect("destroy", self.encerrar)

    def cartao(self, nome, titulo):
        caixa = adicionar(self.controles, classe(coluna(14), "card"))
        topo = adicionar(caixa, Gtk.Box(spacing=12))
        adicionar(topo, texto(titulo, "h3"), True)
        if nome == "teclado":
            self.dica = adicionar(topo, texto("", "muted"))
        chave = adicionar(topo, Gtk.Switch(valign=Gtk.Align.CENTER))
        chave.set_tooltip_text("Apagar ou restaurar " + titulo.lower())
        chave.connect("notify::active", self.ligar, nome)
        self.chaves[nome] = chave
        return caixa

    def paleta(self, nome):
        caixa = coluna(9)
        adicionar(caixa, texto("COR", "overline"))
        linha = adicionar(caixa, Gtk.Box(spacing=10))
        self.paletas[nome] = {}
        for codigo, titulo in self.cores:
            cor = {"Azul": "0000ff", "Verde": "00ff00"}.get(titulo, codigo[1:])
            b = classe(Gtk.ToggleButton(valign=Gtk.Align.CENTER), "swatch")
            b.set_tooltip_text(titulo)
            b.get_accessible().set_name(titulo)
            prov = Gtk.CssProvider()
            prov.load_from_data(f"button.swatch {{ background: #{cor}; }}".encode())
            b.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
            b.connect("clicked", lambda _, c=cor: self.colorir(nome, c))
            self.paletas[nome][cor] = adicionar(linha, b)
        outra = adicionar(linha, classe(Gtk.ColorButton(use_alpha=False), "secondary"))
        outra.set_title("Cor do teclado" if nome == "teclado" else "Cor da barra")
        outra.connect("color-set", self.cor_personalizada, nome)
        self.personalizadas[nome] = outra
        adicionar(linha, texto("Outra cor", "muted"))
        return caixa

    def escala(self, nome, campo, titulo, maximo):
        caixa = coluna(5)
        linha = adicionar(caixa, Gtk.Box(spacing=10))
        adicionar(linha, texto(titulo, "overline"), True)
        numero = adicionar(linha, texto("", "mono"))
        escala = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, maximo, 1)
        escala.set_draw_value(False)
        escala.get_accessible().set_name(titulo)
        escala.connect("value-changed", self.ajustar, nome, campo)
        self.escalas[campo] = (escala, numero)
        adicionar(caixa, escala, True)
        return caixa

    def criar_teclado(self):
        card = self.cartao("teclado", "Teclado RGB")
        seg, self.grupos = segmentos([("todas", "Teclado inteiro"), ("wasd", "WASD e setas"),
                                      ("virtual", "Teclado virtual · ABNT2")], self.mudar_grupo)
        adicionar(card, seg)
        self.virtual = adicionar(card, coluna(8))
        grade = adicionar(self.virtual, Gtk.Grid(column_homogeneous=True, row_homogeneous=True,
                                                row_spacing=4, column_spacing=4))
        for nome, titulo, x, y, largura, altura in layout():
            tecla = classe(Gtk.ToggleButton(label=titulo), "tecla")
            tecla.get_accessible().set_name(nome.replace("_", " "))
            tecla.connect("toggled", self.indicar_selecao)
            prov = Gtk.CssProvider()
            tecla.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
            self.teclas[nome], self.estilos[nome] = tecla, prov
            grade.attach(tecla, x, y, largura, altura)
        linha = adicionar(self.virtual, Gtk.Box(spacing=6))
        self.contagem = adicionar(linha, texto("", "ink2"), True)
        self.limpar = adicionar(linha, botao("Limpar seleção", self.limpar_selecao, "ghost", "ferramenta"))
        self.apagar = adicionar(linha, botao("Apagar selecionadas", lambda: self.colorir("teclado", "000000"),
                                            "secondary", "ferramenta"))
        self.virtual.show_all()
        self.virtual.set_no_show_all(True)
        self.virtual.hide()
        linha = adicionar(card, Gtk.Box(spacing=36))
        self.cores_teclado = adicionar(linha, self.paleta("teclado"))
        adicionar(linha, self.escala("teclado", "brightness", "BRILHO", 50), True)

    def criar_barra(self):
        card = self.cartao("barra", "Barra de luz")
        seg, self.efeitos = segmentos([(n, n.capitalize()) for n in EFEITOS], self.efeito)
        adicionar(card, seg)
        linha = adicionar(card, Gtk.Box(spacing=36))
        adicionar(linha, self.paleta("barra"))
        controles = adicionar(linha, coluna(10), True)
        adicionar(controles, self.escala("barra", "brilho", "BRILHO", 100))
        self.velocidade = adicionar(controles, self.escala("barra", "velocidade", "VELOCIDADE", 4))

    def criar_perfis(self):
        linha = self.perfis = adicionar(self.controles, classe(Gtk.Box(spacing=10), "card"))
        adicionar(linha, texto("Perfis de iluminação", "h3"), True)
        self.destino = adicionar(linha, Gtk.ComboBoxText(valign=Gtk.Align.CENTER))
        for nome, titulo in (("ambos", "Teclado e barra"), ("teclado", "Teclado"), ("barra", "Barra")):
            self.destino.append(nome, titulo)
        self.destino.set_active(0)
        adicionar(linha, botao("Ao ligar…", self.partida, "ghost"))
        adicionar(linha, botao("Abrir perfil…", lambda: self.arquivo(False), "secondary"))
        adicionar(linha, botao("Salvar perfil…", lambda: self.arquivo(True), "primary"))

    def selecionar_cor(self, nome, cor):
        # Gtk.ToggleButton.set_active também emite clicked.
        anterior = self.sincronizando
        self.sincronizando = True
        try:
            for codigo, b in self.paletas[nome].items():
                b.set_active(codigo == cor)
            rgba = Gdk.RGBA()
            rgba.parse("#" + (cor or "000000"))
            self.personalizadas[nome].set_rgba(rgba)
        finally:
            self.sincronizando = anterior

    def selecao(self):
        return [n for n, b in self.teclas.items() if b.get_active()]

    def limpar_selecao(self):
        for nome in self.selecao():
            self.teclas[nome].set_active(False)
        self.indicar_selecao()

    def indicar_selecao(self, *_):
        if self.grupo != "virtual":
            self.cores_teclado.set_sensitive(True)
            return
        selecionadas = self.selecao()
        total = len(selecionadas)
        self.limpar.set_sensitive(bool(total))
        self.apagar.set_sensitive(bool(total))
        self.cores_teclado.set_sensitive(bool(total))
        resumo = "1 tecla selecionada" if total == 1 else f"{total} teclas selecionadas"
        self.contagem.set_text(resumo + " · Escolha uma cor abaixo" if total else
                               "Selecione uma ou mais teclas e escolha uma cor.")
        cores = {self.anteriores.get(n) for n in selecionadas}
        self.selecionar_cor("teclado", cores.pop() if len(cores) == 1 else None)

    def mudar_grupo(self, grupo):
        self.grupo = grupo
        self.virtual.set_visible(grupo == "virtual")
        self.dica.set_text({"todas": "Escolha uma cor para todas as teclas",
                            "wasd": "Ao escolher uma cor, as demais teclas serão apagadas",
                            "virtual": "Apenas as teclas selecionadas mudam de cor"}[grupo])
        self.limpar_selecao()
        t = self.estados["teclado"]
        if grupo != "virtual":
            cor = t["background"] if grupo == "todas" else t["keys"].get("w")
            self.selecionar_cor("teclado", cor if grupo == grupo_atual(t) else None)

    def exibir(self, redefinir=False):
        self.sincronizando = True
        try:
            t, b = self.estados["teclado"], self.estados["barra"]
            for nome, estado in self.estados.items():
                self.chaves[nome].set_active(not estado.get("apagado", False))
            if redefinir:
                self.grupos[grupo_atual(t)].set_active(True)
                self.mudar_grupo(grupo_atual(t))
            # Padrões de diagnóstico podem alterar o fundo por linha ou coluna.
            fundo = None if t.get("pattern") or t.get("marks") else t["background"]
            for nome, tecla in self.teclas.items():
                cor = t["keys"].get(nome, fundo)
                if nome in self.anteriores and self.anteriores[nome] == cor:
                    continue
                self.anteriores[nome] = cor
                descricao = f"#{cor.upper()}" if cor else "Padrão de diagnóstico"
                tecla.set_tooltip_text(f"{nome.replace('_', ' ')} · {descricao}")
                sombra = "none" if cor in (None, "000000") else f"inset 0 -4px #{cor}"
                self.estilos[nome].load_from_data(f"button.tecla {{box-shadow: {sombra};}}".encode())
            self.efeitos[b["efeito"]].set_active(True)
            self.velocidade.set_sensitive(b["efeito"] != "single")
            self.selecionar_cor("barra", b["paleta"][0])
            velocidade = min(range(5), key=lambda i: abs(VELOCIDADES[i] - b["velocidade"]))
            for campo, valor, unidade in (("brightness", t["brightness"], " / 50"),
                                           ("brilho", b["brilho"], "%"), ("velocidade", velocidade, " / 4")):
                escala, numero = self.escalas[campo]
                escala.set_value(valor)
                numero.set_text(f"{valor}{unidade}")
        finally:
            self.sincronizando = False

    def cor_personalizada(self, botao, nome):
        c = botao.get_rgba()
        self.colorir(nome, "".join(f"{round(v * 255):02x}" for v in (c.red, c.green, c.blue)))

    def colorir(self, nome, cor):
        if self.sincronizando:
            return
        estado = self.estados[nome]
        if nome == "teclado":
            pintar(estado, self.grupo, self.selecao(), cor)
            if self.grupo == "virtual":
                self.limpar_selecao()
        else:
            estado["paleta"] = [cor] * len(estado["paleta"])
        self.selecionar_cor(nome, cor)
        self.agendar(nome)

    def efeito(self, nome):
        if not self.sincronizando:
            barra = self.estados["barra"]
            barra["efeito"] = nome
            barra["paleta"] = [barra["paleta"][0]] * (9 if nome in ("breathing", "impact") else 1)
            self.agendar("barra")

    def ajustar(self, escala, nome, campo):
        if not self.sincronizando:
            valor = round(escala.get_value())
            self.estados[nome][campo] = VELOCIDADES[valor] if campo == "velocidade" else valor
            self.agendar(nome)

    def ligar(self, chave, _, nome):
        if not self.sincronizando:
            self.agendar(nome, chave.get_active())

    def agendar(self, nome, ligada=True):
        self.estados[nome]["apagado"] = not ligada
        self.exibir()
        self.pendentes.add(nome)
        self.reler.set_sensitive(False)
        self.perfis.set_sensitive(False)
        if self.temporizador:
            GLib.source_remove(self.temporizador)
        # Agrupa o arraste de controles antes de acessar o USB.
        self.temporizador = GLib.timeout_add(220, self.enviar)

    def enviar(self):
        self.temporizador = None
        lote = {nome: deepcopy(self.estados[nome]) for nome in self.pendentes}
        self.pendentes.clear()
        self.perfis.set_sensitive(True)

        def enviado(_):
            self.confirmados.update(lote)
            self.avisar("Iluminação aplicada à sessão.")

        self.operar(lambda: aplicar(lote), enviado)
        return False

    def avisar(self, mensagem, erro=False):
        ctx = self.mensagem.get_style_context()
        (ctx.add_class if erro else ctx.remove_class)("erro-luz")
        self.mensagem.set_text(mensagem)

    def operar(self, trabalho, sucesso):
        self.ocupado = True
        self.controles.set_sensitive(False)
        self.reler.set_sensitive(False)
        self.avisar("Aguarde…")

        def terminar(resultado, erro):
            if not self.janela:
                return False
            self.ocupado = False
            self.reler.set_sensitive(True)
            if erro:
                self.estados = deepcopy({**PADRAO, **(self.confirmados or {})})
                self.exibir(True)
                self.avisar(erro, True)
            else:
                sucesso(resultado)
            self.controles.set_sensitive(self.confirmados is not None)
            return False

        def tarefa():
            try:
                resultado = trabalho()
            except (OSError, ValueError, subprocess.TimeoutExpired, KeyError, TypeError) as exc:
                GLib.idle_add(terminar, None, str(exc))
            else:
                GLib.idle_add(terminar, resultado, None)

        threading.Thread(target=tarefa, daemon=True).start()

    def encerrar(self, *_):
        if self.temporizador:
            GLib.source_remove(self.temporizador)
        self.janela = None

    def recebido(self, estados):
        self.confirmados = estados
        self.estados = deepcopy({**PADRAO, **estados})
        self.exibir(True)
        ausentes = [n for n in PADRAO if n not in estados]
        self.avisar("Sem estado salvo nesta sessão para " + " e ".join(ausentes) +
                    ". Os valores sugeridos só serão enviados ao editar." if ausentes else
                    "Alterações de cor e brilho são aplicadas à sessão.")

    def carregar(self):
        if not self.ocupado and not self.pendentes:
            self.operar(ler_sessao, self.recebido)

    def arquivo(self, salvar):
        titulo = "Salvar perfil" if salvar else "Abrir e aplicar perfil"
        acao = Gtk.FileChooserAction.SAVE if salvar else Gtk.FileChooserAction.OPEN
        dialogo = Gtk.FileChooserNative.new(titulo, self.janela, acao, "Salvar" if salvar else "Aplicar", "Cancelar")
        filtro = Gtk.FileFilter()
        filtro.set_name("Perfis JSON")
        filtro.add_pattern("*.json")
        dialogo.add_filter(filtro)
        if salvar:
            dialogo.set_do_overwrite_confirmation(True)
            dialogo.set_current_name("iluminacao.json")
        try:
            if dialogo.run() == Gtk.ResponseType.ACCEPT:
                caminho = dialogo.get_filename()
                if caminho:
                    self.perfil(salvar, caminho)
                else:
                    self.avisar("Escolha um arquivo local.", True)
        finally:
            dialogo.destroy()

    def perfil(self, salvar, caminho):
        destino = self.destino.get_active_id()
        args = ["perfil-luz", "salvar" if salvar else "aplicar", caminho]
        if destino != "ambos":
            args.extend(["--dispositivo", destino])
        if salvar:
            self.operar(lambda: executar(*args), lambda _: self.avisar("Perfil salvo."))
        else:
            def aplicar_perfil():
                executar(*args)
                return ler_sessao()
            self.operar(aplicar_perfil, self.recebido)

    def partida(self):
        janela = Gtk.Dialog(title="Iluminação ao ligar", transient_for=self.janela, modal=True)
        janela.add_button("Cancelar", Gtk.ResponseType.CANCEL)
        janela.add_button("Gravar no controlador", Gtk.ResponseType.ACCEPT)
        caixa = janela.get_content_area()
        caixa.set_spacing(14)
        caixa.set_border_width(20)
        adicionar(caixa, texto("Escolha um padrão permanente para um dispositivo."))
        opcoes = Gtk.ComboBoxText()
        for titulo, _ in PADROES_PARTIDA:
            opcoes.append_text(titulo)
        adicionar(caixa, opcoes)
        janela.set_response_sensitive(Gtk.ResponseType.ACCEPT, False)
        opcoes.connect("changed", lambda c: janela.set_response_sensitive(Gtk.ResponseType.ACCEPT,
                                                                          c.get_active() >= 0))
        adicionar(caixa, texto("Substitui o padrão de partida e exige autorização administrativa."))
        janela.show_all()
        try:
            if janela.run() != Gtk.ResponseType.ACCEPT:
                return
            indice = opcoes.get_active()
            if not 0 <= indice < len(PADROES_PARTIDA):
                return
            _, args = PADROES_PARTIDA[indice]
            self.operar(lambda: executar("welcome", "salvar-usb", *args, "--aplicar"),
                        lambda _: self.avisar("Padrão de partida enviado ao controlador."))
        finally:
            janela.destroy()
