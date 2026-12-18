"""Bandeja del sistema: iconos XApp (y AppIndicator/StatusNotifier vía xapp-sn-watcher)."""

import os

from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Gtk, Pango, XApp

from .flyout import Flyout
from .util import Debouncer, icon_image, log, set_pixbuf

TRAY_ICON_SIZE = 16


class TrayManager(GObject.Object):
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.proxies = []
        self.queue_changed = Debouncer(80, lambda: self.emit("changed"))
        self.monitor = XApp.StatusIconMonitor()
        self.monitor.connect("icon-added", self._on_added)
        self.monitor.connect("icon-removed", self._on_removed)
        for proxy in self.monitor.list_icons():
            self._on_added(self.monitor, proxy)

    def _on_added(self, _monitor, proxy):
        if proxy in self.proxies:
            return
        try:
            proxy.props.icon_size = TRAY_ICON_SIZE
        except (TypeError, GLib.Error) as e:
            log.debug("icon_size: %s", e)
        proxy.connect("notify::visible", self.queue_changed)
        self.proxies.append(proxy)
        self.queue_changed()

    def _on_removed(self, _monitor, proxy):
        if proxy in self.proxies:
            self.proxies.remove(proxy)
            self.queue_changed()

    @staticmethod
    def icon_id(proxy):
        return proxy.props.name or proxy.get_name() or "?"

    def icons(self):
        """Iconos visibles, en orden estable."""
        shown = [p for p in self.proxies if p.props.visible]
        return sorted(shown, key=lambda p: self.icon_id(p).casefold())

    def is_hidden(self, proxy):
        return self.icon_id(proxy) in self.settings.tray_hidden

    def set_hidden(self, icon_id, hidden):
        lst = self.settings.tray_hidden
        if hidden and icon_id not in lst:
            lst.append(icon_id)
        elif not hidden and icon_id in lst:
            lst.remove(icon_id)
        self.settings.save()
        self.queue_changed()


class TrayIcon(Gtk.Button):
    def __init__(self, proxy, bar):
        super().__init__()
        self.proxy = proxy
        self.bar = bar
        self.set_relief(Gtk.ReliefStyle.NONE)
        self.get_style_context().add_class("trayicon")
        box = Gtk.Box(spacing=4)
        self.image = Gtk.Image()
        self.label = Gtk.Label()
        box.pack_start(self.image, False, False, 0)
        box.pack_start(self.label, False, False, 0)
        self.add(box)
        self.add_events(Gdk.EventMask.SCROLL_MASK)
        self.connect("button-press-event", self._on_button, True)
        self.connect("button-release-event", self._on_button, False)
        self.connect("scroll-event", self._on_scroll)
        handler = proxy.connect("notify", lambda *_: self._sync())
        self.connect("destroy", lambda *_: proxy.disconnect(handler))
        self._sync()

    def _sync(self):
        p = self.proxy
        name = p.props.icon_name or ""
        scale = self.get_scale_factor()
        if os.path.isabs(name):
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_size(name, TRAY_ICON_SIZE * scale, TRAY_ICON_SIZE * scale)
                set_pixbuf(self.image, pb, TRAY_ICON_SIZE, scale)
            except GLib.Error:
                self.image.set_from_icon_name("image-missing", Gtk.IconSize.MENU)
        elif name:
            self.image.set_from_icon_name(name, Gtk.IconSize.MENU)
            self.image.set_pixel_size(TRAY_ICON_SIZE)
        else:
            self.image.clear()
        label = p.props.label or ""
        self.label.set_text(label)
        self.label.set_visible(bool(label))
        tip = p.props.tooltip_text or ""
        try:
            Pango.parse_markup(tip, -1, "\0")
            self.set_tooltip_markup(tip or None)
        except GLib.Error:
            self.set_tooltip_text(tip or None)

    def _origin(self):
        """Esquina superior izquierda del icono en píxeles de pantalla, para situar el menú de la app."""
        win = self.get_window()
        _, wx, wy = win.get_origin()
        alloc = self.get_allocation()
        scale = self.get_scale_factor()
        return (wx + alloc.x) * scale, (wy + alloc.y) * scale

    def _on_button(self, _w, event, pressed):
        if event.type != Gdk.EventType.BUTTON_PRESS and pressed:
            return True  # doble clic: ya se envió la pulsación
        x, y = self._origin()
        call = self.proxy.call_button_press if pressed else self.proxy.call_button_release
        call(x, y, event.button, event.time, Gtk.PositionType.BOTTOM, None, None, None)
        if not pressed:
            # Al abrir el menú de la app, el panel «^» se cierra por sí solo al perder el foco.
            self.unset_state_flags(Gtk.StateFlags.PRELIGHT | Gtk.StateFlags.ACTIVE)
        return True

    def _on_scroll(self, _w, event):
        direction = event.direction
        if direction == Gdk.ScrollDirection.SMOOTH:
            _, dx, dy = event.get_scroll_deltas()
            if abs(dy) >= abs(dx):
                direction = Gdk.ScrollDirection.DOWN if dy > 0 else Gdk.ScrollDirection.UP
            else:
                direction = Gdk.ScrollDirection.RIGHT if dx > 0 else Gdk.ScrollDirection.LEFT
        mapping = {
            Gdk.ScrollDirection.UP: (-1, XApp.ScrollDirection.UP),
            Gdk.ScrollDirection.DOWN: (1, XApp.ScrollDirection.DOWN),
            Gdk.ScrollDirection.LEFT: (-1, XApp.ScrollDirection.LEFT),
            Gdk.ScrollDirection.RIGHT: (1, XApp.ScrollDirection.RIGHT),
        }
        if direction in mapping:
            delta, orientation = mapping[direction]
            self.proxy.call_scroll(delta, int(orientation), event.time, None, None, None)
        return True


