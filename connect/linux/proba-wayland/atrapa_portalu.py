#!/usr/bin/env python3
# Atrapa portalu pulpitu (xdg-desktop-portal) do próby LivePL Connect pod Waylandem na Ubuntu GitHuba.
#
# Na prawdziwym pulpicie (GNOME, KDE) portal pokazuje okno „Udostępnić ekran i sterowanie?” i po zgodzie
# daje strumień PipeWire z obrazem ekranu oraz przyjmuje ruchy myszy i klawisze. Na GitHubie nie ma kogo
# zapytać, więc ta atrapa od razu „się zgadza”: odpowiada tak samo jak portal (te same metody, sygnały
# Response, uchwyt sesji, deskryptor PipeWire), jako strumień daje węzeł PipeWire z obrazem testowym
# (--wezel), a wszystkie wywołania zapisuje do pliku (--log, jeden JSON na wiersz) do sprawdzenia.
# Wymaga: python3-gi (Gio), działającej magistrali D-Bus sesji i PipeWire w $XDG_RUNTIME_DIR/pipewire-0.
import argparse
import json
import os
import socket
import sys

from gi.repository import Gio, GLib

ap = argparse.ArgumentParser()
ap.add_argument('--wezel', type=int, required=True, help='id węzła PipeWire z obrazem (Video/Source)')
ap.add_argument('--log', required=True)
ap.add_argument('--szer', type=int, default=1280)
ap.add_argument('--wys', type=int, default=720)
ap.add_argument('--token', default='lpc-test-token')
arg = ap.parse_args()

XML = '''<node>
 <interface name="org.freedesktop.portal.RemoteDesktop">
  <method name="CreateSession"><arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method>
  <method name="SelectDevices"><arg type="o" direction="in"/><arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method>
  <method name="Start"><arg type="o" direction="in"/><arg type="s" direction="in"/><arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method>
  <method name="NotifyPointerMotion"><arg type="o" direction="in"/><arg type="a{sv}" direction="in"/><arg type="d" direction="in"/><arg type="d" direction="in"/></method>
  <method name="NotifyPointerMotionAbsolute"><arg type="o" direction="in"/><arg type="a{sv}" direction="in"/><arg type="u" direction="in"/><arg type="d" direction="in"/><arg type="d" direction="in"/></method>
  <method name="NotifyPointerButton"><arg type="o" direction="in"/><arg type="a{sv}" direction="in"/><arg type="i" direction="in"/><arg type="u" direction="in"/></method>
  <method name="NotifyPointerAxisDiscrete"><arg type="o" direction="in"/><arg type="a{sv}" direction="in"/><arg type="u" direction="in"/><arg type="i" direction="in"/></method>
  <method name="NotifyKeyboardKeycode"><arg type="o" direction="in"/><arg type="a{sv}" direction="in"/><arg type="i" direction="in"/><arg type="u" direction="in"/></method>
  <method name="NotifyKeyboardKeysym"><arg type="o" direction="in"/><arg type="a{sv}" direction="in"/><arg type="i" direction="in"/><arg type="u" direction="in"/></method>
  <property name="AvailableDeviceTypes" type="u" access="read"/>
  <property name="version" type="u" access="read"/>
 </interface>
 <interface name="org.freedesktop.portal.ScreenCast">
  <method name="CreateSession"><arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method>
  <method name="SelectSources"><arg type="o" direction="in"/><arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method>
  <method name="Start"><arg type="o" direction="in"/><arg type="s" direction="in"/><arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method>
  <method name="OpenPipeWireRemote"><arg type="o" direction="in"/><arg type="a{sv}" direction="in"/><arg type="h" direction="out"/></method>
  <property name="AvailableSourceTypes" type="u" access="read"/>
  <property name="AvailableCursorModes" type="u" access="read"/>
  <property name="version" type="u" access="read"/>
 </interface>
</node>'''
SESJA_XML = '''<node><interface name="org.freedesktop.portal.Session">
 <method name="Close"/><signal name="Closed"><arg type="a{sv}"/></signal>
 <property name="version" type="u" access="read"/>
</interface></node>'''
PORTAL = Gio.DBusNodeInfo.new_for_xml(XML)
SESJA = Gio.DBusNodeInfo.new_for_xml(SESJA_XML).interfaces[0]
WLASCIWOSCI = {
    ('org.freedesktop.portal.RemoteDesktop', 'AvailableDeviceTypes'): 3,
    ('org.freedesktop.portal.RemoteDesktop', 'version'): 2,
    ('org.freedesktop.portal.ScreenCast', 'AvailableSourceTypes'): 1,
    ('org.freedesktop.portal.ScreenCast', 'AvailableCursorModes'): 3,
    ('org.freedesktop.portal.ScreenCast', 'version'): 5,
    ('org.freedesktop.portal.Session', 'version'): 1,
}
sesje = {}  # ścieżka sesji → id rejestracji


