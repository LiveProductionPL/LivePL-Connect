#!/usr/bin/env bash
# Buduje LivePL Connect na Linuxa (na Ubuntu; na GitHubie: .github/workflows/linux.yml):
#   wydanie-linux/livepl-connect_<wersja>_amd64.deb          pakiet dla Ubuntu, Debiana i Minta
#   wydanie-linux/LivePL-Connect-<wersja>-x86_64.AppImage    jeden plik dla innych Linuxów
# i obok każdego plik .sha256. Wersja: connect/app/package.json (ta sama co w Windows).
# Potrzebne: Go (pomocnik connect/host), dpkg-deb, mksquashfs, ImageMagick (ikony) i środowisko AppImage
# (type2-runtime 20251108) w pliku wskazanym przez APPIMAGE_RUNTIME (suma SHA-256 sprawdzana niżej).
# Okno to Python 3 z GTK 3 i WebKitGTK z systemu; pakiet .deb sam dociąga potrzebne pakiety.
set -euo pipefail
cd "$(dirname "$0")/../.."
WERSJA=$(python3 -c "import json; print(json.load(open('connect/app/package.json'))['version'])")
RUNTIME_SHA256=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d
ROB=$(mktemp -d)
OUT=wydanie-linux
rm -rf "$OUT"; mkdir -p "$OUT"
echo "LivePL Connect $WERSJA na Linuxa"

# pomocnik w Go: bez cgo, więc działa na każdym 64-bitowym Linuxie
( cd connect/host && CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -ldflags "-s -w" -o "$ROB/livepl-connect-host" . )

# ikony z assets/icon.png (512 px)
mkdir -p "$ROB/ikony"
for r in 16 24 32 48 64 128 256 512; do
  convert connect/app/assets/icon.png -resize ${r}x${r} "$ROB/ikony/$r.png"
done

