"""La barra de tareas: una ventana tipo «dock» en el borde inferior de cada monitor."""

from gi.repository import Gdk, GdkX11, GLib, Gtk  # noqa: F401  (GdkX11 aporta get_xid)

from .clock import Clock
from .sysicons import MicIndicator, SystemIcons
from .tasks import TaskList
from .tray import TrayArea
from .util import app_info, first_icon, have, icon_image, launch, menu_item, popup_menu, run, spawn

BAR_HEIGHT = 48
HIDDEN_VISIBLE = 2  # píxeles que quedan a la vista con la barra oculta


class Bar(Gtk.Window):
    def __init__(self, app, monitor):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.set_application(app)
        self.app = app
        self.monitor = monitor
        self.height = BAR_HEIGHT
        self.hidden = False
        self.popups = 0
        self._hide_id = 0

        self.set_title("WindowsBar")
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_type_hint(Gdk.WindowTypeHint.DOCK)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        # Sin «siempre encima»: el tipo dock ya queda sobre las ventanas normales y así
        # las de pantalla completa (vídeo, escritorio remoto…) pueden taparla, como en Windows 11.
        self.stick()
        self.get_style_context().add_class("bar")

        s = app.settings
        root = Gtk.Box()
        self.add(root)

        group = Gtk.Box(spacing=0)
        self.start_button = self._bar_button(
            "start", first_icon("start-here", "linuxmint-logo", "distributor-logo", "view-app-grid-symbolic"),
            24, "Inicio", lambda *_: app.toggle_start_menu(self))
        group.pack_start(self.start_button, False, False, 0)
        if s.show_search:
            group.pack_start(self._bar_button("search", "system-search-symbolic", 20, "Buscar",
                                              lambda *_: app.toggle_start_menu(self)), False, False, 0)
        group.pack_start(TaskList(app, self), False, False, 0)
        if s.center_tasks:
            root.set_center_widget(group)
        else:
            group.set_margin_start(12)
            root.pack_start(group, False, False, 0)

        right = Gtk.Box(spacing=0)
        right.pack_start(TrayArea(app, self), False, False, 0)
        right.pack_start(MicIndicator(app), False, False, 0)
        right.pack_start(SystemIcons(app, self), False, False, 0)
        right.pack_start(Clock(app, self), False, False, 0)
        if s.show_desktop_button:
            show_desktop = Gtk.Button()
            show_desktop.set_relief(Gtk.ReliefStyle.NONE)
            show_desktop.get_style_context().add_class("showdesktop")
            show_desktop.set_tooltip_text("Mostrar escritorio")
            show_desktop.connect("clicked", lambda *_: self._toggle_desktop())
            right.pack_start(show_desktop, False, False, 0)
        else:
            right.set_margin_end(8)
        root.pack_end(right, False, False, 0)

        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK
                        | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("button-press-event", self._on_press)
        self.connect("enter-notify-event", self._on_enter)
        self.connect("leave-notify-event", self._on_leave)
        self.connect("realize", lambda *_: self.apply_strut())
        self.connect("destroy", lambda *_: self._cancel_hide())

        # Seguir la ventana activa para retirar del todo la barra oculta cuando esa
        # ventana pasa a pantalla completa (y devolverla cuando sale).
        self._active = None
        self._active_handler = 0
        screen = app.tasks.screen
        screen_handler = screen.connect("active-window-changed", lambda *_: self._watch_active())
        self.connect("destroy", lambda *_: (self._unwatch_active(), screen.disconnect(screen_handler)))
        self._watch_active()

        self.place()
        self.show_all()
        if s.auto_hide:
            self._schedule_hide(1500)

    def _bar_button(self, css, icon, size, tooltip, callback):
        button = Gtk.Button()
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.get_style_context().add_class("task")
        button.get_style_context().add_class(css)
        button.add(icon_image(icon, size))
        button.set_tooltip_text(tooltip)
        button.connect("clicked", callback)
        return button

    # -- Posición y espacio reservado --

    def _visible_height(self):
        """Píxeles de la barra a la vista: entera, una franja si está oculta, o nada si
        está oculta y hay una ventana a pantalla completa (la franja le quitaría el ratón
        en el borde inferior, p. ej. a la barra de un escritorio remoto)."""
        if not self.hidden:
            return self.height
        return 0 if self._fullscreen_active() else HIDDEN_VISIBLE

    def place(self):
        g = self.monitor.get_geometry()
        visible = self._visible_height()
        self.set_size_request(g.width, self.height)
        self.resize(g.width, self.height)
        self.move(g.x, g.y + g.height - visible)

    def apply_strut(self):
        """Reserva el borde inferior para que las ventanas maximizadas no tapen la barra."""
        win = self.get_window()
        if win is None:
            return
        display = self.get_display()
        g = self.monitor.get_geometry()
        scale = self.monitor.get_scale_factor()
        bottom = max(display.get_monitor(i).get_geometry().y + display.get_monitor(i).get_geometry().height
                     for i in range(display.get_n_monitors()))
        if self.app.settings.auto_hide:
            size = x0 = x1 = 0
        else:
            size = (bottom - (g.y + g.height) + self.height) * scale
            x0, x1 = g.x * scale, (g.x + g.width) * scale - 1
        display.flush()
        xid = str(win.get_xid())
        run(["xprop", "-id", xid, "-f", "_NET_WM_STRUT_PARTIAL", "32cccccccccccc", "-set",
             "_NET_WM_STRUT_PARTIAL", f"0, 0, 0, {size}, 0, 0, 0, 0, 0, 0, {x0}, {x1}"])
        run(["xprop", "-id", xid, "-f", "_NET_WM_STRUT", "32cccc", "-set", "_NET_WM_STRUT", f"0, 0, 0, {size}"])

    # -- Ocultar automáticamente --

    def popup_opened(self):
        self.popups += 1
        self._cancel_hide()
        self._reveal()

    def popup_closed(self):
        self.popups = max(0, self.popups - 1)
        self._schedule_hide()

    def _reveal(self):
        if self.hidden:
            self.hidden = False
            self.place()

    def _fullscreen_active(self):
        """Si la ventana activa está a pantalla completa en el monitor de esta barra."""
        w = self.app.tasks.screen.get_active_window()
        return w is not None and w.is_fullscreen() and self.app.tasks.on_monitor(w, self.monitor)

    def _watch_active(self):
        """Escucha los cambios de estado de la ventana activa (entrar o salir de pantalla completa)."""
        self._unwatch_active()
        w = self.app.tasks.screen.get_active_window()
        if w is not None:
            self._active = w
            self._active_handler = w.connect("state-changed", lambda *_: self._sync_fullscreen())
        self._sync_fullscreen()

    def _unwatch_active(self):
        if self._active is not None and self._active_handler:
            try:
                self._active.disconnect(self._active_handler)
            except TypeError:
                pass  # la ventana ya se cerró
        self._active = None
        self._active_handler = 0

    def _sync_fullscreen(self):
        if self.hidden:
            self.place()  # retira o devuelve la franja según la ventana activa
        elif self._fullscreen_active() and not self._pointer_inside():
            self._schedule_hide(300)

    def _on_enter(self, _w, event):
        if event.detail != Gdk.NotifyType.INFERIOR:
            self._cancel_hide()
            if not (self.hidden and self._fullscreen_active()):
                self._reveal()
        return False

    def _on_leave(self, _w, event):
        if event.detail != Gdk.NotifyType.INFERIOR:
            self._schedule_hide()
        return False

    def _schedule_hide(self, delay=700):
        if not self.app.settings.auto_hide or self.popups > 0:
            return
        self._cancel_hide()
        self._hide_id = GLib.timeout_add(delay, self._do_hide)

    def _cancel_hide(self):
        if self._hide_id:
            GLib.source_remove(self._hide_id)
            self._hide_id = 0

    def _pointer_inside(self):
        seat = self.get_display().get_default_seat()
        _, x, y = seat.get_pointer().get_position()
        g = self.monitor.get_geometry()
        top = g.y + g.height - self._visible_height()
        return g.x <= x < g.x + g.width and top <= y < g.y + g.height

    def _do_hide(self):
        self._hide_id = 0
        if self.popups == 0 and not self._pointer_inside():
            self.hidden = True
            self.place()
        return False

    # -- Acciones --

    def _toggle_desktop(self):
        screen = self.app.tasks.screen
        screen.toggle_showing_desktop(not screen.get_showing_desktop())

    @staticmethod
    def _task_manager():
        """Acción para abrir el administrador de tareas: Mission Center si está instalado
        (el más parecido al de Windows 11), si no el de XFCE; None si no hay ninguno."""
        info = app_info("io.missioncenter.MissionCenter")
        if info is not None:
            return lambda: launch(info)
        if have("xfce4-taskmanager"):
            return lambda: spawn(["xfce4-taskmanager"])
        return None

    def _on_drag_to_reorder_toggled(self, item):
        self.app.settings.drag_to_reorder = item.get_active()
        self.app.settings.save()

    def _on_press(self, _w, event):
        if event.button != 3:
            return False
        menu = Gtk.Menu()
        task_manager = self._task_manager()
        if task_manager:
            menu.append(menu_item("Administrador de tareas", task_manager,
                                  icon="utilities-system-monitor-symbolic"))
        menu.append(Gtk.SeparatorMenuItem())
        reorder = Gtk.CheckMenuItem(label="Cambiar el orden de las apps arrastrando")
        reorder.set_active(self.app.settings.drag_to_reorder)
        reorder.connect("toggled", self._on_drag_to_reorder_toggled)
        menu.append(reorder)
        menu.append(menu_item("Configuración de la barra de tareas", self.app.show_settings,
                              icon="emblem-system-symbolic"))
        menu.append(Gtk.SeparatorMenuItem())
        menu.append(menu_item("Salir de WindowsBar", self.app.quit, icon="application-exit-symbolic"))
        popup_menu(menu, self, event, self, at_pointer=True)
        return True
