#!/usr/bin/env python3
# LivePL Connect na Linuxa: okno programu (Python 3, GTK 3 i WebKitGTK z systemu).
#
# Okno wyświetla te same strony co w Windows (connect/app/ui/index.html) i daje im te same wywołania
# (window.lpc z connect/app/okno/most.js). Zamiast chrome.webview z WebView2 most dostaje tu nakładkę
# na window.webkit.messageHandlers. Ekran, mysz i hasła obsługuje ten sam pomocnik w Go co w Windows
# (connect/host, tu plik livepl-connect-host), uruchamiany i pilnowany przez to okno.
#
# Ustawienia: ~/.config/LivePL Connect/ustawienia.json (ten sam układ co w Windows: ID, klucz ID,
# stałe hasło, serwer, autostart, ostatnie połączenia). LPC_DANE=<folder> daje osobne ustawienia (próby),
# CONNECT_SERVER=<adres> inny serwer, LPC_DEV=1 narzędzia programisty w oknie i bez autostartu.
#
# Łączenie z innym komputerem: WebKitGTK w większości systemów nie ma WebRTC, więc wtedy okno otwiera
# connect.livepl.eu w przeglądarce (strona sama to sprawdza: RTCPeerConnection).
#
# Autor: Karol Kowalski, Live Production. Licencja MIT (plik LICENSE).

import ctypes
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

APP_VERSION = '0.0.0-dev'  # zbuduj.sh wpisuje tu wersję z connect/app/package.json
APP_NAME = 'LivePL Connect'
DOMYSLNY_SERWER = 'wss://connect.livepl.eu:5938/ws'
AKTUALIZACJE = 'https://aktualizacje.livepl.eu/connect/'
STRONA_POBIERANIA = 'https://app.livepl.eu/#connect'
ITERACJE_HASLA = 300000
FOLDER = os.environ.get('LPC_FOLDER') or os.path.dirname(os.path.abspath(__file__))
DEV = os.environ.get('LPC_DEV') == '1'
W_TLE = '--autostart' in sys.argv

# ---------------------------------------------------------------- foldery

