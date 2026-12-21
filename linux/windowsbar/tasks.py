"""Apps ancladas y ventanas abiertas, agrupadas por aplicación (Wnck)."""

import math
import os

from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Wnck

from .util import (Debouncer, app_info, event_time, fold, gicon_available, launch, log, menu_item,
                   popup_menu, set_pixbuf, spawn)

ICON_SIZE = 24

# Magnificación discreta: solo crece el icono dentro de su botón (24 → 34 px); el botón no
# cambia de tamaño, así que la fila no se recoloca y la barra no crece (34 + 5 del indicador < 40).
MAX_MAGNIFICATION = 1.4
MAGNIFY_RADIUS = 1.5          # en botones: solo los vecinos inmediatos
SMOOTHING = 0.09              # s: constante de tiempo del suavizado hacia el tamaño objetivo

DRAGGED_OPACITY = 0.6         # botón que se está arrastrando para reordenar


def _normalize(text):
    """Solo letras y números, sin tildes ni mayúsculas: «Windows (192.168.31.99)» → «windows1921683199»."""
    return "".join(c for c in fold(text) if c.isalnum())


class AppIndex:
    """Empareja ventanas X11 con su archivo .desktop (WM_CLASS, id o ejecutable)."""

    def __init__(self):
        self._build()
        self._monitor = Gio.AppInfoMonitor.get()
        self._monitor.connect("changed", lambda *_: self._build())

    def _build(self):
        self.by_wmclass, self.by_id, self.by_last, self.by_exec = {}, {}, {}, {}
        apps = [a for a in Gio.AppInfo.get_all() if isinstance(a, Gio.DesktopAppInfo)]
        apps.sort(key=lambda a: not a.should_show())  # las visibles ganan
        for a in apps:
            base = (a.get_id() or "").removesuffix(".desktop").lower()
            if wm := a.get_startup_wm_class():
                self.by_wmclass.setdefault(wm.lower(), a)
            if base:
                self.by_id.setdefault(base, a)
                self.by_last.setdefault(base.rsplit(".", 1)[-1], a)
            if exe := a.get_executable():
                self.by_exec.setdefault(os.path.basename(exe).lower(), a)

    def lookup(self, res_class, res_name, pid):
        keys = []
        for k in (res_class, res_name):
            if k:
                k = k.lower()
                keys += [k, k.replace(" ", "-")]
        for table in (self.by_wmclass, self.by_id, self.by_last, self.by_exec):
            for k in keys:
                if k in table:
                    return table[k]
        if pid:
            try:
                exe = os.path.basename(os.readlink(f"/proc/{pid}/exe")).lower()
            except OSError:
                exe = None
            if exe:
                for table in (self.by_exec, self.by_id, self.by_last):
                    if exe in table:
                        return table[exe]
        return None


class TaskGroup:
    __slots__ = ("key", "app", "windows", "pinned")

    def __init__(self, key, app, pinned):
        self.key = key
        self.app = app
        self.windows = []
        self.pinned = pinned

    @property
    def name(self):
        if self.app is not None:
            return self.app.get_display_name()
        if self.windows:
            return self.windows[0].get_class_group_name() or self.windows[0].get_name()
        return self.key


