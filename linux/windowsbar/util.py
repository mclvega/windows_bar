"""Utilidades compartidas: lanzar procesos y apps, iconos, menús y temporizadores."""

import logging
import os
import shutil
import subprocess
import unicodedata

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk

log = logging.getLogger("windowsbar")

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))

# Salida de herramientas como pactl sin traducir, para poder analizarla.
C_ENV = dict(os.environ, LC_ALL="C")


def die_with_parent():
    """preexec_fn: el hijo recibe SIGTERM si WindowsBar termina, aunque sea de golpe."""
    import ctypes
    import signal
    PR_SET_PDEATHSIG = 1
    ctypes.CDLL("libc.so.6", use_errno=True).prctl(PR_SET_PDEATHSIG, signal.SIGTERM)


def spawn(argv):
    """Lanza un programa desacoplado de WindowsBar (sigue vivo si la barra se cierra)."""
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError as e:
        log.warning("No se pudo ejecutar %s: %s", argv, e)
        return False


def run(argv, timeout=3):
    """Ejecuta un comando y devuelve su salida, o None si falla."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=C_ENV)
    except (OSError, subprocess.SubprocessError) as e:
        log.debug("Falló %s: %s", argv, e)
        return None
    return r.stdout if r.returncode == 0 else None


def have(cmd):
    return shutil.which(cmd) is not None


def app_info(desktop_id):
    """DesktopAppInfo para un id ('thunar' o 'thunar.desktop'), o None si no existe."""
    if not desktop_id:
        return None
    if not desktop_id.endswith(".desktop"):
        desktop_id += ".desktop"
    try:
        return Gio.DesktopAppInfo.new(desktop_id)
    except (TypeError, GLib.Error):
        return None


def event_time(widget=None):
    """Marca de tiempo del evento actual o, si no hay, la hora del servidor X."""
    t = Gtk.get_current_event_time()
    if t:
        return t
    win = widget.get_window() if widget is not None else None
    if win is not None:
        try:
            from gi.repository import GdkX11
            return GdkX11.x11_get_server_time(win)
        except Exception:
            pass
    return 0


def launch(info, action=None, timestamp=None):
    ctx = Gdk.Display.get_default().get_app_launch_context()
    ctx.set_timestamp(timestamp if timestamp is not None else Gtk.get_current_event_time())
    try:
        if action:
            info.launch_action(action, ctx)
        else:
            info.launch([], ctx)
    except GLib.Error as e:
        log.warning("No se pudo abrir %s: %s", info.get_id(), e.message)


def fold(text):
    """Minúsculas y sin tildes, para buscar sin importar acentos."""
    text = unicodedata.normalize("NFD", text or "").casefold()
    return "".join(c for c in text if not unicodedata.combining(c))


def set_pixbuf(image, pixbuf, size, scale):
    """Muestra un pixbuf a `size` px lógicos, nítido en pantallas con escala."""
    if pixbuf is None:
        return False
    px = size * scale
    if pixbuf.get_width() != px or pixbuf.get_height() != px:
        pixbuf = pixbuf.scale_simple(px, px, GdkPixbuf.InterpType.BILINEAR)
    image.set_from_surface(Gdk.cairo_surface_create_from_pixbuf(pixbuf, scale, None))
    return True


def gicon_available(gicon, size):
    if gicon is None:
        return False
    return Gtk.IconTheme.get_default().lookup_by_gicon(gicon, size, 0) is not None


def first_icon(*names):
    theme = Gtk.IconTheme.get_default()
    for name in names:
        if theme.has_icon(name):
            return name
    return names[-1]


def icon_image(name, size):
    image = Gtk.Image.new_from_icon_name(name, Gtk.IconSize.BUTTON)
    image.set_pixel_size(size)
    return image


def menu_item(label, callback=None, icon=None, sensitive=True):
    item = Gtk.MenuItem()
    box = Gtk.Box(spacing=10)
    if icon is not None:
        img = icon if isinstance(icon, Gtk.Image) else icon_image(icon, 16)
        box.pack_start(img, False, False, 0)
    lbl = Gtk.Label(label=label, xalign=0)
    lbl.set_ellipsize(3)  # Pango.EllipsizeMode.END
    lbl.set_max_width_chars(48)
    box.pack_start(lbl, True, True, 0)
    item.add(box)
    item.set_sensitive(sensitive)
    if callback is not None:
        item.connect("activate", lambda *_: callback())
    return item


def popup_menu(menu, widget, event, bar=None, at_pointer=False):
    """Abre un menú encima de `widget` (la barra está abajo) y avisa a la barra mientras está abierto."""
    widget._wb_menu = menu  # mantiene viva la referencia mientras el menú está abierto
    if bar is not None:
        bar.popup_opened()
        menu.connect("deactivate", lambda *_: bar.popup_closed())
    menu.show_all()
    if at_pointer:
        menu.popup_at_pointer(event)
    else:
        menu.popup_at_widget(widget, Gdk.Gravity.NORTH, Gdk.Gravity.SOUTH, event)


class Debouncer:
    """Agrupa llamadas seguidas en una sola, `ms` milisegundos después de la primera."""

    def __init__(self, ms, fn):
        self.ms = ms
        self.fn = fn
        self._id = 0

    def __call__(self, *_):
        if not self._id:
            self._id = GLib.timeout_add(self.ms, self._fire)

    def _fire(self):
        self._id = 0
        self.fn()
        return False

    def cancel(self):
        if self._id:
            GLib.source_remove(self._id)
            self._id = 0