_dane = os.environ.get('LPC_DANE')
_config = os.environ.get('XDG_CONFIG_HOME') or os.path.join(os.path.expanduser('~'), '.config')
DANE = _dane or os.path.join(_config, APP_NAME)
LOKALNE = os.path.join(_dane, 'lokalne') if _dane else os.path.join(
    os.environ.get('XDG_DATA_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'share'), 'livepl-connect')
PLIK_USTAWIEN = os.path.join(DANE, 'ustawienia.json')
PLIK_DZIENNIKA = os.path.join(LOKALNE, 'dziennik.txt')
AUTOSTART = os.path.join(_config, 'autostart', 'livepl-connect.desktop')


def log(tekst):
    linia = datetime.now().strftime('%Y-%m-%d %H:%M:%S ') + str(tekst)
    if DEV:
        print(linia, file=sys.stderr, flush=True)
    try:
        os.makedirs(LOKALNE, exist_ok=True)
        if os.path.exists(PLIK_DZIENNIKA) and os.path.getsize(PLIK_DZIENNIKA) > 1_000_000:
            os.replace(PLIK_DZIENNIKA, PLIK_DZIENNIKA + '.1')
        with open(PLIK_DZIENNIKA, 'a', encoding='utf-8') as f:
            f.write(linia + '\n')
    except OSError:
        pass


# ---------------------------------------------------------------- ustawienia (jak w Windows)

class Ustawienia:
    def __init__(self, plik):
        self.plik = plik
        self.d = {}
        self.bez_zapisu = False  # plik był nieczytelny: nie nadpisujemy go (ID, stałe hasło)

    def wczytaj(self):
        self.d = {}
        if not os.path.exists(self.plik):
            return
        try:
            with open(self.plik, encoding='utf-8') as f:
                tekst = f.read()
        except OSError as e:
            self.bez_zapisu = True
            log('ustawienia: nie mogę ich przeczytać, nie będę ich nadpisywać (%s)' % e)
            return
        try:
            d = json.loads(tekst)
            self.d = d if isinstance(d, dict) else {}
        except ValueError as e:
            kopia = self.plik + '.uszkodzony-' + datetime.now().strftime('%Y%m%d-%H%M%S')
            try:
                with open(kopia, 'w', encoding='utf-8') as f:
                    f.write(tekst)
            except OSError:
                pass
            log('ustawienia: uszkodzony plik (%s), kopia: %s' % (e, kopia))
            self.d = {}

    def zapisz(self):
        if self.bez_zapisu:
            log('zapis ustawień pominięty (plik był nieczytelny)')
            return False
        try:
            os.makedirs(os.path.dirname(self.plik), exist_ok=True)
            tmp = self.plik + '.nowy'
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(self.d, f, ensure_ascii=False)
            os.replace(tmp, self.plik)
            return True
        except OSError as e:
            log('zapis ustawień: %s' % e)
            return False

    def tekst(self, k):
        v = self.d.get(k)
        return None if v is None else str(v)


def klucz_id_dla(ust, serwer):
    """Stałe ID: losowy klucz komputera potwierdza serwerowi, że ID jest nasze (HMAC z nazwą serwera, jak w Windows)."""
    glowny = ust.tekst('kluczId')
    if not glowny or not re.fullmatch(r'[0-9a-f]{64}', glowny):
        ust.d['kluczId'] = secrets.token_hex(32)
        if not ust.zapisz():
            ust.d.pop('kluczId', None)
            return None
        glowny = ust.d['kluczId']
        log('ID: nowy klucz komputera')
    try:
        nazwa = (urllib.parse.urlsplit(serwer).hostname or serwer).lower()
    except ValueError:
        nazwa = serwer.lower()
    return hmac.new(glowny.encode('ascii'), ('livepl-connect-id|' + nazwa).encode('utf-8'), hashlib.sha256).hexdigest()


def skrot_hasla(haslo, sol=None, iteracje=ITERACJE_HASLA):
    """Stałe hasło jak w Windows: PBKDF2-SHA256, 300 000 powtórzeń, sól 16 bajtów, skrót 32 bajty."""
    sol = sol if sol is not None else secrets.token_bytes(16)
    return {'iteracje': iteracje, 'sol': sol.hex(), 'skrot': hashlib.pbkdf2_hmac('sha256', haslo.encode('utf-8'), sol, iteracje, 32).hex()}


def sprawdz_stale_haslo(h):
    if len(h) < 8:
        return 'Stałe hasło musi mieć co najmniej 8 znaków.'
    if len(h) > 64:
        return 'Stałe hasło może mieć najwyżej 64 znaki.'
    if re.fullmatch(r'\d+', h) and len(h) < 10:
        return 'Same cyfry łatwo zgadnąć: dodaj litery albo użyj co najmniej 10 cyfr.'
    if h != h.strip():
        return 'Hasło nie może zaczynać się ani kończyć spacją.'
    return None


def porownaj(a, b):
    def liczby(v):
        out = []
        for c in str(v or '').split('.')[:3]:
            m = re.match(r'\d+', c)
            out.append(int(m.group()) if m else 0)
        return out + [0] * (3 - len(out))
    x, y = liczby(a), liczby(b)
    return (x > y) - (x < y)


def czyste_ostatnie(lista):
    """Ze strony przyjmujemy tylko 9-cyfrowe ID i czas, najwyżej 8 pozycji (jak w Windows)."""
    if not isinstance(lista, list):
        return None
    czyste = []
    for p in lista:
        if not isinstance(p, dict):
            continue
        i = str(p.get('id', ''))
        if not re.fullmatch(r'\d{9}', i) or any(x['id'] == i for x in czyste):
            continue
        try:
            kiedy = int(p.get('kiedy') or 0)
        except (TypeError, ValueError):
            kiedy = 0
        czyste.append({'id': i, 'kiedy': kiedy})
        if len(czyste) == 8:
            break
    return czyste


def adres_strony(serwer):
    """Strona sterowania w przeglądarce dla serwera pośredniczącego (domyślnie connect.livepl.eu)."""
    try:
        u = urllib.parse.urlsplit(serwer)
        if u.hostname:
            return ('https://' if u.scheme == 'wss' else 'http://') + u.hostname + '/'
    except ValueError:
        pass
    return 'https://connect.livepl.eu/'


def uruchamiacz():
    """Polecenie, którym system uruchamia LivePL Connect (autostart)."""
    if os.environ.get('APPIMAGE'):
        return os.environ['APPIMAGE']
    if os.path.exists('/usr/bin/livepl-connect') and FOLDER.startswith('/usr/'):
        return '/usr/bin/livepl-connect'
    return sys.executable + ' ' + os.path.abspath(__file__)


def integruj_appimage():
    """Plik AppImage: wpis w menu programów i ikona w ~/.local/share (powiadomienia GNOME, autostart)."""
    appimage = os.environ.get('APPIMAGE')
    if not appimage or DEV:
        return
    dane = os.environ.get('XDG_DATA_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'share')
    try:
        ikona = os.path.join(dane, 'icons', 'hicolor', '256x256', 'apps', 'livepl-connect.png')
        zrodlo = os.path.join(os.environ.get('APPDIR', ''), 'livepl-connect.png')
        if os.path.exists(zrodlo) and not os.path.exists(ikona):
            os.makedirs(os.path.dirname(ikona), exist_ok=True)
            with open(zrodlo, 'rb') as a, open(ikona, 'wb') as b:
                b.write(a.read())
        wpis = os.path.join(dane, 'applications', 'eu.livepl.connect.desktop')
        os.makedirs(os.path.dirname(wpis), exist_ok=True)
        tresc = ('[Desktop Entry]\nType=Application\nName=LivePL Connect\nGenericName=Zdalna pomoc\n'
                 'Comment=Zdalna pomoc Live Production\nExec="%s"\nIcon=livepl-connect\nTerminal=false\n'
                 'Categories=Network;RemoteAccess;\nStartupWMClass=livepl-connect\n' % appimage)
        stara = open(wpis, encoding='utf-8').read() if os.path.exists(wpis) else ''
        if stara != tresc:
            with open(wpis, 'w', encoding='utf-8') as f:
                f.write(tresc)
    except OSError as e:
        log('wpis AppImage w menu: %s' % e)


def zastosuj_autostart(wl):
    if DEV:
        return
    try:
        if wl:
            os.makedirs(os.path.dirname(AUTOSTART), exist_ok=True)
            polecenie = uruchamiacz()
            if ' ' in polecenie and not polecenie.startswith(sys.executable):
                polecenie = '"%s"' % polecenie
            with open(AUTOSTART, 'w', encoding='utf-8') as f:
                f.write('[Desktop Entry]\nType=Application\nName=LivePL Connect\n'
                        'Comment=Zdalna pomoc Live Production\n'
                        'Exec=%s --autostart\nIcon=livepl-connect\nTerminal=false\n'
                        'X-GNOME-Autostart-enabled=true\n' % polecenie)
        elif os.path.exists(AUTOSTART):
            os.remove(AUTOSTART)
    except OSError as e:
        log('autostart: %s' % e)


# ---------------------------------------------------------------- program z oknem (GTK)

def main():
    if '--wersja' in sys.argv:
        print(APP_VERSION)
        return 0
    try:
        import gi
        gi.require_version('Gtk', '3.0')
        gi.require_version('Gdk', '3.0')
        try:
            gi.require_version('WebKit2', '4.1')
        except ValueError:
            gi.require_version('WebKit2', '4.0')
        from gi.repository import GLib
        GLib.set_prgname('livepl-connect')  # WM_CLASS pod X11 (StartupWMClass w pliku .desktop)
        GLib.set_application_name(APP_NAME)
        from gi.repository import Gdk, Gio, Gtk, WebKit2
    except (ImportError, ValueError) as e:
        tekst = ('LivePL Connect potrzebuje GTK 3 i WebKitGTK z systemu (pakiety python3-gi, gir1.2-gtk-3.0 '
                 'i gir1.2-webkit2-4.1). Szczegóły: %s' % e)
        print(tekst, file=sys.stderr)
        for p in ('zenity', 'kdialog'):
            if subprocess.call(['sh', '-c', 'command -v %s >/dev/null' % p]) == 0:
                subprocess.call([p, '--error', '--text', tekst] if p == 'zenity' else [p, '--error', tekst])
                break
        return 1

    tray_klasa = None
    for nazwa in ('AyatanaAppIndicator3', 'AppIndicator3'):
        try:
            gi.require_version(nazwa, '0.1')
            tray_klasa = getattr(__import__('gi.repository', fromlist=[nazwa]), nazwa)
            break
        except (ImportError, ValueError, AttributeError):
            continue

    app = Aplikacja(Gtk, Gdk, Gio, GLib, WebKit2, tray_klasa)
    return app.run()


class Aplikacja:
    def __init__(self, Gtk, Gdk, Gio, GLib, WebKit2, Tray):
        self.Gtk, self.Gdk, self.Gio, self.GLib, self.WebKit2, self.Tray = Gtk, Gdk, Gio, GLib, WebKit2, Tray
        self.ust = Ustawienia(PLIK_USTAWIEN)
        self.status = {'stan': 'laczenie'}
        self.host = None
        self.host_info = None
        self.plik_id = None
        self.sesje_hosta = 0
        self.sesja_kontrolera = False
        self.konczenie = False
        self.szybki_restart = False
        self.aktualizacja = None
        self.okno = None
        self.webview = None
        self.tray = None
        self.pokazano_info_tla = False
        self.gotowa = False
        self.stan_okna = {'max': False, 'pelny': False}
        app_id = 'eu.livepl.connect'
        if _dane:
            app_id += '.d' + hashlib.sha256(_dane.encode()).hexdigest()[:8]
        self.gapp = Gtk.Application(application_id=app_id)
        self.gapp.connect('activate', self.aktywuj)

    def run(self):
        return self.gapp.run([sys.argv[0]])

    # ------------------------------------------------ start

    def aktywuj(self, _app):
        if self.okno is not None:  # drugi start: pokaż okno działającego programu
            self.pokaz_okno()
            return
        self.ust.wczytaj()
        integruj_appimage()
        if self.ust.d.get('autostart'):
            zastosuj_autostart(True)  # po przeniesieniu AppImage wpis wskazuje aktualny plik
        self.zbuduj_okno()
        if self.dostep_bez_obslugi:
            self.utworz_tray()
        GLib = self.GLib
        GLib.timeout_add(400, self.obserwuj_plik_id)
        self.uruchom_hosta()
        GLib.timeout_add_seconds(4, lambda: self.sprawdz_aktualizacje(False) and False)
        GLib.timeout_add_seconds(3600, lambda: self.sprawdz_aktualizacje(False) or True)
        for s in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, s, self.zakoncz)

    def zbuduj_okno(self):
        Gtk, WebKit2 = self.Gtk, self.WebKit2
        okno = Gtk.ApplicationWindow(application=self.gapp, title=APP_NAME)
        okno.set_default_size(960, 640)
        okno.set_size_request(840, 580)
        okno.set_position(Gtk.WindowPosition.CENTER)
        ikona = os.path.join(FOLDER, 'assets', 'icon.png')
        if os.path.exists(ikona):
            okno.set_icon_from_file(ikona)
        # pasek tytułu rysuje strona (jak w Windows); pusty pasek GTK daje okno z cieniem i zmianą rozmiaru
        pasek = Gtk.Box()
        pasek.set_name('lpc-pasek')
        pasek.set_size_request(-1, 0)
        css = Gtk.CssProvider()
        css.load_from_data(b'#lpc-pasek { min-height: 0; padding: 0; margin: 0; border: none; background: none; box-shadow: none; }')
        Gtk.StyleContext.add_provider_for_screen(self.Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        okno.set_titlebar(pasek)
        pasek.show()

        ucm = WebKit2.UserContentManager()
        ucm.register_script_message_handler('lpc')
        ucm.connect('script-message-received::lpc', self.wiadomosc)
        for kod in (self.nakladka(), self.most()):
            ucm.add_script(WebKit2.UserScript(kod, WebKit2.UserContentInjectedFrames.TOP_FRAME,
                                              WebKit2.UserScriptInjectionTime.START, None, None))
        os.makedirs(LOKALNE, exist_ok=True)
        dm = WebKit2.WebsiteDataManager(base_data_directory=os.path.join(LOKALNE, 'webkit'),
                                        base_cache_directory=os.path.join(LOKALNE, 'webkit-cache'))
        ctx = WebKit2.WebContext.new_with_website_data_manager(dm)
        wv = WebKit2.WebView(web_context=ctx, user_content_manager=ucm)
        ust = wv.get_settings()
        ust.set_enable_developer_extras(DEV)
        ust.set_enable_write_console_messages_to_stdout(DEV)
        ust.set_allow_file_access_from_file_urls(True)
        ust.set_javascript_can_access_clipboard(False)
        wv.connect('context-menu', lambda *a: not DEV)
        wv.connect('decide-policy', self.decyzja)
        wv.connect('load-changed', self.zaladowano)
        wv.connect('load-failed', self.blad_strony)
        okno.add(wv)
        okno.connect('delete-event', self.zamykanie)
        okno.connect('window-state-event', self.zmiana_stanu)
        self.okno, self.webview = okno, wv
        wv.load_uri(self.GLib.filename_to_uri(os.path.join(FOLDER, 'ui', 'index.html'), None))
        wv.show()

    def zaladowano(self, _wv, zdarzenie):
        if zdarzenie != self.WebKit2.LoadEvent.FINISHED or self.gotowa:
            return
        self.gotowa = True
        # start z systemem: od razu w tle (przy zegarze albo, bez ikony, tylko w menu programów)
        if W_TLE and (self.tray is not None or self.dostep_bez_obslugi):
            self.schowaj_do_tla(podpowiedz=False)
        else:
            self.okno.show()
            self.okno.present()

    def blad_strony(self, _wv, _zd, uri, blad):
        log('okno: nie wczytało się %s (%s)' % (uri, blad.message if blad else '?'))
        if not self.gotowa:
            self.gotowa = True
            self.okno.show()
        return False

    def nakladka(self):
        # chrome.webview z WebView2 na window.webkit.messageHandlers z WebKitGTK; teksty o Windows po linuksowemu
        return r'''(function () {
  var sl = [];
  window.LPC_SYSTEM = 'linux';
  window.chrome = window.chrome || {};
  window.chrome.webview = {
    postMessage: function (m) { window.webkit.messageHandlers.lpc.postMessage(JSON.stringify(m)); },
    addEventListener: function (t, fn) { if (t === 'message') sl.push(fn); }
  };
  window.__lpcDoStrony = function (m) { sl.forEach(function (fn) { try { fn({ data: m }); } catch (e) { console.error(e); } }); };
  document.addEventListener('DOMContentLoaded', function () {
    document.documentElement.dataset.system = 'linux';
    var a = document.querySelector('#autostart-wiersz span:last-child');
    if (a) a.textContent = 'Uruchamiaj LivePL Connect razem z systemem';
    var l = document.querySelector('.o-licencja p');
    if (l) l.textContent = 'Na Linuxie okno wyświetla WebKitGTK z systemu (licencja LGPL), a obraz ekranu pod Waylandem daje GStreamer z PipeWire.';
  });
})();'''

    def most(self):
        with open(os.path.join(FOLDER, 'okno', 'most.js'), encoding='utf-8') as f:
            kod = f.read()
        # przesuwanie okna przez stronę (WebKitGTK nie zna app-region); boki i dół: brzegi okna GTK
        return kod.replace("'__RODZAJ__'", "'lpc'").replace('__ROZMIAR__', 'true').replace('__PRZESUWANIE__', 'true')

    # ------------------------------------------------ most ze stroną

    def wiadomosc(self, _ucm, wynik):
        try:
            v = wynik.get_js_value() if hasattr(wynik, 'get_js_value') else wynik
            m = json.loads(v.to_string())
        except (ValueError, AttributeError):
            return
        if not isinstance(m, dict):
            return
        nazwa, arg = str(m.get('m', '')), m.get('a') or []
        try:
            w = self.obsluga(nazwa, arg)
            if 'id' in m:
                self.do_strony({'id': m['id'], 'w': w})
        except Exception as e:  # błąd jednego wywołania nie zamyka programu
            log('wywołanie %s: %r' % (nazwa, e))
            if 'id' in m:
                self.do_strony({'id': m['id'], 'blad': str(e)})

    def do_strony(self, m):
        if not self.webview:
            return
        kod = 'window.__lpcDoStrony(%s);' % json.dumps(m, ensure_ascii=False)
        if hasattr(self.webview, 'evaluate_javascript'):
            self.webview.evaluate_javascript(kod, -1, None, None, None, None, None)
        else:
            self.webview.run_javascript(kod, None, None, None)

    def wyslij(self, zdarzenie, dane):
        self.do_strony({'e': zdarzenie, 'd': dane})

    def decyzja(self, _wv, decyzja, rodzaj):
        # odnośniki do stron (O programie) otwiera przeglądarka systemu, okno zostaje przy index.html
        WebKit2 = self.WebKit2
        if rodzaj in (WebKit2.PolicyDecisionType.NAVIGATION_ACTION, WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION):
            uri = decyzja.get_navigation_action().get_request().get_uri()
            if uri and not uri.startswith('file:') and not uri.startswith('about:'):
                decyzja.ignore()
                if uri.startswith('https://') or uri.startswith('http://'):
                    self.otworz(uri)
                return True
        return False

    def otworz(self, uri):
        try:
            self.Gio.AppInfo.launch_default_for_uri(uri, None)
        except Exception as e:
            log('przeglądarka: %s' % e)
            subprocess.Popen(['xdg-open', uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def obsluga(self, nazwa, a):
        if nazwa == 'stan':
            s = self.stan_publiczny()
            s.update({'wersja': APP_VERSION, 'serwer': self.serwer, 'domyslnySerwer': DOMYSLNY_SERWER,
                      'aktualizacja': self.aktualizacja})
            s.update(self.stan_dostepu())
            return s
        if nazwa == 'stale-haslo':
            return self.ustaw_stale_haslo(str(a[0]) if a else '')
        if nazwa == 'stale-haslo-usun':
            return self.usun_stale_haslo()
        if nazwa == 'autostart':
            self.ust.d['autostart'] = bool(a and a[0] is True)
            self.ust.zapisz()
            zastosuj_autostart(self.ust.d['autostart'])
            return self.stan_dostepu()
        if nazwa == 'kopiuj':
            schowek = self.Gtk.Clipboard.get(self.Gdk.SELECTION_CLIPBOARD)
            schowek.set_text(str(a[0]) if a and str(a[0]) else ' ', -1)
            schowek.store()
            return True
        if nazwa == 'nowe-id':
            return self.nowe_id()
        if nazwa == 'nowe-haslo':
            if self.host is None:
                self.uruchom_hosta()
                return None
            self.szybki_restart = True
            self.host_info = None
            self.ustaw_status('laczenie')
            self.zatrzymaj_hosta()
            return None
        if nazwa == 'ustaw-serwer':
            adres = (str(a[0]) if a else '').strip()
            if adres and not re.match(r'^wss?://[^\s/]+', adres, re.I):
                return {'ok': False, 'blad': 'Adres musi zaczynać się od wss:// albo ws://'}
            if adres and adres != DOMYSLNY_SERWER:
                self.ust.d['serwer'] = adres
            else:
                self.ust.d.pop('serwer', None)
            self.ust.zapisz()
            self.restart_hosta()
            return {'ok': True, 'serwer': self.serwer}
        if nazwa == 'ostatnie':
            return self.ust.d.get('ostatnie')
        if nazwa == 'ostatnie-zapisz':
            czyste = czyste_ostatnie(a[0] if a else None)
            if czyste is None:
                return False
            self.ust.d['ostatnie'] = czyste
            return self.ust.zapisz()
        if nazwa == 'sprawdz-aktualizacje':
            self.sprawdz_aktualizacje(True)
            return None
        if nazwa == 'aktualizuj':
            # na Linuxie nową wersję pobiera się z app.livepl.eu (pakiet .deb albo AppImage)
            self.otworz(STRONA_POBIERANIA)
            return None
        if nazwa == 'sesja':
            self.sesja_kontrolera = bool(a and a[0] is True)
            return None
        if nazwa == 'przegladarka':
            cyfry = re.sub(r'\D', '', str(a[0]) if a else '')[:9]
            self.otworz(adres_strony(self.serwer) + ('?id=' + cyfry if len(cyfry) == 9 else ''))
            return None
        if nazwa == 'okno':
            self.steruj(str(a[0]) if a else '')
            return None
        if nazwa == 'okno-przesun':
            self.przesun()
            return None
        if nazwa == 'okno-krawedz':
            self.krawedz(str(a[0]) if a else 'n')
            return None
        raise ValueError('nieznane wywołanie: ' + nazwa)

    # ------------------------------------------------ okno

    def wskaznik(self):
        Gdk = self.Gdk
        seat = Gdk.Display.get_default().get_default_seat()
        _, x, y = seat.get_pointer().get_position()
        return x, y

    def przesun(self):
        if self.stan_okna['pelny']:
            return
        x, y = self.wskaznik()
        self.okno.begin_move_drag(1, x, y, self.Gtk.get_current_event_time())

    def krawedz(self, kierunek):
        Gdk = self.Gdk
        e = {'n': Gdk.WindowEdge.NORTH, 'nw': Gdk.WindowEdge.NORTH_WEST, 'ne': Gdk.WindowEdge.NORTH_EAST}.get(kierunek, Gdk.WindowEdge.NORTH)
        x, y = self.wskaznik()
        self.okno.begin_resize_drag(e, 1, x, y, self.Gtk.get_current_event_time())

    def steruj(self, co):
        if co == 'min':
            self.schowaj_do_tla() if self.tray is not None or self.Tray is not None else self.okno.iconify()
        elif co == 'max' and not self.stan_okna['pelny']:
            self.okno.unmaximize() if self.stan_okna['max'] else self.okno.maximize()
        elif co == 'pelny':
            self.okno.unfullscreen() if self.stan_okna['pelny'] else self.okno.fullscreen()
        elif co == 'zamknij':
            self.okno.close()

    def zmiana_stanu(self, _okno, zd):
        Gdk = self.Gdk
        s = zd.new_window_state
        self.stan_okna = {'max': bool(s & Gdk.WindowState.MAXIMIZED), 'pelny': bool(s & Gdk.WindowState.FULLSCREEN)}
        self.wyslij('okno-stan', self.stan_okna)
        return False

    def zamykanie(self, *_):
        if not self.konczenie and self.dostep_bez_obslugi:
            self.schowaj_do_tla()
            return True
        self.zakoncz()
        return True

    def pokaz_okno(self):
        if not self.okno:
            return
        self.okno.deiconify()
        self.okno.show()
        self.okno.present()
        if self.tray is not None and not self.dostep_bez_obslugi:
            self.GLib.timeout_add(50, self.usun_tray)

    def utworz_tray(self):
        if self.tray is not None or self.Tray is None:
            return
        Gtk = self.Gtk
        try:
            t = self.Tray.Indicator.new('livepl-connect', 'livepl-connect', self.Tray.IndicatorCategory.APPLICATION_STATUS)
            ikona = os.path.join(FOLDER, 'assets', 'icon.png')
            if os.path.exists(ikona):
                t.set_icon_full(ikona, APP_NAME)
            t.set_title(APP_NAME)
            menu = Gtk.Menu()
            otworz = Gtk.MenuItem(label='Otwórz LivePL Connect')
            otworz.connect('activate', lambda *_: self.pokaz_okno())
            zakoncz = Gtk.MenuItem(label='Zakończ (komputer przestanie być dostępny)')
            zakoncz.connect('activate', lambda *_: self.zakoncz())
            self.tray_info = Gtk.MenuItem(label=APP_NAME)
            self.tray_info.set_sensitive(False)
            for el in (self.tray_info, Gtk.SeparatorMenuItem(), otworz, Gtk.SeparatorMenuItem(), zakoncz):
                menu.append(el)
            menu.show_all()
            t.set_menu(menu)
            t.set_secondary_activate_target(otworz)
            t.set_status(self.Tray.IndicatorStatus.ACTIVE)
            self.tray = t
            self.odswiez_tray()
        except Exception as e:
            log('ikona przy zegarze: %s' % e)
            self.tray = None

    def usun_tray(self):
        if self.tray is not None and not self.dostep_bez_obslugi and self.okno.get_visible():
            self.tray.set_status(self.Tray.IndicatorStatus.PASSIVE)
            self.tray = None
        return False

    def odswiez_tray(self):
        if self.tray is None:
            return
        t = APP_NAME
        if self.host_info:
            t += ' · ID ' + re.sub(r'(\d{3})(?=\d)', r'\1 ', self.host_info['id'])
        if self.dostep_bez_obslugi:
            t += ' · dostęp bez obsługi'
        self.tray_info.set_label(t)

    def schowaj_do_tla(self, podpowiedz=True):
        self.utworz_tray()
        if self.tray is None and not self.dostep_bez_obslugi:
            self.okno.iconify()  # bez ikony przy zegarze zwykła minimalizacja
            return
        self.odswiez_tray()
        self.okno.hide()
        if not podpowiedz or self.pokazano_info_tla:
            return
        self.pokazano_info_tla = True
        if self.dostep_bez_obslugi:
            self.powiadom('LivePL Connect działa w tle', 'Ten komputer jest dostępny po ID i stałym haśle.' +
                          (' Ikona LivePL Connect jest na górnym pasku, przy zegarze.' if self.tray is not None
                           else ' Okno otworzysz z menu programów.'))
        elif not self.ust.d.get('podpowiedzZegar'):
            self.ust.d['podpowiedzZegar'] = True
            self.ust.zapisz()
            self.powiadom('LivePL Connect jest przy zegarze', 'Kliknij ikonę LivePL Connect na górnym pasku, żeby otworzyć okno.')

    def powiadom(self, tytul, tekst):
        try:
            n = self.Gio.Notification.new(tytul)
            n.set_body(tekst)
            self.gapp.send_notification('lpc', n)
        except Exception as e:
            log('powiadomienie: %s' % e)

    def zakoncz(self, *_):
        if self.konczenie:
            return False
        self.konczenie = True
        self.zatrzymaj_hosta()
        if self.plik_id:
            try:
                os.remove(self.plik_id)
            except OSError:
                pass
        if self.tray is not None:
            self.tray.set_status(self.Tray.IndicatorStatus.PASSIVE)
        self.gapp.quit()
        return False

    # ------------------------------------------------ stan

    @property
    def serwer(self):
        e = os.environ.get('CONNECT_SERVER')
        return e or self.ust.tekst('serwer') or DOMYSLNY_SERWER

    @property
    def dostep_bez_obslugi(self):
        h = self.ust.d.get('staleHaslo')
        return isinstance(h, dict) and bool(h.get('skrot'))

    def stan_publiczny(self):
        return {'stan': self.status['stan'], 'komunikat': self.status.get('komunikat', ''),
                'id': self.host_info['id'] if self.host_info else None,
                'haslo': self.host_info['pass'] if self.host_info else None}

    def stan_dostepu(self):
        return {'staleHaslo': self.dostep_bez_obslugi, 'autostart': bool(self.ust.d.get('autostart')), 'dev': DEV}

    def ustaw_status(self, stan, komunikat=None):
        self.status = {'stan': stan}
        if komunikat is not None:
            self.status['komunikat'] = komunikat
        self.wyslij('status', self.stan_publiczny())

    def ustaw_stale_haslo(self, h):
        blad = sprawdz_stale_haslo(h)
        if blad:
            return {'ok': False, 'blad': blad}
        s = skrot_hasla(h)
        s['ustawiono'] = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.') + '000Z'
        self.ust.d['staleHaslo'] = s
        # bez startu z systemem stałe hasło nie przetrwa ponownego uruchomienia komputera
        self.ust.d.setdefault('autostart', True)
        self.ust.zapisz()
        zastosuj_autostart(bool(self.ust.d.get('autostart')))
        self.restart_hosta()
        self.utworz_tray()
        log('stałe hasło: ustawione')
        w = self.stan_dostepu()
        w['ok'] = True
        return w

    def usun_stale_haslo(self):
        self.ust.d.pop('staleHaslo', None)
        self.ust.zapisz()
        self.restart_hosta()
        self.pokaz_okno()
        if self.tray is not None:
            self.tray.set_status(self.Tray.IndicatorStatus.PASSIVE)
            self.tray = None
        log('stałe hasło: usunięte')
        w = self.stan_dostepu()
        w['ok'] = True
        return w

    def nowe_id(self):
        stare = {k: self.ust.d[k] for k in ('id', 'kluczId') if k in self.ust.d}
        for k in stare:
            del self.ust.d[k]
        if not self.ust.zapisz():
            self.ust.d.update(stare)
            return {'ok': False, 'blad': 'Nie mogę zapisać ustawień, więc ID zostaje bez zmian.'}
        log('ID: nowe na życzenie')
        self.host_info = None
        self.ustaw_status('laczenie')
        self.restart_hosta()
        return {'ok': True}

    # ------------------------------------------------ pomocnik (livepl-connect-host)

    def uruchom_hosta(self):
        exe = os.path.join(FOLDER, 'livepl-connect-host')
        if not os.access(exe, os.X_OK):
            self.ustaw_status('blad', 'Brakuje pomocnika livepl-connect-host. Zainstaluj LivePL Connect ponownie.')
            return
        katalog = os.environ.get('XDG_RUNTIME_DIR') or tempfile.gettempdir()
        self.plik_id = os.path.join(katalog, 'livepl-connect-%d.json' % os.getpid())
        try:
            os.remove(self.plik_id)
        except OSError:
            pass
        self.host_info = None
        self.ustaw_status('laczenie')
        arg = [exe, '-server', self.serwer, '-idfile', self.plik_id, '-portaltoken', os.path.join(DANE, 'portal-token')]
        i = self.ust.tekst('id')
        if i and re.fullmatch(r'\d{9}', i):
            arg += ['-id', i]
        log('host: start ' + ' '.join(arg[1:]))
        env = dict(os.environ)
        env.pop('LPC_STALE_HASLO', None)
        env.pop('LPC_KLUCZ_ID', None)
        if self.dostep_bez_obslugi:
            h = self.ust.d['staleHaslo']
            env['LPC_STALE_HASLO'] = '$'.join(['pbkdf2-sha256', str(h.get('iteracje')), str(h.get('sol')), str(h.get('skrot'))])
        klucz = klucz_id_dla(self.ust, self.serwer)
        if klucz:
            env['LPC_KLUCZ_ID'] = klucz
        try:
            p = subprocess.Popen(arg, env=env, cwd=katalog, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
                                 preexec_fn=_umrzyj_z_rodzicem)
        except OSError as e:
            log('host: błąd uruchomienia %s' % e)
            self.ustaw_status('blad', 'Nie mogę uruchomić pomocnika livepl-connect-host.')
            self.GLib.timeout_add(3000, self.restart_po_czasie)
            return
        self.host = p
        threading.Thread(target=self.czytaj_wyjscie, args=(p,), daemon=True).start()
        threading.Thread(target=self.czytaj_bledy, args=(p,), daemon=True).start()

        def milczy():
            if self.host is p and self.host_info is None:
                self.ustaw_status('blad', 'Nie mogę połączyć się z serwerem. Sprawdzam dalej…')
            return False
        self.GLib.timeout_add(15000, milczy)

    def czytaj_wyjscie(self, p):
        for linia in p.stdout:
            self.GLib.idle_add(self.linia_hosta, p, linia)
        kod = p.wait()
        self.GLib.idle_add(self.koniec_hosta, p, kod)

    def czytaj_bledy(self, p):
        for linia in p.stderr:
            linia = linia.strip()
            if linia:
                log('host: ' + linia)

    def linia_hosta(self, p, t):
        if p is not self.host:
            return False
        if 'STATUS online' in t and self.host_info is not None:
            self.ustaw_status('online')
        if 'STATUS offline' in t:
            self.ustaw_status('laczenie')
        m = re.search(r'SESSIONS (\d+)', t)
        if m:
            self.sesje_hosta = int(m.group(1))
            log('host: połączonych osób %d' % self.sesje_hosta)
        return False

    def koniec_hosta(self, p, kod):
        log('host: koniec %s' % kod)
        if self.host is p:
            self.host = None
            self.sesje_hosta = 0
        if self.konczenie:
            return False
        zaraz = self.szybki_restart
        self.szybki_restart = False
        self.GLib.timeout_add(800 if zaraz else 3000, self.restart_po_czasie)
        return False

    def restart_po_czasie(self):
        if not self.konczenie and self.host is None:
            self.uruchom_hosta()
        return False

    def zatrzymaj_hosta(self):
        p = self.host
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass

    def restart_hosta(self):
        self.szybki_restart = True
        if self.host is not None:
            self.zatrzymaj_hosta()
        else:
            self.uruchom_hosta()

    def obserwuj_plik_id(self):
        if self.konczenie:
            return False
        if not self.plik_id:
            return True
        try:
            with open(self.plik_id, encoding='utf-8') as f:
                j = json.load(f)
        except (OSError, ValueError):
            return True
        i, haslo = str(j.get('id', '')), str(j.get('pass', ''))
        if not re.fullmatch(r'\d{9}', i) or not haslo:
            return True
        if self.host_info and self.host_info['id'] == i and self.host_info['pass'] == haslo:
            return True
        self.host_info = {'id': i, 'pass': haslo}
        log('host: gotowy, ID ' + i)
        if self.ust.tekst('id') != i:
            self.ust.d['id'] = i
            self.ust.zapisz()
        self.ustaw_status('online')
        self.odswiez_tray()
        return True

    # ------------------------------------------------ aktualizacje

    def sprawdz_aktualizacje(self, reczne):
        if DEV:
            if reczne:
                self.wyslij('aktualizacja', {'stan': 'dev', 'komunikat': 'Aktualizacje działają w zainstalowanej wersji.'})
            return False
        if reczne:
            self.wyslij('aktualizacja', {'stan': 'sprawdzam'})
        threading.Thread(target=self._sprawdz, args=(reczne,), daemon=True).start()
        return False

    def _sprawdz(self, reczne):
        # wersja na Linuxa w polu "linux" pliku wersja.json (instalatory Windows są w polach głównych)
        try:
            z = urllib.request.Request(AKTUALIZACJE + 'wersja.json?t=%d' % int(time.time()),
                                       headers={'User-Agent': 'LivePL-Connect/%s (Linux)' % APP_VERSION, 'Cache-Control': 'no-cache'})
            with urllib.request.urlopen(z, timeout=30) as o:
                w = json.loads(o.read(200_000).decode('utf-8'))
            lin = w.get('linux') if isinstance(w, dict) else None
            if isinstance(lin, dict) and porownaj(lin.get('wersja'), APP_VERSION) > 0:
                a = {'wersja': str(lin.get('wersja')), 'opis': str(lin.get('opis') or ''), 'plik': '', 'sha256': ''}
                self.GLib.idle_add(self._dostepna, a)
            elif reczne:
                self.GLib.idle_add(self.wyslij, 'aktualizacja', {'stan': 'aktualna'})
        except Exception as e:
            log('aktualizacje: %s' % e)
            if reczne:
                self.GLib.idle_add(self.wyslij, 'aktualizacja', {'stan': 'blad', 'komunikat': 'Nie udało się sprawdzić aktualizacji.'})

    def _dostepna(self, a):
        self.aktualizacja = a
        self.wyslij('aktualizacja', dict(a, stan='dostepna'))
        return False


def _umrzyj_z_rodzicem():
    """Pomocnik kończy się razem z oknem, także po jego awarii (PR_SET_PDEATHSIG)."""
    try:
        ctypes.CDLL('libc.so.6', use_errno=True).prctl(1, signal.SIGTERM)
    except OSError:
        pass


if __name__ == '__main__':
    sys.exit(main())
