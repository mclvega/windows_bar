"""Iconos del sistema (red, volumen, batería, micrófono) y panel de ajustes rápidos."""

import glob
import os
import re
import subprocess

from gi.repository import Gdk, Gio, GLib, GObject, Gtk

from .flyout import Flyout
from .util import C_ENV, Debouncer, die_with_parent, have, icon_image, log, run, spawn

try:
    from gi.repository import NM
except ImportError:
    NM = None
try:
    from gi.repository import UPowerGlib
except ImportError:
    UPowerGlib = None


class VolumeBackend(GObject.Object):
    """Volumen y silencio de la salida por defecto, y si alguna app está usando el micrófono (pactl)."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self):
        super().__init__()
        self.available = have("pactl")
        self.volume = 0
        self.muted = False
        self.mic_in_use = False
        self._refresh_soon = Debouncer(100, self.refresh)
        self._proc = None
        if self.available:
            self.refresh()
            self._subscribe()

    def _subscribe(self):
        # pactl subscribe vive tanto como la barra: muere con ella aunque se cierre de golpe.
        try:
            self._proc = subprocess.Popen(["pactl", "subscribe"], stdin=subprocess.DEVNULL,
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                          env=C_ENV, preexec_fn=die_with_parent)
        except OSError as e:
            log.warning("pactl subscribe: %s", e)
            return
        channel = GLib.IOChannel.unix_new(self._proc.stdout.fileno())
        GLib.io_add_watch(channel, GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN | GLib.IOCondition.HUP,
                          self._on_output)

    def _on_output(self, _channel, condition):
        data = os.read(self._proc.stdout.fileno(), 4096) if condition & GLib.IOCondition.IN else b""
        if not data:  # pactl terminó (p. ej. se reinició PipeWire): reintentar
            self.stop()
            GLib.timeout_add_seconds(3, lambda: self._subscribe() and False)
            return False
        text = data.decode(errors="replace")
        if any(k in text for k in ("sink", "server", "source-output")):
            self._refresh_soon()
        return True

    def stop(self):
        if self._proc is not None:
            if self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(1)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
            self._proc.stdout.close()
            self._proc = None

    def refresh(self):
        out = run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
        m = re.search(r"(\d+)%", out or "")
        volume = int(m.group(1)) if m else 0
        muted = "yes" in (run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"]) or "")
        outputs = run(["pactl", "list", "short", "source-outputs"]) or ""
        mic = any(line.strip() for line in outputs.splitlines())
        if (volume, muted, mic) != (self.volume, self.muted, self.mic_in_use):
            self.volume, self.muted, self.mic_in_use = volume, muted, mic
            self.emit("changed")

    def set_volume(self, percent):
        percent = max(0, min(100, int(percent)))
        run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{percent}%"])
        if self.muted and percent > 0:
            run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"])

    def toggle_mute(self):
        run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])

    def icon_name(self):
        if self.muted or self.volume == 0:
            return "audio-volume-muted-symbolic"
        if self.volume < 34:
            return "audio-volume-low-symbolic"
        if self.volume < 67:
            return "audio-volume-medium-symbolic"
        return "audio-volume-high-symbolic"

    def description(self):
        return "Volumen: silenciado" if self.muted else f"Volumen: {self.volume} %"


class BrightnessBackend:
    """Brillo de la pantalla interna. Se lee de /sys/class/backlight y se cambia con el ayudante
    del gestor de energía de Xfce (polkit lo permite sin contraseña en la sesión activa)."""

    HELPER = "/usr/sbin/xfpm-power-backlight-helper"
    MIN_PERCENT = 5  # nunca dejar la pantalla en negro

    def __init__(self):
        self.device = None
        for path in sorted(glob.glob("/sys/class/backlight/*")):
            if os.path.exists(os.path.join(path, "max_brightness")):
                self.device = path
                break
        self.setter = None
        if os.access(self.HELPER, os.X_OK) and have("pkexec"):
            self.setter = lambda v: ["pkexec", self.HELPER, "--set-brightness", str(v)]
        elif have("brightnessctl"):
            self.setter = lambda v: ["brightnessctl", "-q", "set", str(v)]
        self._proc = None
        self._pending = None

    @property
    def available(self):
        return self.device is not None and self.setter is not None

    def _read(self, name):
        try:
            with open(os.path.join(self.device, name)) as f:
                return int(f.read().strip())
        except (OSError, ValueError):
            return 0

    def percent(self):
        maximum = self._read("max_brightness")
        return round(self._read("brightness") * 100 / maximum) if maximum else 0

    def set_percent(self, percent):
        maximum = self._read("max_brightness")
        if not maximum:
            return
        percent = max(self.MIN_PERCENT, min(100, percent))
        self._pending = max(1, round(percent * maximum / 100))
        self._apply()

    def _apply(self):
        # Mientras se arrastra el control solo se aplica el último valor: un proceso cada vez.
        if self._proc is not None or self._pending is None:
            return
        value, self._pending = self._pending, None
        try:
            self._proc = subprocess.Popen(self.setter(value), stdin=subprocess.DEVNULL,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            log.warning("No se pudo cambiar el brillo: %s", e)
            return
        GLib.child_watch_add(GLib.PRIORITY_DEFAULT, self._proc.pid, self._done)

    def _done(self, _pid, _status):
        if self._proc is not None:
            self._proc.poll()  # recoge el estado para que no quede un proceso zombi
        self._proc = None
        self._apply()


class NetworkBackend(GObject.Object):
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self):
        super().__init__()
        self.client = None
        if NM is not None:
            try:
                self.client = NM.Client.new(None)
            except GLib.Error as e:
                log.info("NetworkManager no disponible: %s", e.message)
        self.available = self.client is not None
        if self.available:
            for prop in ("primary-connection", "state", "connectivity", "wireless-enabled"):
                self.client.connect(f"notify::{prop}", lambda *_: self.emit("changed"))
            # La intensidad de la señal Wi-Fi cambia sin aviso del cliente: sondeo suave.
            GLib.timeout_add_seconds(10, lambda: self.emit("changed") or True)

    def wifi_enabled(self):
        return bool(self.client and self.client.wireless_get_enabled())

    def set_wifi_enabled(self, enabled):
        run(["nmcli", "radio", "wifi", "on" if enabled else "off"])

    def status(self):
        """(nombre de icono, descripción)."""
        c = self.client
        if c is None:
            return "network-offline-symbolic", "Red no disponible"
        ac = c.get_primary_connection()
        if ac is None or c.get_state() < NM.State.CONNECTED_LOCAL:
            return "network-offline-symbolic", "Sin conexión"
        name = ac.get_id()
        limited = c.get_connectivity() in (NM.ConnectivityState.LIMITED, NM.ConnectivityState.PORTAL)
        suffix = " (sin Internet)" if limited else ""
        ctype = ac.get_connection_type()
        if ctype == "802-11-wireless":
            strength = 0
            for dev in ac.get_devices():
                if isinstance(dev, NM.DeviceWifi) and dev.get_active_access_point():
                    strength = dev.get_active_access_point().get_strength()
            level = ("excellent" if strength > 80 else "good" if strength > 55
                     else "ok" if strength > 30 else "weak" if strength > 5 else "none")
            icon = "network-wireless-no-route-symbolic" if limited else f"network-wireless-signal-{level}-symbolic"
            return icon, f"{name}: Wi-Fi, {strength} %{suffix}"
        if ctype == "802-3-ethernet":
            return ("network-wired-no-route-symbolic" if limited else "network-wired-symbolic"), f"{name}: cable{suffix}"
        if ctype in ("vpn", "wireguard"):
            return "network-vpn-symbolic", f"{name}: VPN{suffix}"
        return "network-transmit-receive-symbolic", f"{name}{suffix}"


class BatteryBackend(GObject.Object):
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self):
        super().__init__()
        self.device = None
        if UPowerGlib is not None:
            try:
                self.device = UPowerGlib.Client.new().get_display_device()
            except (GLib.Error, TypeError) as e:
                log.info("UPower no disponible: %s", e)
        if self.device is not None:
            self.device.connect("notify", lambda *_: self.emit("changed"))

    @property
    def available(self):
        return self.device is not None and self.device.props.is_present

    @property
    def percent(self):
        return round(self.device.props.percentage) if self.device is not None else 0

    def status(self):
        d = self.device
        percent = self.percent
        state = d.props.state
        S = UPowerGlib.DeviceState
        if state == S.CHARGING:
            text = f"Batería: {percent} %, cargando"
        elif state == S.FULLY_CHARGED:
            text = f"Batería: {percent} %, cargada"
        elif state == S.DISCHARGING and d.props.time_to_empty > 0:
            mins = d.props.time_to_empty // 60
            text = f"Batería: {percent} %, quedan {mins // 60} h {mins % 60:02d} min"
        else:
            text = f"Batería: {percent} %"
        return d.props.icon_name or "battery-missing-symbolic", text


class SystemIcons(Gtk.Button):
    """Grupo de iconos de red, volumen y batería: un clic abre los ajustes rápidos, la rueda cambia el volumen."""

    def __init__(self, app, bar):
        super().__init__()
        self.app = app
        self.bar = bar
        self.set_relief(Gtk.ReliefStyle.NONE)
        self.get_style_context().add_class("sysicons")
        box = Gtk.Box(spacing=8)
        self.net = icon_image("network-offline-symbolic", 16)
        self.vol = icon_image("audio-volume-high-symbolic", 16)
        self.bat = icon_image("battery-missing-symbolic", 16)
        for img in (self.net, self.vol, self.bat):
            box.pack_start(img, False, False, 0)
            img.set_no_show_all(True)
        self.bat_percent = Gtk.Label()
        self.bat_percent.get_style_context().add_class("battery-percent")
        self.bat_percent.set_no_show_all(True)
        box.pack_start(self.bat_percent, False, False, 0)
        self.add(box)
        self.quick = QuickSettings(app)
        self.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.connect("scroll-event", self._on_scroll)
        self.connect("clicked", lambda *_: self.quick.toggle(self.bar, self, "right"))

        handlers = [(b, b.connect("changed", self.refresh)) for b in (app.network, app.volume, app.battery)]
        self.connect("destroy", lambda *_: ([b.disconnect(h) for b, h in handlers], self.quick.destroy()))
        self._scroll_acc = 0.0
        self.refresh()

    def refresh(self, *_):
        tips = []
        a = self.app
        if a.network.available:
            icon, text = a.network.status()
            self.net.set_from_icon_name(icon, Gtk.IconSize.BUTTON)
            tips.append(text)
        self.net.set_visible(a.network.available)
        if a.volume.available:
            self.vol.set_from_icon_name(a.volume.icon_name(), Gtk.IconSize.BUTTON)
            tips.append(a.volume.description())
        self.vol.set_visible(a.volume.available)
        if a.battery.available:
            icon, text = a.battery.status()
            self.bat.set_from_icon_name(icon, Gtk.IconSize.BUTTON)
            self.bat_percent.set_text(f"{a.battery.percent} %")
            tips.append(text)
        self.bat.set_visible(a.battery.available)
        self.bat_percent.set_visible(a.battery.available)
        for img in (self.net, self.vol, self.bat):
            img.set_pixel_size(16)
        self.set_tooltip_text("\n".join(tips) or None)

    def _on_scroll(self, _w, event):
        vol = self.app.volume
        if not vol.available:
            return False
        step = 0
        if event.direction == Gdk.ScrollDirection.UP:
            step = 1
        elif event.direction == Gdk.ScrollDirection.DOWN:
            step = -1
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            self._scroll_acc -= event.get_scroll_deltas()[2]
            if abs(self._scroll_acc) >= 1:
                step = int(self._scroll_acc)
                self._scroll_acc -= step
        if step:
            vol.set_volume(vol.volume + 2 * step)
        return True


class MicIndicator(Gtk.Image):
    """Aviso de micrófono en uso, a la izquierda del grupo de iconos (como en Windows 11)."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.set_from_icon_name("audio-input-microphone-symbolic", Gtk.IconSize.BUTTON)
        self.set_pixel_size(16)
        self.get_style_context().add_class("mic-in-use")
        self.set_tooltip_text("Una aplicación está usando el micrófono")
        self.set_margin_start(6)
        self.set_margin_end(6)
        self.set_no_show_all(True)
        handler = app.volume.connect("changed", self.refresh)
        self.connect("destroy", lambda *_: app.volume.disconnect(handler))
        self.refresh()

    def refresh(self, *_):
        self.set_visible(self.app.volume.mic_in_use)


