#!/usr/bin/env bash
# Próba LivePL Connect pod Waylandem bez prawdziwego pulpitu (Ubuntu GitHuba, .github/workflows/linux.yml):
# PipeWire z obrazem testowym (videotestsrc → pipewiresink), atrapa portalu pulpitu (atrapa_portalu.py),
# pomocnik z pakietu .deb w trybie Wayland (LPC_EKRAN=wayland) i kontroler testowy przez lokalny serwer.
# Prawdziwego okna zgody GNOME/KDE tu nie ma (atrapa zgadza się sama); reszta drogi jest ta sama.
# Użycie: proba.sh <folder wyników> <kontroler testowy> <adres serwera ws://…/ws>
# Wymaga: magistrali D-Bus sesji, XDG_RUNTIME_DIR, pakietów pipewire, pipewire-bin, wireplumber, gstreamer1.0-pipewire.
set -u
P=$1 K=$2 S=$3
TU=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d)
L=$P/portal.jsonl
: > "$L"
PIDY=()
w_tle() { "$@" & PIDY+=($!); }
sprzatnij() { for p in "${PIDY[@]}"; do kill "$p" 2>/dev/null; done; }
trap sprzatnij EXIT

w_tle pipewire > "$P/dziennik-pipewire.txt" 2>&1
sleep 1
w_tle wireplumber > "$P/dziennik-wireplumber.txt" 2>&1
sleep 2
w_tle gst-launch-1.0 -q videotestsrc is-live=true pattern=ball \
  ! video/x-raw,format=BGRx,width=1280,height=720,framerate=15/1 \
  ! pipewiresink mode=provide client-name=lpc-test-ekran \
    stream-properties="properties,media.class=Video/Source,node.name=lpc-test-ekran,node.description=Ekran-testowy" \
  > "$P/dziennik-zrodlo.txt" 2>&1

WEZEL=
for _ in $(seq 1 30); do
  WEZEL=$(pw-dump 2>/dev/null | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit()
for o in d:
    p = (o.get("info") or {}).get("props") or {}
    if o.get("type", "").endswith(":Node") and (p.get("node.name") == "lpc-test-ekran" or p.get("media.class") == "Video/Source"):
        print(o["id"]); break')
  [ -n "$WEZEL" ] && break
  sleep 0.5
done
pw-dump > "$P/pw-dump.json" 2>&1
[ -n "$WEZEL" ] || { echo "BŁĄD brak węzła PipeWire z obrazem testowym"; exit 1; }
echo "węzeł PipeWire z obrazem testowym: $WEZEL"

w_tle python3 "$TU/atrapa_portalu.py" --wezel "$WEZEL" --log "$L" > "$P/dziennik-atrapa.txt" 2>&1
for _ in $(seq 1 20); do grep -q '"gotowa"' "$L" && break; sleep 0.5; done

w_tle env LPC_EKRAN=wayland /usr/lib/livepl-connect/livepl-connect-host -server "$S" -idfile "$T/id.json" -portaltoken "$T/token" \
  > "$P/dziennik-host-wayland.txt" 2>&1

# 1. pierwsze połączenie: obraz z PipeWire, mysz, tekst
"$K" -server "$S" -idfile "$T/id.json" -out "$P/5-wayland-obraz-z-pipewire.jpg" -mysz 0.25,0.75 -tekst "Zażółć" -czas 60s \
  > "$P/kontroler-wayland-1.txt" 2>&1
# 2. po rozłączeniu pomocnik sam zamyka sesję portalu (kilka sekund bez kontrolera)
for _ in $(seq 1 90); do grep -q '"Session.Close"' "$L" && break; sleep 1; done
# 3. drugie połączenie: zapamiętana zgoda (token)
"$K" -server "$S" -idfile "$T/id.json" -out "$T/k2.jpg" -czas 60s > "$P/kontroler-wayland-2.txt" 2>&1

python3 "$TU/sprawdz_wayland.py" --log "$L" --kontroler "$P/kontroler-wayland-1.txt" --kontroler2 "$P/kontroler-wayland-2.txt" \
  --token "$T/token" --wezel "$WEZEL"
