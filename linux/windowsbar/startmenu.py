"""Menú Inicio: búsqueda, apps ancladas, lista de todas las apps y botón de apagado."""

import os

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from .flyout import Flyout
from .util import app_info, fold, gicon_available, have, icon_image, launch, menu_item, spawn

# Apps que se proponen como ancladas al Inicio la primera vez, si están instaladas.
DEFAULT_START_PINS = [
    "xfce-settings-manager.desktop", "mintinstall.desktop", "mintupdate.desktop",
    "org.xfce.mousepad.desktop", "org.gnome.Calculator.desktop", "org.xfce.ristretto.desktop",
    "libreoffice-startcenter.desktop", "firefox.desktop", "thunderbird.desktop", "vlc.desktop",
    "org.xfce.taskmanager.desktop", "xfce4-taskmanager.desktop", "org.gnome.Software.desktop",
]


def app_gicon_image(app, size):
    gicon = app.get_icon()
    if gicon_available(gicon, size):
        image = Gtk.Image.new_from_gicon(gicon, Gtk.IconSize.DIALOG)
    else:
        image = Gtk.Image.new_from_icon_name("application-x-executable", Gtk.IconSize.DIALOG)
    image.set_pixel_size(size)
    return image


def search_score(app, query):
    name = fold(app.get_display_name())
    if name.startswith(query):
        return 100
    if any(word.startswith(query) for word in name.split()):
        return 80
    if query in name:
        return 60
    extra = [app.get_generic_name(), app.get_executable(), app.get_id(), app.get_description()]
    extra += app.get_keywords() or []
    if any(query in fold(e) for e in extra if e):
        return 30
    return 0


