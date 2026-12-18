"""Integración con el escritorio Xfce: panel nativo, tecla Super, bandeja e inicio con la sesión.

Todo lo que se cambia se apunta antes en `Settings.saved_state`, de modo que al salir
(o con `windowsbar --restore` tras un cierre inesperado) el escritorio queda como estaba.
"""

import glob
import os
import shutil
import subprocess
import sys

from gi.repository import Gio, GLib

from .settings import CONFIG_HOME
from .util import PACKAGE_DIR, die_with_parent, log, run, spawn

SHORTCUTS_CHANNEL = "xfce4-keyboard-shortcuts"
SUPER_PROP = "/commands/custom/Super_L"

DATA_HOME = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
INSTALL_DIR = os.path.join(DATA_HOME, "windowsbar")
INSTALL_BIN = os.path.expanduser("~/.local/bin/windowsbar")
AUTOSTART_PATH = os.path.join(CONFIG_HOME, "autostart", "windowsbar.desktop")


# ---------------------------------------------------------------------------
# Cómo volver a invocar WindowsBar

def is_installed():
    """Las ejecuciones desde el repositorio son de desarrollo: no se registran en el inicio."""
    return os.path.realpath(PACKAGE_DIR).startswith(os.path.realpath(INSTALL_DIR) + os.sep)


def launcher_argv(*args):
    if is_installed() and os.path.exists(INSTALL_BIN):
        base = [INSTALL_BIN]
    else:
        base = ["env", "PYTHONPATH=" + os.path.dirname(PACKAGE_DIR), sys.executable, "-m", "windowsbar"]
    return base + list(args)


def launcher_command(*args):
    return " ".join(GLib.shell_quote(a) for a in launcher_argv(*args))


# ---------------------------------------------------------------------------
# xfconf

def xfconf_get(channel, prop):
    out = run(["xfconf-query", "-c", channel, "-p", prop])
    return out.strip() if out is not None else None


def xfconf_set(channel, prop, value):
    run(["xfconf-query", "-c", channel, "-p", prop, "-n", "-t", "string", "-s", value])


def xfconf_reset(channel, prop):
    run(["xfconf-query", "-c", channel, "-p", prop, "-r"])


# ---------------------------------------------------------------------------
# Panel de Xfce

def panel_running():
    return run(["pgrep", "-x", "xfce4-panel"]) is not None


def quit_panel():
    # --quit cierra el panel de forma ordenada; la sesión no lo reinicia.
    run(["xfce4-panel", "--quit"], timeout=10)


def start_panel():
    spawn(["xfce4-panel"])


# ---------------------------------------------------------------------------
# Bandeja: los iconos StatusNotifier (KDE/AppIndicator) llegan a WindowsBar como
# iconos XApp a través de xapp-sn-watcher. Con el panel de Xfce en marcha, su
# bandeja ocupa ese papel; sin él, WindowsBar arranca el traductor.

class SnWatcher:
    NAME = "org.kde.StatusNotifierWatcher"

    def __init__(self):
        self.proc = None
        self.watch_id = 0
        self._spawn_id = 0

    def enable(self):
        if not self.watch_id:
            self.watch_id = Gio.bus_watch_name(Gio.BusType.SESSION, self.NAME,
                                               Gio.BusNameWatcherFlags.NONE, None, self._vanished)

    def disable(self):
        if self.watch_id:
            Gio.bus_unwatch_name(self.watch_id)
            self.watch_id = 0
        if self._spawn_id:
            GLib.source_remove(self._spawn_id)
            self._spawn_id = 0
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def _vanished(self, *_):
        if not self._spawn_id:
            self._spawn_id = GLib.timeout_add(500, self._spawn)

    def _spawn(self):
        self._spawn_id = 0
        if self.proc is not None and self.proc.poll() is None:
            return False
        paths = glob.glob("/usr/lib/*/xapps/xapp-sn-watcher") + glob.glob("/usr/libexec/xapps/xapp-sn-watcher")
        if not paths:
            log.warning("xapp-sn-watcher no está instalado: los iconos AppIndicator no aparecerán")
            return False
        # xapp-sn-watcher solo trabaja en los escritorios que tiene en su lista (Cinnamon, MATE).
        env = dict(os.environ, XDG_CURRENT_DESKTOP="X-Cinnamon")
        try:
            self.proc = subprocess.Popen([paths[0]], env=env, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         preexec_fn=die_with_parent)
        except OSError as e:
            log.warning("No se pudo arrancar xapp-sn-watcher: %s", e)
        return False


# ---------------------------------------------------------------------------

class NativeShell:
    """Aplica o deshace los cambios en el escritorio según la configuración."""

    def __init__(self, settings):
        self.settings = settings
        self.active = False
        self.watcher = SnWatcher()
        self._boot_checks = 0

    def take_over(self):
        self.active = True
        self.sync()
        # Al iniciar sesión el panel puede arrancar después que WindowsBar.
        GLib.timeout_add_seconds(2, self._boot_check)

    def release(self):
        self.active = False
        self.sync()

    def _boot_check(self):
        if not self.active:
            return False
        self._boot_checks += 1
        self.sync()
        return self._boot_checks < 30

    def sync(self):
        s = self.settings
        state = s.saved_state
        changed = False

        # --- Panel de Xfce ---
        if self.active and s.replace_native_panel:
            running = panel_running()
            if "panel_was_running" not in state or (running and not state["panel_was_running"]):
                state["panel_was_running"] = running
                changed = True
            if running:
                s.save()
                quit_panel()
            self.watcher.enable()
        elif "panel_was_running" in state:
            self.watcher.disable()
            was_running = state.pop("panel_was_running")
            changed = True
            if was_running and not panel_running():
                start_panel()

        # --- Tecla Super ---
        ours = launcher_command("--start-menu")
        if self.active and s.super_opens_start and shutil.which("xfconf-query"):
            if "super_l" not in state:
                current = xfconf_get(SHORTCUTS_CHANNEL, SUPER_PROP)
                state["super_l"] = None if current == ours else current
                changed = True
            if xfconf_get(SHORTCUTS_CHANNEL, SUPER_PROP) != ours:
                s.save()
                xfconf_set(SHORTCUTS_CHANNEL, SUPER_PROP, ours)
        elif "super_l" in state:
            previous = state.pop("super_l")
            changed = True
            if previous is None:
                xfconf_reset(SHORTCUTS_CHANNEL, SUPER_PROP)
            else:
                xfconf_set(SHORTCUTS_CHANNEL, SUPER_PROP, previous)

        if changed:
            s.save()


def sync_autostart(enabled):
    if not is_installed():
        return
    if enabled:
        os.makedirs(os.path.dirname(AUTOSTART_PATH), exist_ok=True)
        with open(AUTOSTART_PATH, "w", encoding="utf-8") as f:
            f.write("[Desktop Entry]\n"
                    "Type=Application\n"
                    "Name=WindowsBar\n"
                    "Comment=Barra de tareas estilo Windows 11\n"
                    f"Exec={launcher_command()}\n"
                    "Icon=start-here\n"
                    "X-GNOME-Autostart-enabled=true\n")
    elif os.path.exists(AUTOSTART_PATH):
        os.remove(AUTOSTART_PATH)