def zapisz(metoda, **dane):
    with open(arg.log, 'a', encoding='utf-8') as f:
        f.write(json.dumps(dict(m=metoda, **dane), ensure_ascii=False, default=str) + '\n')


def czyste(v):
    """Słownik a{sv} z D-Bus na zwykłe wartości do logu."""
    return {k: (x.unpack() if isinstance(x, GLib.Variant) else x) for k, x in (v or {}).items()}


def nadawca(s):
    return s.lstrip(':').replace('.', '_')


def odpowiedz(conn, sender, token, wyniki, kod=0):
    sciezka = '/org/freedesktop/portal/desktop/request/%s/%s' % (nadawca(sender), token)
    def wyslij():
        conn.emit_signal(sender, sciezka, 'org.freedesktop.portal.Request', 'Response',
                         GLib.Variant('(ua{sv})', (kod, wyniki)))
        return False
    GLib.idle_add(wyslij)  # jak portal: najpierw odpowiedź na wywołanie, potem sygnał Response
    return sciezka


def wywolanie_sesji(conn, sender, sciezka, iface, metoda, param, inv):
    zapisz('Session.' + metoda, sesja=sciezka)
    if sciezka in sesje:
        conn.unregister_object(sesje.pop(sciezka))
    inv.return_value(None)


def wlasciwosc(conn, sender, sciezka, iface, nazwa):
    return GLib.Variant('u', WLASCIWOSCI.get((iface, nazwa), 0))


def wywolanie(conn, sender, sciezka, iface, metoda, param, inv):
    a = param.unpack()
    krotko = iface.rsplit('.', 1)[-1] + '.' + metoda
    if metoda == 'CreateSession':
        opcje = a[0]
        s = '/org/freedesktop/portal/desktop/session/%s/%s' % (nadawca(sender), opcje.get('session_handle_token', 'sesja'))
        sesje[s] = conn.register_object(s, SESJA, wywolanie_sesji, wlasciwosc, None)
        zapisz(krotko, opcje=opcje, sesja=s)
        inv.return_value(GLib.Variant('(o)', (odpowiedz(conn, sender, opcje.get('handle_token', 't'), {'session_handle': GLib.Variant('s', s)}),)))
    elif metoda in ('SelectDevices', 'SelectSources'):
        zapisz(krotko, sesja=a[0], opcje=a[1])
        inv.return_value(GLib.Variant('(o)', (odpowiedz(conn, sender, a[1].get('handle_token', 't'), {}),)))
    elif metoda == 'Start':
        zapisz(krotko, sesja=a[0], okno=a[1], opcje=a[2])
        wyniki = {
            'devices': GLib.Variant('u', 3),
            'streams': GLib.Variant('a(ua{sv})', [(arg.wezel, {
                'size': GLib.Variant('(ii)', (arg.szer, arg.wys)),
                'position': GLib.Variant('(ii)', (0, 0)),
                'source_type': GLib.Variant('u', 1)})]),
            'restore_token': GLib.Variant('s', arg.token),
        }
        inv.return_value(GLib.Variant('(o)', (odpowiedz(conn, sender, a[2].get('handle_token', 't'), wyniki),)))
    elif metoda == 'OpenPipeWireRemote':
        zapisz(krotko, sesja=a[0])
        gniazdo = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        gniazdo.connect(os.path.join(os.environ['XDG_RUNTIME_DIR'], 'pipewire-0'))
        fdl = Gio.UnixFDList.new_from_array([os.dup(gniazdo.fileno())])
        gniazdo.close()
        inv.return_value_with_unix_fd_list(GLib.Variant('(h)', (0,)), fdl)
    elif metoda.startswith('Notify'):
        zapisz(krotko, sesja=a[0], arg=list(a[2:]))
        inv.return_value(None)
    else:
        inv.return_dbus_error('org.freedesktop.DBus.Error.UnknownMethod', metoda)


def magistrala(conn, _nazwa):
    for iface in PORTAL.interfaces:
        conn.register_object('/org/freedesktop/portal/desktop', iface, wywolanie, wlasciwosc, None)


def mam_nazwe(_conn, nazwa):
    zapisz('gotowa', nazwa=nazwa, wezel=arg.wezel)
    print('atrapa portalu gotowa, węzeł PipeWire %d' % arg.wezel, flush=True)


def bez_nazwy(_conn, nazwa):
    print('nie mogę zająć nazwy %s (działa prawdziwy portal?)' % nazwa, file=sys.stderr, flush=True)
    sys.exit(1)


Gio.bus_own_name(Gio.BusType.SESSION, 'org.freedesktop.portal.Desktop', Gio.BusNameOwnerFlags.REPLACE,
                 magistrala, mam_nazwe, bez_nazwy)
GLib.MainLoop().run()
