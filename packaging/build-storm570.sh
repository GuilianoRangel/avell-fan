#!/bin/bash
# Variante sem tuxedo_io, daemon legado, autostart ou política de sessão.
set -euo pipefail
umask 022
cd "$(dirname "$(readlink -f "$0")")/.."
VER=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' avell-fan)
: "${VER:?versão ausente}"
GUI_VER="${VER}+storm5"
DKMS_DEB=avell-storm570-dkms_49-1+storm1_amd64.deb
LUZ_DEB=avell-luz_0.2.0-1+storm3_amd64.deb
mkdir -p dist/storm570
R=$(mktemp -d)
trap 'rm -rf "$R"' EXIT
make -C storm570 pacotes
cp "storm570/artefatos/pacotes/$DKMS_DEB" "storm570/artefatos/pacotes/$LUZ_DEB" dist/storm570/
install -D -m 755 avell-fan "$R/usr/bin/avell-fan"
install -D -m 755 avell-fan-gui "$R/usr/bin/avell-fan-gui"
share="$R/usr/share/avell-fan"
install -D -m 644 storm570/backend.py "$share/storm570/backend.py"
install -m 644 storm570/iluminacao.py "$share/storm570/"
install -m 644 storm570/ventoinhas.py "$share/storm570/"
install -d "$share"/storm570/{linux,perfis-linux}
install -m 644 storm570/linux/{stormctl.py,comparar-tabelas-oem.py,testar-gpu-t1-linux.sh} "$share/storm570/linux/"
install -m 644 storm570/perfis-linux/M4T1-GPU30-T1-35.json "$share/storm570/perfis-linux/"
install -d "$share"/{fonts,temas}
install -m 644 fonts/* "$share/fonts/"
install -m 644 temas/*.json "$share/temas/"
install -m 644 avell-fan.svg "$share/"
install -D -m 644 avell-fan.svg "$R/usr/share/icons/hicolor/scalable/apps/avell-fan.svg"
install -d "$R/usr/share/applications"
sed -e 's/^GenericName=.*/GenericName=Monitor do STORM 570 TI/' \
    -e 's/^Comment=.*/Comment=Energia, ventoinhas e iluminação do STORM 570 TI/' \
    desktop/avell-fan.desktop > "$R/usr/share/applications/avell-fan.desktop"
doc="$R/usr/share/doc/avell-fan-storm570"
install -d "$doc" "$R/DEBIAN"
install -m 644 docs/STORM570.md "$doc/"
{ echo 'Avell Fan · GPL-3.0-or-later. Fontes Bricolage Grotesque, Geist e Geist Mono · SIL Open Font License.'
  cat LICENSE; } > "$doc/copyright"
cat > "$R/DEBIAN/control" <<EOF
Package: avell-fan-storm570
Version: $GUI_VER
Architecture: amd64
Maintainer: GuilianoRangel <12092747+GuilianoRangel@users.noreply.github.com>
Section: utils
Priority: optional
Depends: avell-storm570-dkms (>= 46-1), avell-storm570-dkms (<< 50), avell-luz (>= 0.2.0-1), power-profiles-daemon, python3 (>= 3.10), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, pkexec
Conflicts: avell-fan
Description: Avell Fan para STORM 570 TI NB004703 EC 1.14
 Integra perfis nativos, telemetria hwmon e Avell Luz sem o daemon tuxedo_io.
EOF
install -m 755 packaging/storm570-preinst "$R/DEBIAN/preinst"
dpkg-deb --root-owner-group --build "$R" dist/storm570/
(
    cd dist/storm570
    pacotes=("avell-fan-storm570_${GUI_VER}_amd64.deb" "$DKMS_DEB" "$LUZ_DEB")
    for pacote in "${pacotes[@]}"; do
        sha256sum "$pacote" > "$pacote.sha256"
    done
    sha256sum "${pacotes[@]}" > SHA256SUMS
)
