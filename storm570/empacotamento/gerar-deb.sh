#!/bin/sh
set -eu
umask 022
cd "$(dirname "$0")/.."
saida=artefatos/pacotes
mkdir -p "$saida"
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
raiz="$temp/raiz"
install -d -m 0755 "$raiz/DEBIAN" "$raiz/usr/bin" "$raiz/usr/lib/systemd/system" "$raiz/usr/share/avell-luz"
install -m 0644 empacotamento/deb/control "$raiz/DEBIAN/"
install -m 0755 empacotamento/deb/postinst empacotamento/deb/postrm "$raiz/DEBIAN/"
install -D -m 0644 linux/stormctl.py "$raiz/usr/lib/avell-luz/stormctl.py"
install -m 0755 empacotamento/desktop/avell-luz "$raiz/usr/bin/"
install -D -m 0755 empacotamento/desktop/avell-luz-controle "$raiz/usr/libexec/avell-luz-controle"
install -m 0755 linux/avell-luz-gui.py "$raiz/usr/bin/avell-luz-gui"
install -D -m 0644 empacotamento/desktop/br.com.avellcommunity.Luz.desktop "$raiz/usr/share/applications/br.com.avellcommunity.Luz.desktop"
install -D -m 0644 empacotamento/desktop/br.com.avellcommunity.luz.policy "$raiz/usr/share/polkit-1/actions/br.com.avellcommunity.luz.policy"

unit=storm570-retomar@.service
exec_start='ExecStart=/usr/bin/avell-luz %i retomar'
sed "s|^ExecStart=.*|$exec_start|" "linux/$unit" > "$raiz/usr/lib/systemd/system/$unit"
install -m 0644 "linux/$unit" "$raiz/usr/share/avell-luz/retomada-local.service"
printf '%s\n' '[Service]' 'ExecStart=' "$exec_start" > "$raiz/usr/share/avell-luz/retomada-local.conf"
install -D -m 0644 perfis-iluminacao/wasd-vermelho-raindrop.json "$raiz/usr/share/avell-luz/perfis/wasd-vermelho-raindrop.json"
install -D -m 0644 ../docs/STORM570.md "$raiz/usr/share/doc/avell-luz/uso.md"

install -m 0644 ../LICENSE "$raiz/usr/share/doc/avell-luz/copyright"

dpkg-deb --root-owner-group --build "$raiz" "$saida/"
