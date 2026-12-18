"""Ventanas emergentes que se abren sobre la barra (Inicio, calendario, ajustes rápidos…)."""

import time

from gi.repository import Gdk, Gtk

from .util import event_time

GAP = 12  # separación entre el panel emergente y la barra, como en Windows 11


class Flyout(Gtk.Window):
    def __init__(self, app, css_class):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.app = app
        self.bar = None
        self.menu_open = False
        self._hidden_at = 0.0

        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_above(True)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.stick()
        self.get_style_context().add_class("flyout-window")

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.body.get_style_context().add_class("flyout")
        self.body.get_style_context().add_class(css_class)
        if visual is not None and screen.is_composited():
            self.set_visual(visual)  # esquinas redondeadas
        else:
            self.body.get_style_context().add_class("square")
        self.add(self.body)

        self.connect("focus-out-event", self._on_focus_out)
        self.connect("key-press-event", self._on_key)
        self.connect("delete-event", lambda *_: self.close_flyout() or True)

    # -- Mostrar y ocultar --

    def toggle(self, bar, anchor, align="center"):
        if self.get_visible():
            self.close_flyout()
            return
        # El clic que cerró el panel (al perder el foco) no debe volver a abrirlo.
        if time.monotonic() - self._hidden_at < 0.3:
            return
        self.popup(bar, anchor, align)

    def popup(self, bar, anchor, align="center"):
        if self.bar is not None and self.bar is not bar and self.get_visible():
            self.close_flyout()
        self.bar = bar
        self.body.show_all()
        self.before_show()  # después de show_all, para que pueda ocultar partes
        _, natural = self.get_preferred_size()
        w, h = natural.width, natural.height

        g = bar.monitor.get_geometry()
        if align == "screen-center" or anchor is None:
            x = g.x + (g.width - w) / 2
        else:
            alloc = anchor.get_allocation()
            ax, _ = anchor.translate_coordinates(bar, 0, 0)
            left = g.x + ax
            if align == "left":
                x = left
            elif align == "right":
                x = left + alloc.width - w
            else:
                x = left + alloc.width / 2 - w / 2
        x = max(g.x + GAP, min(x, g.x + g.width - w - GAP))
        y = g.y + g.height - bar.height - h - GAP

        self.move(int(x), int(y))
        self.show()
        self.present_with_time(event_time(self))
        bar.popup_opened()
        self.after_show()

    def close_flyout(self):
        if not self.get_visible():
            return
        self.hide()
        self._hidden_at = time.monotonic()
        if self.bar is not None:
            self.bar.popup_closed()

    # -- Para las subclases --

    def before_show(self):
        pass

    def after_show(self):
        pass

    def run_menu(self, menu, event):
        """Menú contextual dentro del panel, sin que se cierre al perder el foco."""
        self.menu_open = True

        def done(*_):
            self.menu_open = False
            self.present_with_time(event_time(self))

        menu.connect("deactivate", done)
        self._menu = menu
        menu.show_all()
        menu.popup_at_pointer(event)

    def _on_focus_out(self, *_):
        if not self.menu_open:
            self.close_flyout()
        return False

    def _on_key(self, _w, event):
        if event.keyval == Gdk.KEY_Escape:
            self.close_flyout()
            return True
        return False