# wspólne pliki: program, strony okna, ikony, wpis w menu
wspolne() { # $1 = katalog główny (pakiet albo AppDir)
  local R=$1 P=$1/usr/lib/livepl-connect
  install -Dm755 "$ROB/livepl-connect-host" "$P/livepl-connect-host"
  install -Dm644 connect/linux/livepl_connect.py "$P/livepl_connect.py"
  sed -i "s/^APP_VERSION = '0.0.0-dev'/APP_VERSION = '$WERSJA'/" "$P/livepl_connect.py"
  grep -q "^APP_VERSION = '$WERSJA'" "$P/livepl_connect.py"
  install -Dm644 connect/app/okno/most.js "$P/okno/most.js"
  mkdir -p "$P/ui" "$P/assets"
  cp connect/app/ui/*.html connect/app/ui/*.css connect/app/ui/*.js "$P/ui/"
  rm -f "$P/ui/instalator."*   # instalator jest tylko w Windows
  install -m644 connect/app/assets/icon.png connect/app/assets/logo.png "$P/assets/"
  install -Dm644 LICENSE "$P/LICENSE"
  install -Dm644 LICENSE "$R/usr/share/doc/livepl-connect/copyright"
  for r in 16 24 32 48 64 128 256 512; do
    install -Dm644 "$ROB/ikony/$r.png" "$R/usr/share/icons/hicolor/${r}x${r}/apps/livepl-connect.png"
  done
  install -Dm644 /dev/stdin "$R/usr/share/applications/eu.livepl.connect.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=LivePL Connect
GenericName=Zdalna pomoc
Comment=Zdalna pomoc Live Production: pokaż ekran osobie, która Ci pomaga
Exec=livepl-connect
Icon=livepl-connect
Terminal=false
Categories=Network;RemoteAccess;
Keywords=pomoc;zdalny;pulpit;ekran;livepl;
StartupWMClass=livepl-connect
StartupNotify=true
DESKTOP
}

# 1. pakiet .deb
D="$ROB/deb"
wspolne "$D"
install -Dm755 /dev/stdin "$D/usr/bin/livepl-connect" <<'SH'
#!/bin/sh
# LivePL Connect (pakiet .deb)
exec python3 /usr/lib/livepl-connect/livepl_connect.py "$@"
SH
mkdir -p "$D/DEBIAN"
cat > "$D/DEBIAN/control" <<EOF
Package: livepl-connect
Version: $WERSJA
Section: net
Priority: optional
Architecture: amd64
Installed-Size: $(du -sk "$D/usr" | cut -f1)
Depends: python3 (>= 3.8), python3-gi, gir1.2-gtk-3.0, gir1.2-webkit2-4.1 | gir1.2-webkit2-4.0, gstreamer1.0-tools, gstreamer1.0-pipewire, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, libnotify-bin, xdg-utils
Recommends: gir1.2-ayatanaappindicator3-0.1 | gir1.2-appindicator3-0.1, xdg-desktop-portal-gnome | xdg-desktop-portal-kde
Maintainer: Live Production <biuro@liveproduction.pl>
Homepage: https://livepl.eu/
Description: LivePL Connect - zdalna pomoc Live Production
 Pokazuje ID i hasło tego komputera. Osoba, która je dostanie, widzi ekran
 i może pomóc myszą i klawiaturą. Połączenie jest szyfrowane (WebRTC), a każde
 wymaga hasła. Pod Waylandem system pyta o zgodę na udostępnienie ekranu.
 Autor: Karol Kowalski, Live Production. Licencja MIT.
EOF
install -Dm755 /dev/stdin "$D/DEBIAN/postinst" <<'SH'
#!/bin/sh
set -e
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
exit 0
SH
cp "$D/DEBIAN/postinst" "$D/DEBIAN/postrm"
DEB="$OUT/livepl-connect_${WERSJA}_amd64.deb"
dpkg-deb --root-owner-group -Zxz --build "$D" "$DEB"

# 2. AppImage (bez własnego Pythona i GTK: używa ich z systemu)
[ -n "${APPIMAGE_RUNTIME:-}" ] && [ -f "$APPIMAGE_RUNTIME" ] || { echo "Brak APPIMAGE_RUNTIME (type2-runtime 20251108)"; exit 1; }
[ "$(sha256sum "$APPIMAGE_RUNTIME" | cut -d' ' -f1)" = "$RUNTIME_SHA256" ] || { echo "Środowisko AppImage ma inną sumę SHA-256"; exit 1; }
A="$ROB/LivePL-Connect.AppDir"
wspolne "$A"
install -Dm755 /dev/stdin "$A/AppRun" <<'SH'
#!/bin/sh
# LivePL Connect (plik AppImage): okno w Pythonie z GTK i WebKitGTK z systemu
if ! command -v python3 >/dev/null 2>&1; then
  T="LivePL Connect potrzebuje Pythona 3 z GTK 3 i WebKitGTK (pakiety python3-gi i gir1.2-webkit2-4.1)."
  command -v zenity >/dev/null 2>&1 && zenity --error --text "$T" || echo "$T" >&2
  exit 1
fi
exec python3 "$APPDIR/usr/lib/livepl-connect/livepl_connect.py" "$@"
SH
cp "$A/usr/share/applications/eu.livepl.connect.desktop" "$A/eu.livepl.connect.desktop"
cp "$ROB/ikony/256.png" "$A/livepl-connect.png"
ln -s livepl-connect.png "$A/.DirIcon"
mksquashfs "$A" "$ROB/obraz.squashfs" -root-owned -noappend -comp zstd -quiet
APP="$OUT/LivePL-Connect-${WERSJA}-x86_64.AppImage"
cat "$APPIMAGE_RUNTIME" "$ROB/obraz.squashfs" > "$APP"
chmod 755 "$APP"

# 3. sumy
for f in "$DEB" "$APP"; do (cd "$OUT" && sha256sum "$(basename "$f")" > "$(basename "$f").sha256" && cat "$(basename "$f").sha256"); done
rm -rf "$ROB"
echo "Gotowe: $OUT"
