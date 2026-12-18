"""Reloj con fecha y calendario emergente."""

from gi.repository import GLib, Gtk

from .flyout import Flyout


def _capitalize(text):
    return text[:1].upper() + text[1:]


class CalendarFlyout(Flyout):
    def __init__(self, app):
        super().__init__(app, "calendar")
        self.header = Gtk.Label(xalign=0)
        self.header.get_style_context().add_class("calendar-header")
        self.calendar = Gtk.Calendar()
        self.body.pack_start(self.header, False, False, 0)
        self.body.pack_start(self.calendar, False, False, 0)

    def before_show(self):
        now = GLib.DateTime.new_now_local()
        self.header.set_text(_capitalize(now.format("%A, %-d de %B")))
        self.calendar.select_month(now.get_month() - 1, now.get_year())
        self.calendar.select_day(now.get_day_of_month())
        self.calendar.clear_marks()
        self.calendar.mark_day(now.get_day_of_month())


class Clock(Gtk.Button):
    def __init__(self, app, bar):
        super().__init__()
        self.app = app
        self.bar = bar
        self.set_relief(Gtk.ReliefStyle.NONE)
        self.get_style_context().add_class("clock")
        self.label = Gtk.Label()
        self.label.set_justify(Gtk.Justification.RIGHT)
        self.label.set_xalign(1)
        self.add(self.label)
        self.flyout = CalendarFlyout(app)
        self.connect("clicked", lambda *_: self.flyout.toggle(self.bar, self, "right"))
        self.connect("destroy", self._on_destroy)
        self._timer = 0
        self._tick()

    def _tick(self):
        now = GLib.DateTime.new_now_local()
        seconds = self.app.settings.show_clock_seconds
        self.label.set_text(f"{now.format('%H:%M:%S' if seconds else '%H:%M')}\n{now.format('%d/%m/%Y')}")
        self.set_tooltip_text(_capitalize(now.format("%A, %-d de %B de %Y")))
        ms = now.get_microsecond() // 1000
        delay = 1000 - ms if seconds else (60 - now.get_second()) * 1000 - ms
        self._timer = GLib.timeout_add(max(50, delay), self._tick)
        return False

    def _on_destroy(self, *_):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self.flyout.destroy()
