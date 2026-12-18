#!/bin/sh
set -eu
umask 022
cd "$(dirname "$0")/.."

versao=$(sed -n 's/^MODULE_VERSION("\([0-9][0-9]*\)");$/\1/p' driver/storm570_wmi.c)
case "$versao" in
    ''|*[!0-9]*) echo 'Versão do módulo inválida.' >&2; exit 1 ;;
esac

saida=artefatos/pacotes
mkdir -p "$saida"
temp=$(mktemp -d "$saida/.dkms.XXXXXXXX")
trap 'rm -rf -- "$temp"' EXIT
raiz="$temp/raiz"
fontes="$raiz/usr/src/avell-storm570-$versao"
install -d "$raiz/DEBIAN" "$fontes"
for arquivo in control postinst prerm; do
    sed "s/@VERSAO@/$versao/g" "empacotamento/dkms/$arquivo" > "$raiz/DEBIAN/$arquivo"
done
chmod 0755 "$raiz/DEBIAN/postinst" "$raiz/DEBIAN/prerm"
sed "s/@VERSAO@/$versao/g" empacotamento/dkms/dkms.conf > "$fontes/dkms.conf"
install -m 0644 driver/Makefile driver/storm570_wmi.c driver/storm570_*.h "$fontes/"
install -D -m 0644 empacotamento/dkms/modprobe.conf "$raiz/usr/lib/modprobe.d/avell-storm570.conf"
install -D -m 0644 empacotamento/dkms/modules-load.conf "$raiz/usr/lib/modules-load.d/avell-storm570.conf"
doc="$raiz/usr/share/doc/avell-storm570-dkms"
install -d "$doc"
install -m 0644 ../docs/STORM570.md "$doc/README.md"
install -m 0644 /usr/share/common-licenses/GPL-2 "$doc/copyright"
dpkg-deb --root-owner-group --build "$raiz" "$temp/"
pacote=$(basename "$temp"/*.deb)
(
    cd "$temp"
    sha256sum "$pacote" > "$pacote.sha256"
)
mv "$temp/$pacote" "$temp/$pacote.sha256" "$saida/"
printf 'Pacote: %s/%s\n' "$saida" "$pacote"