class AppRow(Gtk.ListBoxRow):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.name = app.get_display_name()
        self.folded = fold(self.name)
        self.score = 0
        box = Gtk.Box(spacing=12)
        box.pack_start(app_gicon_image(app, 24), False, False, 0)
        label = Gtk.Label(label=self.name, xalign=0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        box.pack_start(label, True, True, 0)
        self.add(box)


class StartMenu(Flyout):
    def __init__(self, app):
        super().__init__(app, "startmenu")
        self.body.set_size_request(640, 680)
        self._query = ""

        self.entry = Gtk.SearchEntry()
        self.entry.set_placeholder_text("Escribe aquí para buscar")
        self.entry.get_style_context().add_class("start-search")
        self.entry.connect("search-changed", self._on_search)
        self.entry.connect("activate", self._launch_best)
        self.entry.connect("key-press-event", self._on_entry_key)
        self.body.pack_start(self.entry, False, False, 0)

        header = Gtk.Box()
        header.get_style_context().add_class("start-header")
        self.title = Gtk.Label(xalign=0)
        self.title.get_style_context().add_class("section-title")
        self.mode_btn = Gtk.Button()
        self.mode_btn.get_style_context().add_class("pill")
        self.mode_btn.connect("clicked", self._toggle_mode)
        header.pack_start(self.title, True, True, 0)
        header.pack_end(self.mode_btn, False, False, 0)
        self.header = header
        self.body.pack_start(header, False, False, 0)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.stack.set_transition_duration(150)
        self.stack.set_vexpand(True)

        self.grid = Gtk.FlowBox()
        self.grid.set_selection_mode(Gtk.SelectionMode.NONE)
        self.grid.set_min_children_per_line(6)
        self.grid.set_max_children_per_line(6)
        self.grid.set_homogeneous(True)
        self.grid.set_valign(Gtk.Align.START)
        pinned_scroll = Gtk.ScrolledWindow()
        pinned_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        pinned_scroll.add(self.grid)
        self.empty_pins = Gtk.Label(label="Haz clic derecho en una app de «Todas las aplicaciones»\npara anclarla aquí.")
        self.empty_pins.get_style_context().add_class("dim-label")
        self.empty_pins.set_justify(Gtk.Justification.CENTER)
        pinned_page = Gtk.Overlay()
        pinned_page.add(pinned_scroll)
        pinned_page.add_overlay(self.empty_pins)
        self.stack.add_named(pinned_page, "pinned")

        self.list = Gtk.ListBox()
        self.list.set_selection_mode(Gtk.SelectionMode.BROWSE)
        self.list.set_filter_func(self._filter)
        self.list.set_sort_func(self._sort)
        self.list.set_header_func(self._header)
        self.list.connect("row-activated", lambda _l, row: self._launch(row.app))
        self.list.connect("button-press-event", self._on_list_press)
        self.list_scroll = Gtk.ScrolledWindow()
        self.list_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.list_scroll.add(self.list)
        self.stack.add_named(self.list_scroll, "all")
        self.body.pack_start(self.stack, True, True, 0)

        footer = Gtk.Box(spacing=10)
        footer.get_style_context().add_class("flyout-footer")
        face = os.path.expanduser("~/.face")
        avatar = icon_image("avatar-default-symbolic", 24)
        if os.path.exists(face):
            try:
                from gi.repository import GdkPixbuf
                avatar = Gtk.Image.new_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_size(face, 28, 28))
            except GLib.Error:
                pass
        footer.pack_start(avatar, False, False, 0)
        footer.pack_start(Gtk.Label(label=GLib.get_real_name() or GLib.get_user_name()), False, False, 0)
        power = Gtk.Button()
        power.set_relief(Gtk.ReliefStyle.NONE)
        power.add(icon_image("system-shutdown-symbolic", 16))
        power.set_tooltip_text("Inicio/Apagado")
        power.connect("button-press-event", self._power_menu)
        footer.pack_end(power, False, False, 0)
        self.body.pack_end(footer, False, False, 0)

        self._rows = []
        self._build_list()
        self._monitor = Gio.AppInfoMonitor.get()
        self._monitor.connect("changed", lambda *_: self._build_list())

    # -- Datos --

    def init_default_pins(self):
        s = self.app.settings
        if s.start_pins_initialized:
            return
        pins = []
        for desktop_id in list(s.pinned_apps) + DEFAULT_START_PINS:
            info = app_info(desktop_id)
            if info is not None and info.get_id() not in pins:
                pins.append(info.get_id())
        s.start_pins = pins[:18]
        s.start_pins_initialized = True
        s.save()

    def _build_list(self):
        for row in self._rows:
            row.destroy()
        apps = [a for a in Gio.AppInfo.get_all() if isinstance(a, Gio.DesktopAppInfo) and a.should_show()]
        self._rows = [AppRow(a) for a in apps]
        for row in self._rows:
            self.list.add(row)
        self.list.show_all()

    def _build_grid(self):
        for child in self.grid.get_children():
            child.destroy()
        pins = [a for a in (app_info(p) for p in self.app.settings.start_pins) if a is not None]
        for info in pins:
            btn = Gtk.Button()
            btn.set_relief(Gtk.ReliefStyle.NONE)
            btn.get_style_context().add_class("pinned-app")
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            vb.pack_start(app_gicon_image(info, 32), False, False, 0)
            label = Gtk.Label(label=info.get_display_name())
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_max_width_chars(10)
            label.set_justify(Gtk.Justification.CENTER)
            vb.pack_start(label, False, False, 0)
            btn.add(vb)
            btn.set_tooltip_text(info.get_display_name())
            btn.connect("clicked", lambda _b, a=info: self._launch(a))
            btn.connect("button-press-event", self._on_pinned_press, info)
            self.grid.add(btn)
        self.grid.show_all()
        self.empty_pins.set_visible(not pins)

    # -- Modos --

    def _set_mode(self, mode):
        searching = bool(self._query)
        self.header.set_visible(not searching)
        if searching or mode == "all":
            self.stack.set_visible_child_name("all")
            self.title.set_text("Todas las aplicaciones")
            self.mode_btn.set_label("‹  Atrás")
        else:
            self.stack.set_visible_child_name("pinned")
            self.title.set_text("Ancladas")
            self.mode_btn.set_label("Todas las aplicaciones  ›")

    def _toggle_mode(self, *_):
        self._set_mode("pinned" if self.stack.get_visible_child_name() == "all" else "all")

    def before_show(self):
        self.init_default_pins()
        self._build_grid()
        self.entry.set_text("")
        self._query = ""
        self.list.invalidate_filter()
        self.list.invalidate_sort()
        self.list.invalidate_headers()
        self._set_mode("pinned")

    def after_show(self):
        self.entry.grab_focus()
        self.list_scroll.get_vadjustment().set_value(0)

    # -- Búsqueda --

    def _on_search(self, entry):
        self._query = fold(entry.get_text().strip())
        for row in self._rows:
            row.score = search_score(row.app, self._query) if self._query else 0
        self.list.invalidate_filter()
        self.list.invalidate_sort()
        self.list.invalidate_headers()
        self._set_mode("all" if self._query else "pinned")
        best = self._best_row()
        if best is not None:
            self.list.select_row(best)
        self.list_scroll.get_vadjustment().set_value(0)

    def _best_row(self):
        rows = [r for r in self._rows if self._filter(r)]
        if not rows:
            return None
        return min(rows, key=lambda r: (-r.score, r.folded)) if self._query else min(rows, key=lambda r: r.folded)

    def _filter(self, row):
        return not self._query or row.score > 0

    def _sort(self, a, b):
        ka = (-a.score, a.folded)
        kb = (-b.score, b.folded)
        return (ka > kb) - (ka < kb)

    def _header(self, row, before):
        if self._query:
            row.set_header(None)
            return
        letter = row.folded[:1].upper()
        letter = letter if letter.isalpha() else "#"
        prev = before.folded[:1].upper() if before is not None else None
        prev = (prev if prev and prev.isalpha() else "#") if prev is not None else None
        if letter != prev:
            label = Gtk.Label(label=letter, xalign=0)
            label.get_style_context().add_class("letter-header")
            row.set_header(label)
        else:
            row.set_header(None)

    def _launch_best(self, *_):
        row = self.list.get_selected_row() if self._query else None
        row = row or (self._best_row() if self._query else None)
        if row is not None:
            self._launch(row.app)

    def _on_entry_key(self, _entry, event):
        if event.keyval in (Gdk.KEY_Down, Gdk.KEY_Up) and self._query:
            rows = sorted((r for r in self._rows if self._filter(r)), key=lambda r: (-r.score, r.folded))
            if rows:
                cur = self.list.get_selected_row()
                i = rows.index(cur) if cur in rows else -1
                i = min(len(rows) - 1, i + 1) if event.keyval == Gdk.KEY_Down else max(0, i - 1)
                self.list.select_row(rows[i])
                rows[i].grab_focus()
                self.entry.grab_focus_without_selecting()
            return True
        return False

    # -- Acciones --

    def _launch(self, info):
        self.close_flyout()
        launch(info)

    def _app_menu(self, info, event):
        s = self.app.settings
        desktop_id = info.get_id()
        menu = Gtk.Menu()

        def toggle_start():
            if desktop_id in s.start_pins:
                s.start_pins.remove(desktop_id)
            else:
                s.start_pins.append(desktop_id)
            s.save()
            self._build_grid()

        menu.append(menu_item("Abrir", lambda: self._launch(info), icon="document-open-symbolic"))
        for action in info.list_actions():
            menu.append(menu_item(info.get_action_name(action),
                                  lambda a=action: (self.close_flyout(), launch(info, action=a))))
        menu.append(Gtk.SeparatorMenuItem())
        menu.append(menu_item("Desanclar de Inicio" if desktop_id in s.start_pins else "Anclar a Inicio",
                              toggle_start, icon="view-pin-symbolic"))
        on_bar = self.app.tasks.is_pinned(desktop_id)
        menu.append(menu_item("Desanclar de la barra de tareas" if on_bar else "Anclar a la barra de tareas",
                              lambda: self.app.tasks.set_pinned(desktop_id, not on_bar)))
        self.run_menu(menu, event)

    def _on_pinned_press(self, _btn, event, info):
        if event.button == 3:
            self._app_menu(info, event)
            return True
        return False

    def _on_list_press(self, _list, event):
        if event.button != 3:
            return False
        row = self.list.get_row_at_y(int(event.y))
        if row is not None:
            self.list.select_row(row)
            self._app_menu(row.app, event)
        return True

    def _power_menu(self, _btn, event):
        if event.button != 1:
            return False
        menu = Gtk.Menu()
        items = [
            ("Bloquear", "system-lock-screen-symbolic", ["xflock4"]),
            ("Suspender", "media-playback-pause-symbolic", ["xfce4-session-logout", "--suspend"]),
            ("Cerrar sesión", "system-log-out-symbolic", ["xfce4-session-logout", "--logout"]),
            ("Reiniciar", "system-reboot-symbolic", ["xfce4-session-logout", "--reboot"]),
            ("Apagar", "system-shutdown-symbolic", ["xfce4-session-logout", "--halt"]),
        ]
        for label, icon, cmd in items:
            if have(cmd[0]):
                menu.append(menu_item(label, lambda c=cmd: (self.close_flyout(), spawn(c)), icon=icon))
        self.run_menu(menu, event)
        return True