class TaskModel(GObject.Object):
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        Wnck.set_client_type(Wnck.ClientType.PAGER)
        Wnck.set_default_icon_size(48)
        self.screen = Wnck.Screen.get_default()
        self.screen.force_update()
        self.index = AppIndex()
        self._identity = {}  # xid -> (key, app)
        # Orden elegido arrastrando para las apps abiertas no ancladas (solo durante la sesión).
        self._session_order = []
        self.queue_changed = Debouncer(60, lambda: self.emit("changed"))

        for w in self.screen.get_windows():
            self._track(w)
        self.screen.connect("window-opened", self._on_opened)
        self.screen.connect("window-closed", self._on_closed)
        self.screen.connect("active-window-changed", self.queue_changed)

    def _on_opened(self, _screen, w):
        self._track(w)
        self.queue_changed()

    def _on_closed(self, _screen, w):
        self._identity.pop(w.get_xid(), None)
        self.queue_changed()

    def _track(self, w):
        for sig in ("icon-changed", "state-changed", "geometry-changed"):
            w.connect(sig, self.queue_changed)
        # El título puede decidir a qué acceso directo pertenece la ventana: se vuelve a identificar.
        w.connect("name-changed", self._on_class_changed)
        w.connect("class-changed", self._on_class_changed)

    def _on_class_changed(self, w):
        self._identity.pop(w.get_xid(), None)
        self.queue_changed()

    def _shortcut_for_title(self, w, app):
        """Acceso directo anclado que abre otra app (p. ej. una conexión de Remmina) y se reconoce
        por el título de la ventana: ese acceso, y no la app genérica, se queda con la ventana."""
        title = _normalize(w.get_name())
        if not title:
            return None
        for desktop_id in self.settings.pinned_apps:
            info = app_info(desktop_id)
            if info is None or info.get_startup_wm_class() or (app is not None and info.get_id() == app.get_id()):
                continue
            name = _normalize(info.get_display_name())
            if len(name) >= 4 and title.startswith(name):
                return info
        return None

    def identify(self, w):
        xid = w.get_xid()
        if xid not in self._identity:
            app = self.index.lookup(w.get_class_group_name(), w.get_class_instance_name(), w.get_pid())
            app = self._shortcut_for_title(w, app) or app
            if app is not None:
                key = app.get_id()
            else:
                key = "wm:" + (w.get_class_group_name() or w.get_name() or str(xid)).lower()
            self._identity[xid] = (key, app)
        return self._identity[xid]

    @staticmethod
    def is_task(w):
        if w.is_skip_tasklist() or w.get_transient() is not None:
            return False
        return w.get_window_type() in (Wnck.WindowType.NORMAL, Wnck.WindowType.DIALOG,
                                       Wnck.WindowType.UTILITY)

    @staticmethod
    def on_monitor(w, monitor):
        x, y, width, height = w.get_geometry()
        scale = monitor.get_scale_factor()
        g = monitor.get_geometry()
        cx, cy = (x + width / 2) / scale, (y + height / 2) / scale
        return g.x <= cx < g.x + g.width and g.y <= cy < g.y + g.height

    def groups(self, monitor=None):
        groups = {}
        for desktop_id in self.settings.pinned_apps:
            app = app_info(desktop_id)
            if app is not None:
                groups[app.get_id()] = TaskGroup(app.get_id(), app, True)
        for w in self.screen.get_windows():
            if not self.is_task(w) or (monitor is not None and not self.on_monitor(w, monitor)):
                continue
            key, app = self.identify(w)
            group = groups.get(key)
            if group is None:
                group = groups[key] = TaskGroup(key, app, False)
            group.windows.append(w)
        result = list(groups.values())
        # Las ancladas, en su orden guardado; detrás, las abiertas en el orden elegido arrastrando
        # (las que no se han movido, al final y en el orden en que se abrieron).
        rank = {key: i for i, key in enumerate(self._session_order)}
        unpinned = [g for g in result if not g.pinned]
        unpinned.sort(key=lambda g: rank.get(g.key, len(rank)))
        return [g for g in result if g.pinned] + unpinned

    # -- Anclajes --

    def is_pinned(self, desktop_id):
        return desktop_id in self.settings.pinned_apps

    def set_pinned(self, desktop_id, pinned):
        pins = self.settings.pinned_apps
        if pinned and desktop_id not in pins:
            pins.append(desktop_id)
        elif not pinned and desktop_id in pins:
            pins.remove(desktop_id)
        self.settings.save()
        self.queue_changed()

    # -- Orden --

    def _pin_entries(self):
        """Entradas de pinned_apps con la clave de su grupo (None si la app ya no existe)."""
        result = []
        for entry in self.settings.pinned_apps:
            info = app_info(entry)
            result.append((entry, info.get_id() if info is not None else None))
        return result

    def move_pin(self, key, offset):
        """Mueve una app anclada `offset` puestos entre las ancladas visibles."""
        keys = [k for _, k in self._pin_entries() if k is not None]
        if key not in keys:
            return
        i = keys.index(key)
        j = max(0, min(len(keys) - 1, i + offset))
        keys.insert(j, keys.pop(i))
        self.set_order(keys, None)

    def set_order(self, pinned_keys, unpinned_keys):
        """Guarda el orden de las ancladas (y, si se da, el de las abiertas no ancladas)."""
        entries = self._pin_entries()
        by_key = {k: e for e, k in entries if k is not None}
        ordered = [by_key[k] for k in pinned_keys if k in by_key]
        # Las que no se mostraban (apps desinstaladas, otro monitor…) conservan su sitio al final.
        ordered += [e for e in self.settings.pinned_apps if e not in ordered]
        if ordered != self.settings.pinned_apps:
            self.settings.pinned_apps[:] = ordered
            self.settings.save()
        if unpinned_keys is not None:
            self._session_order = list(unpinned_keys) + [k for k in self._session_order
                                                         if k not in unpinned_keys]
        self.queue_changed()


