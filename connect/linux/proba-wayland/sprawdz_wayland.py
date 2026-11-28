#!/usr/bin/env python3
# Sprawdza zapis atrapy portalu i kontrolera po próbie Waylanda (proba.sh): czy pomocnik LivePL Connect
# rozmawia z portalem jak trzeba (sesja, urządzenia, źródło, start, PipeWire), czy obraz przyszedł z PipeWire,
# czy mysz i tekst poszły przez portal, czy zgoda została zapamiętana (token) i czy sesja się zamyka.
import argparse
import json
import re
import sys

ap = argparse.ArgumentParser()
ap.add_argument('--log', required=True)
ap.add_argument('--kontroler', required=True)
ap.add_argument('--kontroler2', required=True)
ap.add_argument('--token', required=True, help='plik -portaltoken pomocnika')
ap.add_argument('--wezel', type=int, required=True)
ap.add_argument('--tekst', default='Zażółć')
ap.add_argument('--szer', type=int, default=1280)
ap.add_argument('--wys', type=int, default=720)
a = ap.parse_args()

bledy = 0


def ok(nazwa, warunek, szczegoly=''):
    global bledy
    print(('OK   ' if warunek else 'BŁĄD ') + nazwa + ('' if warunek or not szczegoly else ' — ' + str(szczegoly)[:300]))
    if not warunek:
        bledy += 1


def czytaj(p):
    try:
        return open(p, encoding='utf-8').read()
    except OSError:
        return ''


wpisy = [json.loads(w) for w in czytaj(a.log).splitlines() if w.strip()]
m = [w['m'] for w in wpisy]
pierwsze = lambda nazwa, od=0: next((i for i in range(od, len(wpisy)) if wpisy[i]['m'] == nazwa), None)

# 1. rozmowa z portalem w dobrej kolejności
kolejnosc = ['RemoteDesktop.CreateSession', 'RemoteDesktop.SelectDevices', 'ScreenCast.SelectSources',
             'RemoteDesktop.Start', 'ScreenCast.OpenPipeWireRemote']
idx = [pierwsze(n) for n in kolejnosc]
ok('portal: sesja, urządzenia, źródło, start, PipeWire po kolei', None not in idx and idx == sorted(idx), m[:12])
sd = wpisy[idx[1]]['opcje'] if idx[1] is not None else {}
ok('portal: klawiatura i mysz (types=3), zgoda zapamiętywana (persist_mode=2)', sd.get('types') == 3 and sd.get('persist_mode') == 2, sd)
ok('portal: pierwszy raz bez tokenu', 'restore_token' not in sd, sd)
ss = wpisy[idx[2]]['opcje'] if idx[2] is not None else {}
ok('portal: jeden ekran z kursorem w obrazie', ss.get('types') == 1 and ss.get('multiple') is False and ss.get('cursor_mode') == 2, ss)
sesja = wpisy[idx[0]].get('sesja') if idx[0] is not None else None
ok('portal: wszystkie wywołania w tej samej sesji', sesja and all(w.get('sesja') in (None, sesja) for w in wpisy[:pierwsze('Session.Close') or len(wpisy)]), sesja)

# 2. obraz z PipeWire (rozmiar obrazu testowego, nie ekranu X11)
k1 = czytaj(a.kontroler)
r = re.search(r'KLATKA OK (\d+) bajtów (\d+)x(\d+)', k1)
ok('obraz z PipeWire u kontrolera (%dx%d)' % (a.szer, a.wys), r and (int(r.group(2)), int(r.group(3))) == (a.szer, a.wys), k1.strip().splitlines()[-3:])

# 3. mysz przez portal: punkt 0.25, 0.75 na strumieniu
ruchy = [w['arg'] for w in wpisy if w['m'] == 'RemoteDesktop.NotifyPointerMotionAbsolute']
ok('mysz: NotifyPointerMotionAbsolute w punkt', any(x[0] == a.wezel and abs(x[1] - 0.25 * (a.szer - 1)) < 1 and abs(x[2] - 0.75 * (a.wys - 1)) < 1 for x in ruchy), ruchy[:3])

# 4. tekst z telefonu jako znaki (keysym), Enter jako klawisz (evdev 28)
def keysym(c):
    o = ord(c)
    return o if 0x20 <= o <= 0x7e or 0xa0 <= o <= 0xff else 0x01000000 | o
nacisniete = [w['arg'][0] for w in wpisy if w['m'] == 'RemoteDesktop.NotifyKeyboardKeysym' and w['arg'][1] == 1]
puszczone = [w['arg'][0] for w in wpisy if w['m'] == 'RemoteDesktop.NotifyKeyboardKeysym' and w['arg'][1] == 0]
oczekiwane = [keysym(c) for c in a.tekst]
ok('tekst „%s”: znaki przez portal (keysym)' % a.tekst, nacisniete[:len(oczekiwane)] == oczekiwane and puszczone[:len(oczekiwane)] == oczekiwane, [hex(x) for x in nacisniete])
klawisze = [tuple(w['arg']) for w in wpisy if w['m'] == 'RemoteDesktop.NotifyKeyboardKeycode']
ok('Enter: klawisz 28 wciśnięty i puszczony', (28, 1) in klawisze and (28, 0) in klawisze, klawisze)

# 5. zgoda zapamiętana i użyta przy następnym połączeniu
ok('token zgody zapisany przez pomocnika', czytaj(a.token).strip() == 'lpc-test-token', czytaj(a.token)[:80])
zam = pierwsze('Session.Close')
ok('sesja portalu zamknięta po rozłączeniu', zam is not None and zam > idx[4], m)
drugie = pierwsze('RemoteDesktop.SelectDevices', (zam or 0) + 1)
ok('drugie połączenie z tokenem (bez pytania)', drugie is not None and wpisy[drugie]['opcje'].get('restore_token') == 'lpc-test-token',
   wpisy[drugie]['opcje'] if drugie is not None else 'brak drugiego SelectDevices')
ok('drugie połączenie: obraz', 'KLATKA OK' in czytaj(a.kontroler2), czytaj(a.kontroler2).strip().splitlines()[-2:])

print('\n' + ('Wayland (atrapa portalu): %d BŁĘDÓW' % bledy if bledy else 'Wayland (atrapa portalu): wszystko OK'))
sys.exit(1 if bledy else 0)
