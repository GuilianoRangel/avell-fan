#!/usr/bin/python3 -I
"""Interface de iluminação de sessão do STORM 570 TI."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk

CLI = "/usr/bin/avell-luz"
EXEMPLO = "/usr/share/avell-luz/perfis/wasd-vermelho-raindrop.json"


def lista(*opcoes):
    return Gtk.DropDown.new_from_strings(opcoes)


def cor(inicial):
    rgba = Gdk.RGBA()
    rgba.parse(inicial)
    controle = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False))
    controle.set_rgba(rgba)
    return controle


def rgb(controle):
    valor = controle.get_rgba()
    return "".join(f"{round(c * 255):02x}" for c in (valor.red, valor.green, valor.blue))


def escala(maximo, inicial):
    widget = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, maximo, 1)
    widget.set_value(inicial)
    widget.set_draw_value(True)
    widget.set_digits(0)
    widget.set_size_request(190, -1)
    return widget


def linha(painel, titulo, controle):
    caixa = Gtk.Box(spacing=16)
    caixa.append(Gtk.Label(label=titulo, xalign=0, hexpand=True))
    caixa.append(controle)
    painel.append(caixa)


def botao(painel, titulo, acao, principal=False):
    widget = Gtk.Button(label=titulo)
    if principal:
        widget.add_css_class("suggested-action")
    widget.connect("clicked", lambda _: acao())
    painel.append(widget)
    return widget


class Janela(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Avell Luz", default_width=570, default_height=470)
        self.abas = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        menu = Gtk.StackSwitcher(stack=self.abas, halign=Gtk.Align.CENTER)
        cabecalho = Gtk.HeaderBar()
        cabecalho.set_title_widget(menu)
        self.set_titlebar(cabecalho)
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                        margin_top=22, margin_bottom=18, margin_start=24, margin_end=24)
        caixa.append(self.abas)
        self.set_child(caixa)
        self.estado = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.estado.add_css_class("dim-label")
        caixa.append(self.estado)

        teclado = self.painel("Teclado")
        self.grupo = lista("Teclado inteiro", "WASD e quatro setas", "Teclas por nome")
        self.nomes = Gtk.Entry(placeholder_text="Ex.: w a s d cima baixo esquerda direita")
        linha(teclado, "Aplicar em", self.grupo)
        teclado.append(self.nomes)
        self.nomes.set_visible(False)
        self.grupo.connect("notify::selected", lambda *_: self.nomes.set_visible(self.grupo.get_selected() == 2))
        self.cor_teclado = cor("#ff0000")
        self.brilho_teclado = escala(50, 20)
        linha(teclado, "Cor", self.cor_teclado)
        linha(teclado, "Brilho (0–50)", self.brilho_teclado)
        self.aviso_fundo = Gtk.Label(label="As demais teclas ficarão apagadas.", xalign=0)
        teclado.append(self.aviso_fundo)
        self.aviso_fundo.set_visible(False)
        self.grupo.connect("notify::selected", lambda *_: self.aviso_fundo.set_visible(self.grupo.get_selected() != 0))
        self.acoes(teclado, "teclado", self.aplicar_teclado)

        barra = self.painel("Barra")
        self.efeito = lista("Raindrop", "Breathing", "Single", "Impact")
        self.cor_barra = cor("#0000ff")
        self.brilho_barra = escala(100, 75)
        self.velocidade = escala(4, 3)
        linha(barra, "Efeito", self.efeito)
        linha(barra, "Cor", self.cor_barra)
        linha(barra, "Brilho (%)", self.brilho_barra)
        linha(barra, "Velocidade (0–4)", self.velocidade)
        self.acoes(barra, "barra", self.aplicar_barra)

        perfis = self.painel("Perfis")
        self.destino = lista("Teclado e barra", "Teclado", "Barra")
        linha(perfis, "Dispositivos", self.destino)
        botao(perfis, "Abrir e aplicar perfil…", lambda: self.escolher_perfil(False), True)
        botao(perfis, "Salvar configuração atual…", lambda: self.escolher_perfil(True))
        botao(perfis, "Aplicar exemplo · WASD vermelho e Raindrop azul",
              lambda: self.perfil(False, EXEMPLO))

        partida = self.painel("Partida")
        partida.append(Gtk.Label(label="Grava no controlador o efeito usado ao ligar. Requer autenticação administrativa.",
                                 xalign=0, wrap=True))
        self.gaming = lista("Gaming vermelho", "Gaming azul")
        self.welcome_barra = lista("Raindrop azul", "Breathing azul")
        linha(partida, "Teclado", self.gaming)
        botao(partida, "Gravar partida do teclado", lambda: self.executar(
            "welcome", "salvar-usb", "teclado", "gaming", "--cor",
            ("ff0000", "0000ff")[self.gaming.get_selected()], "--aplicar"))
        linha(partida, "Barra", self.welcome_barra)
        botao(partida, "Gravar partida da barra", lambda: self.executar(
            "welcome", "salvar-usb", "barra", ("raindrop", "breathing")[self.welcome_barra.get_selected()], "--aplicar"))

    def painel(self, titulo):
        painel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, valign=Gtk.Align.START)
        self.abas.add_titled(painel, titulo, titulo)
        return painel

    def acoes(self, painel, dispositivo, aplicar):
        faixa = Gtk.Box(spacing=8, homogeneous=True)
        painel.append(faixa)
        botao(faixa, "Aplicar", aplicar, True)
        botao(faixa, "Apagar", lambda: self.executar(dispositivo, "apagar"))
        botao(faixa, "Restaurar", lambda: self.executar(dispositivo, "restaurar"))

    def aplicar_teclado(self):
        cor_rgb = rgb(self.cor_teclado)
        brilho = str(round(self.brilho_teclado.get_value()))
        grupo = self.grupo.get_selected()
        if grupo == 0:
            self.executar("rgb", cor_rgb, brilho)
            return
        nomes = ("w a s d cima baixo esquerda direita" if grupo == 1 else self.nomes.get_text()).split()
        if not nomes:
            self.estado.set_text("Informe pelo menos uma tecla.")
            return
        args = ["rgb", "000000", brilho, "--iniciar"]
        for nome in nomes:
            args.extend(["--tecla", nome, cor_rgb])
        self.executar(*args)

    def aplicar_barra(self):
        self.executar("barra", self.efeito.get_selected_item().get_string().lower(),
                      "--cor", rgb(self.cor_barra), "--brilho", str(round(self.brilho_barra.get_value())),
                      "--velocidade", str(round(self.velocidade.get_value())))

    def perfil(self, salvar, caminho):
        args = ["perfil-luz", "salvar" if salvar else "aplicar", caminho]
        if self.destino.get_selected():
            args.extend(["--dispositivo", self.destino.get_selected_item().get_string().lower()])
        self.executar(*args)

    def escolher_perfil(self, salvar):
        acao = Gtk.FileChooserAction.SAVE if salvar else Gtk.FileChooserAction.OPEN
        escolha = Gtk.FileChooserNative.new("Perfil de iluminação", self, acao, "Salvar" if salvar else "Abrir", "Cancelar")
        filtro = Gtk.FileFilter()
        filtro.set_name("Perfil JSON")
        filtro.add_pattern("*.json")
        escolha.add_filter(filtro)
        if salvar:
            escolha.set_current_name("meu-perfil.json")

        def resposta(dialogo, codigo):
            if codigo == Gtk.ResponseType.ACCEPT:
                caminho = dialogo.get_file().get_path()
                if caminho:
                    self.perfil(salvar, caminho)
                else:
                    self.estado.set_text("Escolha um arquivo local.")
            dialogo.destroy()
        escolha.connect("response", resposta)
        escolha.show()

    def executar(self, *args):
        self.estado.set_text("Aplicando operação…")
        self.abas.set_sensitive(False)
        def terminou(proc, resultado):
            try:
                _, saida, erro = proc.communicate_utf8_finish(resultado)
                self.estado.set_text((saida.strip() or "Operação concluída.") if proc.get_successful()
                                     else (erro.strip() or "Operação recusada."))
            except GLib.Error as exc:
                self.estado.set_text(exc.message)
            finally:
                self.abas.set_sensitive(True)
        try:
            proc = Gio.Subprocess.new([CLI, *args], Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE)
            proc.communicate_utf8_async(None, None, terminou)
        except GLib.Error as exc:
            self.estado.set_text(exc.message)
            self.abas.set_sensitive(True)


def ativar(app):
    janela = app.get_active_window() or Janela(app)
    janela.present()


if __name__ == "__main__":
    app = Gtk.Application(application_id="br.com.avellcommunity.Luz")
    app.connect("activate", ativar)
    raise SystemExit(app.run())