def activate_window(w, timestamp):
    ws = w.get_workspace()
    if ws is not None and not w.is_pinned() and ws != w.get_screen().get_active_workspace():
        ws.activate(timestamp)
    w.activate(timestamp)


class TaskList(Gtk.EventBox):
    """Fila de botones de apps. Es un EventBox para recibir el movimiento del ratón (magnificación)."""

    def __init__(self, app, bar):
        super().__init__()
        self.app = app
        self.bar = bar
        self.buttons = {}
        self.box = Gtk.Box(spacing=0)
        self.add(self.box)
        self.set_visible_window(False)
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("leave-notify-event", self._on_leave)
        self._tick_id = 0
        self._last_frame = 0
        self._pressed = None          # botón pulsado con el botón izquierdo (posible arrastre)
        self._press_x = 0
        self._dragging = False
        self._refresh_deferred = False
        handler = app.tasks.connect("changed", self.refresh)
        self.connect("destroy", lambda *_: (app.tasks.disconnect(handler), self._stop_animation()))
        self.refresh()

    def refresh(self, *_):
        # Durante un arrastre, refrescar devolvería los botones a su orden guardado: se espera al soltar.
        if self._dragging:
            self._refresh_deferred = True
            return
        model = self.app.tasks
        monitor = None if self.app.settings.show_tasks_on_all_bars else self.bar.monitor
        groups = model.groups(monitor)
        active = model.screen.get_active_window()
        keys = set()
        for i, group in enumerate(groups):
            button = self.buttons.get(group.key)
            if button is None:
                button = self.buttons[group.key] = TaskButton(self.app, self.bar)
                self.box.pack_start(button, False, False, 0)
                button.show_all()
            button.update(group, active)
            self.box.reorder_child(button, i)
            keys.add(group.key)
        for key in list(self.buttons):
            if key not in keys:
                button = self.buttons.pop(key)
                if button is self._pressed:
                    self._pressed = None
                button.destroy()

    # -- Reordenar arrastrando --

    def press(self, button, event):
        self._pressed = button
        self._press_x = event.x_root

    def release(self):
        """Fin de la pulsación; True si fue un arrastre (entonces no cuenta como clic)."""
        dragged = self._dragging
        self._pressed = None
        if dragged:
            self._finish_drag()
        return dragged

    def _drag_motion(self, event):
        """Movimiento con el botón izquierdo pulsado; True si se está arrastrando un botón."""
        button = self._pressed
        if button is None or not event.state & Gdk.ModifierType.BUTTON1_MASK:
            if self._dragging:  # se perdió la suelta (p. ej. otro programa tomó el ratón)
                self._pressed = None
                self._finish_drag()
            return False
        if not self._dragging:
            if not self.app.settings.drag_to_reorder or button.group is None:
                return False
            threshold = Gtk.Settings.get_default().get_property("gtk-dnd-drag-threshold")
            if abs(event.x_root - self._press_x) < threshold:
                return False
            self._dragging = True
            button.dragged = True
            button.set_opacity(DRAGGED_OPACITY)
            self.reset_magnification()
        self._move_dragged(event.x_root)
        return True

    def _move_dragged(self, x_root):
        """Coloca el botón arrastrado donde está el ratón: tantos puestos como botones tengan su centro
        a la izquierda. Las ancladas solo se mueven entre ancladas y las abiertas entre ellas."""
        dragged = self._pressed
        buttons = self._ordered_buttons()
        index = 0
        for button in buttons:
            window = button.get_window()
            if button is dragged or window is None:
                continue
            alloc = button.get_allocation()
            _, ox, _ = window.get_origin()
            if ox + alloc.x + alloc.width / 2 < x_root:
                index += 1
        pinned_count = sum(1 for b in buttons if b.group is not None and b.group.pinned)
        if dragged.group.pinned:
            low, high = 0, pinned_count - 1
        else:
            low, high = pinned_count, len(buttons) - 1
        index = max(low, min(high, index))
        if buttons.index(dragged) != index:
            self.box.reorder_child(dragged, index)

    def _finish_drag(self):
        self._dragging = False
        buttons = self._ordered_buttons()
        for button in buttons:
            button.set_opacity(1.0)
        groups = [b.group for b in buttons if b.group is not None]
        self._refresh_deferred = False
        # Guarda el orden (las ancladas, en la configuración) y avisa a todas las barras.
        self.app.tasks.set_order([g.key for g in groups if g.pinned],
                                 [g.key for g in groups if not g.pinned])

    # -- Magnificación --

    def _ordered_buttons(self):
        return [c for c in self.box.get_children() if isinstance(c, TaskButton)]

    def _on_motion(self, _widget, event):
        if self._drag_motion(event):
            return True
        if not self.app.settings.magnify_task_icons:
            self.reset_magnification()
            return False
        buttons = self._ordered_buttons()
        # Posición del ratón en botones: índice del botón bajo él + fracción dentro de él.
        slot = None
        for i, button in enumerate(buttons):
            window = button.get_window()
            if window is None:
                continue
            alloc = button.get_allocation()
            _, ox, _ = window.get_origin()
            x = event.x_root - (ox + alloc.x)
            if alloc.width > 0 and 0 <= x < alloc.width:
                slot = i + x / alloc.width
                break
        if slot is None:
            return False
        for i, button in enumerate(buttons):
            distance = abs(i + 0.5 - slot)
            weight = 0.0 if distance >= MAGNIFY_RADIUS else math.cos(math.pi / 2 * distance / MAGNIFY_RADIUS)
            button.target_magnification = 1 + (MAX_MAGNIFICATION - 1) * weight
        self._start_animation()
        return False

    def _contains_root_point(self, x_root, y_root):
        """Si un punto de pantalla cae dentro del rectángulo de la fila de apps."""
        window = self.get_window()
        if window is None:
            return False
        alloc = self.get_allocation()
        _, ox, oy = window.get_origin()
        x, y = x_root - (ox + alloc.x), y_root - (oy + alloc.y)
        return 0 <= x < alloc.width and 0 <= y < alloc.height

    def _on_leave(self, _widget, event):
        """Salida del ratón de la fila o de un botón (los botones la reenvían: GTK no propaga «leave»).

        Las ventanas de entrada de los botones no son hijas de la del EventBox, así que pasar del hueco a un
        botón (o de un botón a otro) también genera «leave»: solo cuenta si el puntero queda fuera de la fila.
        """
        if self._contains_root_point(event.x_root, event.y_root):
            return False
        for button in self._ordered_buttons():
            button.target_magnification = 1.0
        self._start_animation()
        return False

    def _start_animation(self):
        if not self._tick_id:
            self._last_frame = 0
            self._tick_id = self.add_tick_callback(self._on_tick)

    def _stop_animation(self):
        if self._tick_id:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0

    def _on_tick(self, _widget, clock):
        """Un paso por fotograma: suavizado exponencial hacia el objetivo; se para al llegar."""
        now = clock.get_frame_time()   # µs
        dt = 0.016 if not self._last_frame else min(0.1, (now - self._last_frame) / 1e6)
        self._last_frame = now
        k = 1 - math.exp(-dt / SMOOTHING)
        moving = False
        for button in self._ordered_buttons():
            diff = button.target_magnification - button.magnification
            if abs(diff) < 0.002:
                button.set_magnification(button.target_magnification)
                continue
            button.set_magnification(button.magnification + diff * k)
            moving = True
        if not moving:
            self._tick_id = 0
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def reset_magnification(self):
        self._stop_animation()
        for button in self._ordered_buttons():
            button.target_magnification = 1.0
            button.set_magnification(1.0)

