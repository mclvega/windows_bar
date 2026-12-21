"""Configuración persistente en ~/.config/windowsbar/settings.json."""

import json
import os
from dataclasses import asdict, dataclass, field, fields

from .util import log

CONFIG_HOME = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
CONFIG_DIR = os.path.join(CONFIG_HOME, "windowsbar")
SETTINGS_PATH = os.path.join(CONFIG_DIR, "settings.json")


@dataclass
class Settings:
    # ---- General ----
    start_with_session: bool = True
    # Cierra xfce4-panel mientras WindowsBar está en marcha y lo devuelve al salir.
    replace_native_panel: bool = True
    # La tecla Super abre el Inicio de WindowsBar en lugar del menú Whisker.
    super_opens_start: bool = True
    auto_hide: bool = False
    # True: apps centradas (Windows 11). False: alineadas a la izquierda.
    center_tasks: bool = True
    # Los iconos de las apps se amplían bajo el ratón (como un dock, sin salirse de la barra).
    magnify_task_icons: bool = True
    # Los iconos de la barra se pueden reordenar arrastrándolos (las ancladas guardan su orden).
    drag_to_reorder: bool = False

    # ---- Varios monitores ----
    show_on_all_monitors: bool = True
    show_tasks_on_all_bars: bool = True

    # ---- Elementos de la barra ----
    show_search: bool = True
    show_clock_seconds: bool = False
    show_desktop_button: bool = True

    # ---- Datos ----
    pinned_apps: list = field(default_factory=list)   # ids .desktop anclados a la barra
    pins_imported: bool = False
    start_pins: list = field(default_factory=list)    # ids .desktop anclados al Inicio
    start_pins_initialized: bool = False
    # Iconos de bandeja en el panel «^». nm-applet duplicaría el icono de red propio.
    tray_hidden: list = field(default_factory=lambda: ["nm-applet"])

    # Estado del escritorio antes de que WindowsBar lo cambiara, para restaurarlo
    # (también tras un cierre inesperado, con `windowsbar --restore`).
    saved_state: dict = field(default_factory=dict)

    @classmethod
    def load(cls):
        data = {}
        try:
            with open(SETTINGS_PATH, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log.warning("Configuración ilegible, se usan valores por defecto: %s", e)
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        tmp = SETTINGS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, indent=2, ensure_ascii=False)
        os.replace(tmp, SETTINGS_PATH)
