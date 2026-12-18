"""Histórico local dos avisos do monitor de memória."""
from datetime import datetime
import sys
import json
import subprocess

APP_ID = 'br.local.Fluidez'
UNIT = 'fluidez-alerta-memoria.service'
TITLES = ('Memória sob pressão', 'Risco de encerramento de aplicativos', 'Pouca RAM disponível')


def history():
    out = subprocess.run(['/usr/bin/journalctl', '--user', '-u', UNIT, '-r', '-n', '50',
                          '--no-pager', '--quiet', '-o', 'json', '--output-fields=MESSAGE',
                          '--grep=^(' + '|'.join(TITLES) + ') '],
                         text=True, capture_output=True, timeout=5)
    if out.returncode and (out.returncode != 1 or out.stderr):
        raise RuntimeError('Não foi possível ler o diário da sessão.')
    for line in out.stdout.splitlines():
        item = json.loads(line)
        msg = item.get('MESSAGE')
        if not isinstance(msg, str):
            continue
        for title in TITLES:
            if msg.startswith(title + ' '):
                when = datetime.fromtimestamp(int(item['__REALTIME_TIMESTAMP']) / 1_000_000)
                yield when.strftime('%d/%m/%Y  %H:%M:%S'), title, msg[len(title) + 1:]
                break


def text():
    return '\n\n'.join(f'{stamp}  ·  {title}\n{body}' for stamp, title, body in history()) or 'Nenhum alerta registrado.'


def show():
    import gi
    gi.require_version('Gtk', '4.0')
    gi.require_version('Adw', '1')
    from gi.repository import Adw, Gtk, GLib
    import kiro
    app = Adw.Application(application_id=APP_ID)

    def activate(application):
        window = application.get_active_window()
        if window:
            window.present()
            return
        window = Adw.ApplicationWindow(application=application, title='Fluidez — Alertas de memória',
                                       default_width=570, default_height=455)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        button = Gtk.Button(icon_name='view-refresh-symbolic', tooltip_text='Atualizar histórico')
        header.pack_end(button)
        view.add_top_bar(header)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22,
                          margin_start=22, margin_end=22, margin_top=18, margin_bottom=22)
        status = Adw.ActionRow(title='Agora', use_markup=False)
        panel = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        panel.add_css_class('boxed-list')
        panel.append(status)
        content.append(panel)
        group = Adw.PreferencesGroup(title='Últimos avisos', description='Horários locais · até 50 avisos do diário do Ubuntu')
        entries = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        entries.add_css_class('boxed-list')
        group.add(entries)
        content.append(group)
        scroll.set_child(content)
        view.set_content(scroll)
        window.set_content(view)

        def refresh(*args):
            entries.remove_all()
            try:
                pressure, ram = kiro.metrics()
                status.set_subtitle(f'{ram:.1f} GiB disponíveis  ·  Pressão de {pressure:.1f}%  ·  {datetime.now():%H:%M:%S}')
                rows = list(history())
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
                entries.append(Adw.ActionRow(title='Não foi possível consultar os avisos. Tente atualizar.'))
                return
            if not rows:
                entries.append(Adw.ActionRow(title='Nenhum alerta registrado'))
            for stamp, title, body in rows:
                row = Adw.ActionRow(title=title, subtitle=f'{stamp}\n{body}', use_markup=False)
                icon = 'dialog-error-symbolic' if title == TITLES[1] else 'dialog-warning-symbolic'
                row.add_prefix(Gtk.Image.new_from_icon_name(icon))
                entries.append(row)
        def on_focus(win, _spec):
            if win.is_active():
                refresh()

        window.connect('notify::is-active', on_focus)
        button.connect('clicked', refresh)
        refresh()
        window.present()
        if sys.argv[1:] == ['--verificar']:
            GLib.timeout_add(500, lambda: application.quit())

    app.connect('activate', activate)
    return app.run([])


if __name__ == '__main__':
    raise SystemExit(show())