class TaskButton(Gtk.Button):
    def __init__(self, app, bar):
        super().__init__()
        self.app = app
        self.bar = bar
        self.group = None
        self._gicon_id = None
        self.magnification = 1.0
        self.target_magnification = 1.0
        self.dragged = False          # se acaba de arrastrar: la suelta no es un clic
        self._icon_size = ICON_SIZE
        # La ventana de entrada propia del botón tapa la del EventBox de TaskList: sin esta máscara
        # el movimiento del ratón no llega nunca a TaskList (que lo recibe por propagación).
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK)
        self.set_relief(Gtk.ReliefStyle.NONE)
        self.get_style_context().add_class("task")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.image = Gtk.Image()
        self.image.set_valign(Gtk.Align.CENTER)
        self.indicator = Gtk.Box()
        self.indicator.get_style_context().add_class("indicator")
        self.indicator.set_halign(Gtk.Align.CENTER)
        box.pack_start(self.image, True, True, 0)
        box.pack_end(self.indicator, False, False, 0)
        self.add(box)

        self.connect("clicked", self._on_clicked)
        self.connect("button-press-event", self._on_press)
        self.connect("button-release-event", self._on_release)
        # Con el botón pulsado, GtkButton se queda el movimiento y no lo propaga a TaskList: se reenvía.
        self.connect("motion-notify-event", self._on_motion)
        # GTK no propaga «leave» a los padres: se reenvía a TaskList para que sepa si el ratón salió de la fila.
        self.connect("leave-notify-event", self._on_leave)

    def update(self, group, active):
        self.group = group
        self._update_icon()
        ctx = self.get_style_context()
        wins = group.windows
        for cls, on in (("running", bool(wins)), ("active", active in wins),
                        ("urgent", any(w.needs_attention() for w in wins))):
            (ctx.add_class if on else ctx.remove_class)(cls)
        if len(wins) == 1 and wins[0].get_name():
            self.set_tooltip_text(f"{group.name}\n{wins[0].get_name()}" if group.app else wins[0].get_name())
        elif len(wins) > 1:
            self.set_tooltip_text(f"{group.name} — {len(wins)} ventanas")
        else:
            self.set_tooltip_text(group.name)

    def set_magnification(self, value):
        """Escala del icono (1 = normal): solo crece el icono; el botón no cambia de tamaño."""
        value = max(1.0, value)
        if value == self.magnification:
            return
        self.magnification = value
        # Tamaños pares: el icono crece igual por cada lado y no se descentra medio píxel (no tiembla).
        size = 2 * round(ICON_SIZE * value / 2)
        if size != self._icon_size:
            self._icon_size = size
            if self.group is not None:
                self._update_icon()

    def _update_icon(self):
        app = self.group.app
        gicon = app.get_icon() if app is not None else None
        size = self._icon_size
        if gicon_available(gicon, ICON_SIZE):
            if self._gicon_id != app.get_id():
                self.image.set_from_gicon(gicon, Gtk.IconSize.LARGE_TOOLBAR)
                self._gicon_id = app.get_id()
            self.image.set_pixel_size(size)
            return
        self._gicon_id = None
        if self.group.windows:
            set_pixbuf(self.image, self.group.windows[0].get_icon(), size, self.get_scale_factor())
        else:
            self.image.set_from_icon_name("application-x-executable", Gtk.IconSize.LARGE_TOOLBAR)
            self.image.set_pixel_size(size)

    # -- Acciones --

    def launch_new(self):
        g = self.group
        if g.app is not None:
            launch(g.app)
        elif g.windows and g.windows[0].get_pid():
            try:
                with open(f"/proc/{g.windows[0].get_pid()}/cmdline", "rb") as f:
                    argv = [a.decode() for a in f.read().split(b"\0") if a]
                if argv:
                    spawn(argv)
            except OSError as e:
                log.debug("No se pudo relanzar: %s", e)

    def _on_clicked(self, _btn):
        if self.dragged:
            self.dragged = False
            return
        wins = self.group.windows
        t = event_time(self)
        if not wins:
            self.launch_new()
        elif len(wins) == 1:
            w = wins[0]
            if w.is_active() and not w.is_minimized():
                w.minimize()
            else:
                activate_window(w, t)
        else:
            self._windows_menu(Gtk.get_current_event())

    def _on_press(self, _btn, event):
        if event.button == 1 and event.type == Gdk.EventType.BUTTON_PRESS:
            self.dragged = False
            task_list = self.get_ancestor(TaskList)
            if task_list is not None:
                task_list.press(self, event)
        if event.button == 3:
            self._context_menu(event)
            return True
        return False

    def _on_release(self, _btn, event):
        if event.button == 1:
            task_list = self.get_ancestor(TaskList)
            if task_list is not None and task_list.release():
                self.dragged = True
                # Si el ratón ya no está sobre el botón no llegará «clicked» para borrar la marca.
                GLib.idle_add(self._clear_dragged)
            return False
        if event.button == 2:
            self.launch_new()
            return True
        return False

    def _on_motion(self, _btn, event):
        task_list = self.get_ancestor(TaskList)
        return task_list is not None and task_list._drag_motion(event)

    def _clear_dragged(self):
        self.dragged = False
        return GLib.SOURCE_REMOVE

    def _on_leave(self, _btn, event):
        # False: el botón sigue haciendo lo suyo al salir el ratón (quitar el resaltado).
        task_list = self.get_ancestor(TaskList)
        if task_list is not None:
            task_list._on_leave(task_list, event)
        return False

    def _windows_menu(self, event):
        menu = Gtk.Menu()
        active = self.app.tasks.screen.get_active_window()
        for w in self.group.windows:
            title = w.get_name() or self.group.name
            img = Gtk.Image()
            set_pixbuf(img, w.get_mini_icon() or w.get_icon(), 16, self.get_scale_factor())
            item = menu_item(("● " if w == active else "") + title,
                             lambda w=w: activate_window(w, event_time(self)), icon=img)
            menu.append(item)
        popup_menu(menu, self, event, self.bar)

    def _context_menu(self, event):
        g = self.group
        menu = Gtk.Menu()
        if g.app is not None:
            actions = g.app.list_actions()
            for action in actions:
                menu.append(menu_item(g.app.get_action_name(action),
                                      lambda a=action: launch(g.app, action=a)))
            if actions:
                menu.append(Gtk.SeparatorMenuItem())
            img = Gtk.Image.new_from_gicon(g.app.get_icon(), Gtk.IconSize.MENU) if g.app.get_icon() else None
            menu.append(menu_item(g.app.get_display_name(), lambda: launch(g.app), icon=img))
            desktop_id = g.app.get_id()
            pinned = self.app.tasks.is_pinned(desktop_id)
            menu.append(menu_item("Desanclar de la barra de tareas" if pinned else "Anclar a la barra de tareas",
                                  lambda: self.app.tasks.set_pinned(desktop_id, not pinned),
                                  icon="view-pin-symbolic"))
            # Cambiar el orden solo está permitido con la opción de arrastrar activada.
            if pinned and self.app.settings.drag_to_reorder:
                pins = [b.group.key for b in self.get_parent().get_children()
                        if isinstance(b, TaskButton) and b.group is not None and b.group.pinned]
                index = pins.index(g.key) if g.key in pins else -1
                if index > 0:
                    menu.append(menu_item("Mover a la izquierda", lambda: self.app.tasks.move_pin(g.key, -1),
                                          icon="go-previous-symbolic"))
                if 0 <= index < len(pins) - 1:
                    menu.append(menu_item("Mover a la derecha", lambda: self.app.tasks.move_pin(g.key, 1),
                                          icon="go-next-symbolic"))
        if g.windows:
            def close_all():
                t = event_time(self)
                for w in list(g.windows):
                    w.close(t)
            menu.append(menu_item("Cerrar ventana" if len(g.windows) == 1 else "Cerrar todas las ventanas",
                                  close_all, icon="window-close-symbolic"))
        popup_menu(menu, self, event, self.bar)
