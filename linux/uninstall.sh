#!/usr/bin/env bash
# Desinstala WindowsBar y devuelve el panel de Xfce y la tecla Super a su estado anterior.
# La configuración (~/.config/windowsbar) se conserva.
set -uo pipefail

data="${XDG_DATA_HOME:-$HOME/.local/share}"
bin="$HOME/.local/bin/windowsbar"

if [ -x "$bin" ]; then
    "$bin" --quit >/dev/null 2>&1   # cierra la instancia en marcha y restaura
    sleep 1
    "$bin" --restore >/dev/null 2>&1  # por si no estaba en marcha
fi

rm -f "$bin" \
      "$data/applications/windowsbar.desktop" \
      "$data/applications/windowsbar-settings.desktop" \
      "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/windowsbar.desktop"
rm -rf "$data/windowsbar"

pgrep -x xfce4-panel >/dev/null || (setsid xfce4-panel >/dev/null 2>&1 < /dev/null &)
echo "WindowsBar desinstalada."
