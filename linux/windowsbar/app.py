"""Punto de entrada: una sola instancia que gestiona una barra por monitor."""

import glob
import locale
import logging
import os
import signal

from . import gi_versions  # noqa: F401  (debe ir antes que gi.repository)
from gi.repository import Gdk, Gio, GLib, Gtk

from .bar import Bar
from .settings import Settings
from .shell import NativeShell, sync_autostart
from .startmenu import StartMenu
from .sysicons import BatteryBackend, BrightnessBackend, NetworkBackend, VolumeBackend
from .tasks import TaskModel
from .tray import TrayManager
from .util import PACKAGE_DIR, app_info, log

APP_ID = "org.windowsbar.Linux"


class WindowsBarApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.started = False
        self.bars = []
        self.settings_window = None
        self._rebuild_id = 0
        for name, arg, desc in (
            ("start-menu", GLib.OptionArg.NONE, "Abre o cierra el menú Inicio"),
            ("settings", GLib.OptionArg.NONE, "Abre la configuración"),
            ("quit", GLib.OptionArg.NONE, "Cierra WindowsBar (y restaura el escritorio)"),
            ("restore", GLib.OptionArg.NONE, "Restaura el panel de Xfce y la tecla Super, aunque WindowsBar no esté en marcha"),
            ("keep-desktop", GLib.OptionArg.NONE, "No toca el panel de Xfce ni los atajos (desarrollo)"),
            ("exit-after", GLib.OptionArg.INT, "Sale tras N segundos (pruebas)"),
            ("debug", GLib.OptionArg.NONE, "Mensajes de depuración"),
        ):
            self.add_main_option(name, 0, GLib.OptionFlags.NONE, arg, desc, "N" if arg == GLib.OptionArg.INT else None)

    # -- Ciclo de vida --

    def do_startup(self):
        Gtk.Application.do_startup(self)
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
        css = Gtk.CssProvider()
        css.load_from_path(os.path.join(PACKAGE_DIR, "style.css"))
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_command_line(self, command_line):
        opts = command_line.get_options_dict().end().unpack()
        if "debug" in opts:
            logging.getLogger().setLevel(logging.DEBUG)
        if "restore" in opts or "quit" in opts:
            if self.started:
                self.quit()  # do_shutdown restaura el escritorio
            elif "restore" in opts:
                NativeShell(Settings.load()).release()
            return 0
        if not self.started:
            self._start(opts)
        if "start-menu" in opts:
            self.toggle_start_menu()
        if "settings" in opts:
            self.show_settings()
        return 0

    def _start(self, opts):
        self.started = True
        self.hold()
        self.settings = Settings.load()
        self._import_pins()

        self.tasks = TaskModel(self.settings)
        self.tray = TrayManager(self.settings)
        self.volume = VolumeBackend()
        self.network = NetworkBackend()
        self.battery = BatteryBackend()
        self.brightness = BrightnessBackend()
        self.start_menu = StartMenu(self)

        self.shell = NativeShell(self.settings)
        if "keep-desktop" not in opts:
            self.shell.take_over()
        sync_autostart(self.settings.start_with_session)

        self.rebuild_bars()
        display = Gdk.Display.get_default()
        display.connect("monitor-added", self.queue_rebuild)
        display.connect("monitor-removed", self.queue_rebuild)
        Gdk.Screen.get_default().connect("size-changed", self.queue_rebuild)

        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._on_signal)
        if opts.get("exit-after"):
            GLib.timeout_add_seconds(opts["exit-after"], self._on_signal)

    def _on_signal(self, *_):
        self.quit()
        return GLib.SOURCE_REMOVE

    def do_shutdown(self):
        if self.started:
            self.shell.release()
            self.volume.stop()
            for bar in self.bars:
                bar.destroy()
            self.bars = []
        Gtk.Application.do_shutdown(self)

    # -- Barras --

    def queue_rebuild(self, *_):
        if not self._rebuild_id:
            self._rebuild_id = GLib.timeout_add(500, self._rebuild_now)

    def _rebuild_now(self):
        self._rebuild_id = 0
        self.rebuild_bars()
        return False

    def rebuild_bars(self):
        self.start_menu.close_flyout()
        for bar in self.bars:
            bar.destroy()
        display = Gdk.Display.get_default()
        monitors = [display.get_monitor(i) for i in range(display.get_n_monitors())]
        if not self.settings.show_on_all_monitors:
            monitors = [display.get_primary_monitor() or monitors[0]]
        self.bars = [Bar(self, m) for m in monitors]

    def bar_at_pointer(self):
        display = Gdk.Display.get_default()
        _, x, y = display.get_default_seat().get_pointer().get_position()
        monitor = display.get_monitor_at_point(x, y)
        for bar in self.bars:
            if bar.monitor == monitor:
                return bar
        return self.bars[0] if self.bars else None

    def toggle_start_menu(self, bar=None):
        bar = bar or self.bar_at_pointer()
        if bar is None:
            return
        align = "screen-center" if self.settings.center_tasks else "left"
        self.start_menu.toggle(bar, None if align == "screen-center" else bar.start_button, align)

    # -- Configuración --

    def show_settings(self):
        from .settings_window import SettingsWindow
        if self.settings_window is None:
            self.settings_window = SettingsWindow(self)
            self.settings_window.connect("destroy", lambda *_: setattr(self, "settings_window", None))
        self.settings_window.present()

    def apply_settings(self):
        self.settings.save()
        sync_autostart(self.settings.start_with_session)
        if self.shell.active:
            self.shell.sync()
        self.queue_rebuild()

    def _import_pins(self):
        """La primera vez, importa las apps ancladas al dock de Xfce (docklike) o a sus lanzadores."""
        s = self.settings
        if s.pins_imported:
            return
        pins = []
        panel_dir = os.path.join(GLib.get_user_config_dir(), "xfce4", "panel")
        for rc in sorted(glob.glob(os.path.join(panel_dir, "docklike-*.rc"))):
            with open(rc, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith("pinned="):
                        pins += [p for p in line.strip()[7:].split(";") if p]
        if not pins:  # sin dock: los lanzadores del panel
            pins = sorted(glob.glob(os.path.join(panel_dir, "launcher-*", "*.desktop")))
        if not pins:
            pins = ["thunar", "firefox", "xfce4-terminal"]
        result = []
        for pin in pins:
            if os.path.isabs(pin):
                # Los lanzadores del panel son copias: se busca la app original por su ejecutable.
                try:
                    copy = Gio.DesktopAppInfo.new_from_filename(pin)
                except TypeError:
                    copy = None
                exe = copy.get_executable() if copy else None
                info = next((a for a in Gio.AppInfo.get_all()
                             if exe and isinstance(a, Gio.DesktopAppInfo) and a.get_executable() == exe), None)
            else:
                info = app_info(pin)
            if info is not None and info.get_id() and info.get_id() not in result:
                result.append(info.get_id())
        s.pinned_apps = result
        s.pins_imported = True
        s.save()
        log.info("Apps ancladas importadas: %s", ", ".join(result))


def main(argv):
    locale.setlocale(locale.LC_ALL, "")
    logging.basicConfig(level=logging.INFO, format="windowsbar: %(levelname)s: %(message)s")
    if os.environ.get("XDG_SESSION_TYPE") == "wayland":
        log.warning("WindowsBar necesita una sesión X11; en Wayland no puede gestionar las ventanas.")
    Gdk.set_allowed_backends("x11")
    return WindowsBarApp().run(argv)