class QuickSettings(Flyout):
    def __init__(self, app):
        super().__init__(app, "quick-settings")
        self.set_size_request(360, -1)
        self._updating = False

        # Mosaicos
        tiles = Gtk.Box(spacing=8, homogeneous=True)
        self.wifi_tile = Gtk.ToggleButton()
        self.wifi_tile.get_style_context().add_class("tile")
        self.wifi_tile.add(self._tile_content("network-wireless-symbolic", "Wi-Fi"))
        self.wifi_tile.connect("toggled", self._on_wifi_toggled)
        tiles.pack_start(self.wifi_tile, True, True, 0)
        for label, icon, cmd in (("Red", "preferences-system-network-symbolic", ["nm-connection-editor"]),
                                 ("Sonido", "audio-speakers-symbolic", ["pavucontrol"]),
                                 ("Energía", "battery-good-symbolic", ["xfce4-power-manager-settings"])):
            if not have(cmd[0]):
                continue
            b = Gtk.Button()
            b.get_style_context().add_class("tile")
            b.add(self._tile_content(icon, label))
            b.connect("clicked", lambda _b, c=cmd: (self.close_flyout(), spawn(c)))
            tiles.pack_start(b, True, True, 0)
        self.body.pack_start(tiles, False, False, 0)

        # Brillo (encima del volumen, como en Windows 11)
        brow = Gtk.Box(spacing=8)
        brow.pack_start(icon_image("display-brightness-symbolic", 16), False, False, 0)
        self.bright_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,
                                                     BrightnessBackend.MIN_PERCENT, 100, 1)
        self.bright_scale.set_draw_value(False)
        self.bright_scale.connect("value-changed", self._on_brightness)
        self.bright_label = Gtk.Label(label="0")
        self.bright_label.set_width_chars(3)
        brow.pack_start(self.bright_scale, True, True, 0)
        brow.pack_start(self.bright_label, False, False, 0)
        self.bright_row = brow
        self.body.pack_start(brow, False, False, 0)

        # Volumen
        vrow = Gtk.Box(spacing=8)
        self.mute_btn = Gtk.Button()
        self.mute_btn.set_relief(Gtk.ReliefStyle.NONE)
        self.mute_img = icon_image("audio-volume-high-symbolic", 16)
        self.mute_btn.add(self.mute_img)
        self.mute_btn.connect("clicked", lambda *_: app.volume.toggle_mute())
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.scale.set_draw_value(False)
        self.scale.connect("value-changed", self._on_scale)
        self.vol_label = Gtk.Label(label="0")
        self.vol_label.set_width_chars(3)
        vrow.pack_start(self.mute_btn, False, False, 0)
        vrow.pack_start(self.scale, True, True, 0)
        vrow.pack_start(self.vol_label, False, False, 0)
        self.vol_row = vrow
        self.body.pack_start(vrow, False, False, 0)

        # Estado
        self.net_label = Gtk.Label(xalign=0)
        self.net_label.set_ellipsize(3)
        self.bat_label = Gtk.Label(xalign=0)
        self.body.pack_start(self.net_label, False, False, 0)
        self.body.pack_start(self.bat_label, False, False, 0)

        # Pie
        footer = Gtk.Box()
        footer.get_style_context().add_class("flyout-footer")
        if have("xfce4-settings-manager"):
            cfg = Gtk.Button()
            cfg.set_relief(Gtk.ReliefStyle.NONE)
            cfg.add(icon_image("emblem-system-symbolic", 16))
            cfg.set_tooltip_text("Configuración")
            cfg.connect("clicked", lambda *_: (self.close_flyout(), spawn(["xfce4-settings-manager"])))
            footer.pack_end(cfg, False, False, 0)
        self.body.pack_end(footer, False, False, 0)

        handlers = [(b, b.connect("changed", lambda *_: self.get_visible() and self.refresh()))
                    for b in (app.network, app.volume, app.battery)]
        self.connect("destroy", lambda *_: [b.disconnect(h) for b, h in handlers])

    @staticmethod
    def _tile_content(icon, label):
        """Icono y texto de un mosaico, centrados juntos en ambos ejes."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.CENTER)
        image = icon_image(icon, 16)
        image.set_halign(Gtk.Align.CENTER)
        box.pack_start(image, False, False, 0)
        box.pack_start(Gtk.Label(label=label), False, False, 0)
        return box

    def before_show(self):
        self.refresh()

    def refresh(self):
        a = self.app
        self._updating = True
        self.wifi_tile.set_active(a.network.wifi_enabled())
        self.wifi_tile.set_visible(a.network.available)
        # El brillo puede haber cambiado con las teclas del portátil: se relee al abrir.
        self.bright_row.set_visible(a.brightness.available)
        if a.brightness.available:
            percent = a.brightness.percent()
            self.bright_scale.set_value(percent)
            self.bright_label.set_text(str(percent))
        self.vol_row.set_visible(a.volume.available)
        self.scale.set_value(a.volume.volume)
        self.vol_label.set_text(str(a.volume.volume))
        self.mute_img.set_from_icon_name(a.volume.icon_name(), Gtk.IconSize.BUTTON)
        self.net_label.set_text(a.network.status()[1] if a.network.available else "")
        self.bat_label.set_text(a.battery.status()[1] if a.battery.available else "")
        self.bat_label.set_visible(a.battery.available)
        self._updating = False

    def _on_scale(self, scale):
        if not self._updating:
            self.app.volume.set_volume(scale.get_value())
            self.vol_label.set_text(str(int(scale.get_value())))

    def _on_brightness(self, scale):
        if not self._updating:
            value = int(scale.get_value())
            self.app.brightness.set_percent(value)
            self.bright_label.set_text(str(value))

    def _on_wifi_toggled(self, btn):
        if not self._updating:
            self.app.network.set_wifi_enabled(btn.get_active())
