"""Ventana de configuración."""

from gi.repository import Gtk

from .shell import is_installed

SECTIONS = [
    ("General", [
        ("start_with_session", "Iniciar con la sesión",
         "Arranca WindowsBar al iniciar sesión (solo en la versión instalada)."),
        ("replace_native_panel", "Sustituir el panel de Xfce",
         "Cierra xfce4-panel mientras WindowsBar está en marcha y lo devuelve al salir."),
        ("super_opens_start", "La tecla Super abre Inicio",
         "Mientras WindowsBar está en marcha, Super abre su menú Inicio."),
        ("auto_hide", "Ocultar automáticamente la barra de tareas", ""),
        ("center_tasks", "Alinear al centro", "Como en Windows 11. Si no, a la izquierda."),
        ("magnify_task_icons", "Ampliar los iconos al pasar el ratón",
         "Los iconos de las apps crecen bajo el ratón sin salirse de la barra."),
    ]),
    ("Varios monitores", [
        ("show_on_all_monitors", "Mostrar la barra en todos los monitores", ""),
        ("show_tasks_on_all_bars", "Mostrar todas las ventanas en cada barra",
         "Si no, cada barra muestra solo las ventanas de su monitor."),
    ]),
    ("Elementos de la barra", [
        ("show_search", "Búsqueda", ""),
        ("show_clock_seconds", "Segundos en el reloj", ""),
        ("show_desktop_button", "Mostrar escritorio", "Franja en el extremo derecho."),
    ]),
]


class SettingsWindow(Gtk.Window):
    def __init__(self, app):
        super().__init__(title="Configuración de WindowsBar")
        self.app = app
        self.set_default_size(560, 640)
        self.set_icon_name("preferences-desktop")
        self.get_style_context().add_class("settings-window")

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.content.set_margin_start(24)
        self.content.set_margin_end(24)
        self.content.set_margin_top(16)
        self.content.set_margin_bottom(24)
        scroll.add(self.content)
        self.add(scroll)

        for title, rows in SECTIONS:
            self._section(title)
            for key, label, desc in rows:
                sensitive = key != "start_with_session" or is_installed()
                self._row(label, desc, getattr(app.settings, key),
                          lambda value, k=key: self._set(k, value), sensitive)

        self._section("Iconos de la bandeja")
        self.tray_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.content.pack_start(self.tray_box, False, False, 0)
        handler = app.tray.connect("changed", lambda *_: self._fill_tray())
        self.connect("destroy", lambda *_: app.tray.disconnect(handler))
        self._fill_tray()
        self.show_all()

    def _section(self, title):
        label = Gtk.Label(label=title, xalign=0)
        label.get_style_context().add_class("settings-section")
        self.content.pack_start(label, False, False, 0)

    def _row(self, label, desc, active, on_change, sensitive=True, parent=None):
        row = Gtk.Box(spacing=12)
        row.get_style_context().add_class("settings-card")
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.pack_start(Gtk.Label(label=label, xalign=0), False, False, 0)
        if desc:
            d = Gtk.Label(label=desc, xalign=0)
            d.set_line_wrap(True)
            d.get_style_context().add_class("dim-label")
            texts.pack_start(d, False, False, 0)
        switch = Gtk.Switch()
        switch.set_active(active)
        switch.set_valign(Gtk.Align.CENTER)
        switch.connect("notify::active", lambda sw, _p: on_change(sw.get_active()))
        row.pack_start(texts, True, True, 0)
        row.pack_end(switch, False, False, 0)
        row.set_sensitive(sensitive)
        (parent or self.content).pack_start(row, False, False, 0)

    def _set(self, key, value):
        setattr(self.app.settings, key, value)
        self.app.apply_settings()

    def _fill_tray(self):
        for child in self.tray_box.get_children():
            child.destroy()
        tray = self.app.tray
        icons = tray.icons()
        if not icons:
            self.tray_box.pack_start(Gtk.Label(label="No hay iconos en la bandeja.", xalign=0), False, False, 0)
        for proxy in icons:
            icon_id = tray.icon_id(proxy)
            self._row(icon_id, "Mostrar en la barra de tareas", not tray.is_hidden(proxy),
                      lambda value, i=icon_id: tray.set_hidden(i, not value), parent=self.tray_box)
        self.tray_box.show_all()
