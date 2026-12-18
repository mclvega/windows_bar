#!/usr/bin/env python3
"""Minimiza Remmina cuando lo pide la barra de Windows de la sesión remota.

Desde dentro de una sesión RDP el Windows no puede mandarle órdenes al equipo cliente, salvo por los
canales redirigidos. Por eso el botón "Minimizar escritorio remoto" de WindowsBar (versión Windows)
copia al portapapeles un texto que empieza por SIGNAL_PREFIX. Remmina pasa ese portapapeles al
Linux, este script lo ve y minimiza las ventanas de Remmina. Unos 2 s después, el Windows devuelve el
portapapeles a lo que tenía.

Pensado para X11 (en Wayland solo se avisa de los cambios del portapapeles a la app que tiene el foco).

Uso:
    remmina-minimizar.py               vigila el portapapeles (dejarlo corriendo)
    remmina-minimizar.py --instalar    arranca solo al iniciar sesión
    remmina-minimizar.py --desinstalar quita el arranque automático
"""

import os
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Wnck", "3.0")
from gi.repository import Gdk, GLib, Gtk, Wnck  # noqa: E402

# Tiene que coincidir con RemoteSessionService.MinimizeSignalPrefix de la versión Windows.
SIGNAL_PREFIX = "windowsbar:minimize-remmina:"
REMMINA_CLASS = "org.remmina.remmina"
AUTOSTART = os.path.join(GLib.get_user_config_dir(), "autostart", "remmina-minimizar.desktop")


class Listener:
    def __init__(self):
        self._last_signal = None
        self._clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        self._clipboard.connect("owner-change", self._on_owner_change)

    def _on_owner_change(self, clipboard, _event):
        # Al pedir el texto, Remmina lo trae del Windows en ese momento: hay que hacerlo antes de que
        # el Windows devuelva el portapapeles a lo que tenía.
        clipboard.request_text(self._on_text)

    def _on_text(self, _clipboard, text):
        if not text or not text.startswith(SIGNAL_PREFIX):
            return
        text = text.strip()
        # La misma señal puede llegar más de una vez (Remmina vuelve a anunciarla); cada clic trae su
        # propia marca de tiempo.
        if text == self._last_signal:
            return
        self._last_signal = text
        minimize_remmina()


def is_remmina(window):
    names = (window.get_class_group_name() or "", window.get_class_instance_name() or "")
    return any(name.lower() == REMMINA_CLASS for name in names)


def minimize_remmina():
    screen = Wnck.Screen.get_default()
    screen.force_update()
    windows = [w for w in screen.get_windows()
               if w.get_window_type() == Wnck.WindowType.NORMAL and is_remmina(w) and not w.is_minimized()]
    if not windows:
        print("Señal recibida, pero no hay ventanas de Remmina que minimizar.", file=sys.stderr)
        return
    for window in windows:
        window.minimize()
    print(f"Minimizadas {len(windows)} ventana(s) de Remmina.", file=sys.stderr)


def install():
    os.makedirs(os.path.dirname(AUTOSTART), exist_ok=True)
    script = os.path.realpath(__file__)
    with open(AUTOSTART, "w", encoding="utf-8") as f:
        f.write(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Minimizar Remmina desde WindowsBar\n"
            "Comment=Minimiza Remmina cuando lo pide la barra de Windows de la sesión remota\n"
            f'Exec=/usr/bin/env python3 "{script}"\n'
            "X-GNOME-Autostart-enabled=true\n"
            "NoDisplay=true\n"
        )
    print(f"Arranque automático creado: {AUTOSTART}")


def uninstall():
    try:
        os.remove(AUTOSTART)
        print(f"Arranque automático eliminado: {AUTOSTART}")
    except FileNotFoundError:
        print("No estaba instalado.")


def main(argv):
    if "--instalar" in argv:
        install()
        return 0
    if "--desinstalar" in argv:
        uninstall()
        return 0
    if len(argv) > 1:
        print(__doc__)
        return 2

    if os.environ.get("XDG_SESSION_TYPE") == "wayland":
        print("Aviso: en Wayland puede que no se detecte la señal mientras Remmina tenga el foco.",
              file=sys.stderr)
    Gtk.init(None)
    Listener()
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, 2, Gtk.main_quit)   # SIGINT
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, 15, Gtk.main_quit)  # SIGTERM
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