class TrayOverflow(Flyout):
    """Panel «^» con los iconos ocultos."""

    def __init__(self, app):
        super().__init__(app, "tray-overflow")
        self.flow = Gtk.FlowBox()
        self.flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.flow.set_max_children_per_line(5)
        self.flow.set_min_children_per_line(1)
        self.body.pack_start(self.flow, False, False, 0)

    def set_icons(self, proxies, bar):
        for child in self.flow.get_children():
            child.destroy()
        for proxy in proxies:
            self.flow.add(TrayIcon(proxy, bar))
        # El panel toma el ancho mínimo del FlowBox: sin esto quedaría una sola columna.
        self.flow.set_min_children_per_line(max(1, min(len(proxies), 5)))
        self.flow.show_all()


class TrayArea(Gtk.Box):
    def __init__(self, app, bar):
        super().__init__(spacing=0)
        self.app = app
        self.bar = bar
        self.overflow = TrayOverflow(app)
        self.chevron = Gtk.Button()
        self.chevron.set_relief(Gtk.ReliefStyle.NONE)
        self.chevron.get_style_context().add_class("chevron")
        chevron_icon = icon_image("pan-up-symbolic", 16)
        chevron_icon.show()  # el botón usa no_show_all: su icono hay que mostrarlo aparte
        self.chevron.add(chevron_icon)
        self.chevron.set_tooltip_text("Mostrar iconos ocultos")
        self.chevron.connect("clicked", lambda *_: self.overflow.toggle(self.bar, self.chevron))
        self.pack_start(self.chevron, False, False, 0)
        self.icons_box = Gtk.Box(spacing=0)
        self.pack_start(self.icons_box, False, False, 0)
        handler = app.tray.connect("changed", self.refresh)
        self.connect("destroy", lambda *_: (app.tray.disconnect(handler), self.overflow.destroy()))
        self.refresh()

    def refresh(self, *_):
        tray = self.app.tray
        icons = tray.icons()
        hidden = [p for p in icons if tray.is_hidden(p)]
        shown = [p for p in icons if not tray.is_hidden(p)]
        for child in self.icons_box.get_children():
            child.destroy()
        for proxy in shown:
            self.icons_box.pack_start(TrayIcon(proxy, self.bar), False, False, 0)
        self.icons_box.show_all()
        self.overflow.set_icons(hidden, self.bar)
        self.chevron.set_visible(bool(hidden))
        self.chevron.set_no_show_all(True)
        if not hidden:
            self.overflow.close_flyout()
