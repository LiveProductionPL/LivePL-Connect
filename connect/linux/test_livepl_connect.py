#!/usr/bin/env python3
# Testy okna LivePL Connect na Linuxa bez GTK (same funkcje):  python3 connect/linux/test_livepl_connect.py
# Z argumentem --go sprawdza też, że pomocnik w Go przyjmie stałe hasło zapisane przez Pythona
# (go run w connect/host, potrzebny Go).
import hashlib
import hmac
import json
import os
import subprocess
import sys
import tempfile

TU = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TU)
import livepl_connect as lc  # noqa: E402

bledy = 0


def ok(nazwa, warunek, szczegoly=''):
    global bledy
    print(('OK   ' if warunek else 'BŁĄD ') + nazwa + ('' if warunek or not szczegoly else ' — ' + str(szczegoly)))
    if not warunek:
        bledy += 1


tmp = tempfile.mkdtemp()

# 1. ustawienia: zapis przez plik tymczasowy, uszkodzony plik zostaje obok jako kopia
u = lc.Ustawienia(os.path.join(tmp, 'a', 'ustawienia.json'))
u.wczytaj()
u.d['id'] = '123456789'
ok('ustawienia: zapis', u.zapisz() and json.load(open(u.plik, encoding='utf-8'))['id'] == '123456789')
if os.name == 'posix':
    ok('ustawienia: tylko dla właściciela (600)', oct(os.stat(u.plik).st_mode & 0o777) == '0o600', oct(os.stat(u.plik).st_mode & 0o777))
with open(u.plik, 'w', encoding='utf-8') as f:
    f.write('{zepsute')
u2 = lc.Ustawienia(u.plik)
u2.wczytaj()
ok('ustawienia: uszkodzony plik → czyste, kopia obok', u2.d == {} and any('.uszkodzony-' in n for n in os.listdir(os.path.dirname(u.plik))))

# 2. klucz ID jak w Windows: HMAC-SHA256(klucz = tekst hex, "livepl-connect-id|" + host)
u3 = lc.Ustawienia(os.path.join(tmp, 'b', 'ustawienia.json'))
u3.d['kluczId'] = 'ab' * 32
k = lc.klucz_id_dla(u3, 'wss://Connect.LivePL.eu:5938/ws')
ok('klucz ID: HMAC z nazwą serwera', k == hmac.new(('ab' * 32).encode(), b'livepl-connect-id|connect.livepl.eu', hashlib.sha256).hexdigest())
u4 = lc.Ustawienia(os.path.join(tmp, 'c', 'ustawienia.json'))
k4 = lc.klucz_id_dla(u4, lc.DOMYSLNY_SERWER)
ok('klucz ID: nowy losowy klucz zapisany', len(u4.d.get('kluczId', '')) == 64 and len(k4) == 64 and os.path.exists(u4.plik))

# 3. stałe hasło jak w Windows (PBKDF2-SHA256, 300 000)
s = lc.skrot_hasla('TestoweHaslo123', sol=bytes(range(16)))
ok('stałe hasło: format', s['iteracje'] == 300000 and s['sol'] == bytes(range(16)).hex() and len(s['skrot']) == 64)
ok('stałe hasło: skrót', s['skrot'] == hashlib.pbkdf2_hmac('sha256', b'TestoweHaslo123', bytes(range(16)), 300000, 32).hex())
ok('stałe hasło: za krótkie', lc.sprawdz_stale_haslo('abc') is not None)
ok('stałe hasło: same cyfry < 10', lc.sprawdz_stale_haslo('12345678') is not None and lc.sprawdz_stale_haslo('1234567890') is None)
ok('stałe hasło: spacja na brzegu', lc.sprawdz_stale_haslo(' hasło12345') is not None)
ok('stałe hasło: dobre', lc.sprawdz_stale_haslo('Zażółć123') is None)

# 4. lista ostatnich połączeń, wersje, adres strony
lista = [{'id': '111222333', 'kiedy': 5}, {'id': '111222333'}, {'id': 'zle'}, 'x'] + [{'id': str(100000000 + i)} for i in range(10)]
c = lc.czyste_ostatnie(lista)
ok('ostatnie: tylko 9 cyfr, bez powtórzeń, najwyżej 8', len(c) == 8 and c[0] == {'id': '111222333', 'kiedy': 5})
ok('ostatnie: nie lista → odrzucone', lc.czyste_ostatnie('abc') is None)
ok('wersje', lc.porownaj('0.6.10', '0.6.9') > 0 and lc.porownaj('0.6.3', '0.6.3') == 0 and lc.porownaj('0.6.3', '0.7.0') < 0)
ok('strona sterowania: connect.livepl.eu', lc.adres_strony(lc.DOMYSLNY_SERWER) == 'https://connect.livepl.eu/')
ok('strona sterowania: własny serwer ws://', lc.adres_strony('ws://127.0.0.1:7000/ws') == 'http://127.0.0.1/')

# 5. most.js z programu Windows: znaczniki do podmiany są na miejscu
most = os.path.join(TU, '..', 'app', 'okno', 'most.js')
if os.path.exists(most):
    t = open(most, encoding='utf-8').read()
    ok('most.js: znaczniki RODZAJ, ROZMIAR, PRZESUWANIE', "'__RODZAJ__'" in t and '__ROZMIAR__' in t and '__PRZESUWANIE__' in t)
    ok('most.js: wywołanie przegladarka', "przegladarka: function" in t)

# 6. pomocnik w Go przyjmuje stałe hasło zapisane przez Pythona (ten sam format co z Windows)
if '--go' in sys.argv:
    s = lc.skrot_hasla('TestoweHaslo123')
    env = dict(os.environ, LPC_STALE_HASLO='$'.join(['pbkdf2-sha256', str(s['iteracje']), s['sol'], s['skrot']]), LPC_TEST_HASLO='TestoweHaslo123')
    r = subprocess.run(['go', 'test', '-run', 'TestPermanentFromEnv', '-count=1', '.'], cwd=os.path.join(TU, '..', 'host'), env=env, capture_output=True, text=True)
    ok('pomocnik w Go przyjmuje stałe hasło z Pythona', r.returncode == 0, (r.stdout + r.stderr)[-400:])

print('\n' + (f'{bledy} BŁĘDÓW' if bledy else 'Wszystko OK'))
sys.exit(1 if bledy else 0)
