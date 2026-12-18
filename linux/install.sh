#!/usr/bin/env bash
# Instala (o actualiza) WindowsBar para el usuario actual y la arranca.
#   - Copia el programa a ~/.local/share/windowsbar
#   - Crea el comando ~/.local/bin/windowsbar y la entrada del menú de aplicaciones
#   - Al arrancar, WindowsBar se registra para iniciarse con la sesión
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
dest="$data/windowsbar"
bin="$HOME/.local/bin/windowsbar"

# --- Dependencias ---
missing=$(python3 - <<'EOF'
import gi
need = [("Gtk", "3.0", "gir1.2-gtk-3.0"), ("Wnck", "3.0", "gir1.2-wnck-3.0"),
        ("XApp", "1.0", "gir1.2-xapp-1.0"), ("NM", "1.0", "gir1.2-nm-1.0"),
        ("UPowerGlib", "1.0", "gir1.2-upowerglib-1.0")]
out = []
for ns, ver, pkg in need:
    try:
        gi.require_version(ns, ver)
        __import__("gi.repository." + ns)
    except Exception:
        out.append(pkg)
print(" ".join(out))
EOF
)
for cmd in pactl:pulseaudio-utils xprop:x11-utils; do
    command -v "${cmd%%:*}" >/dev/null || missing="$missing ${cmd##*:}"
done
if [ -n "${missing// /}" ]; then
    echo "Faltan paquetes:$missing"
    echo "Instálalos con: sudo apt install$missing"
    exit 1
fi

# --- Cierra la instancia en marcha (restaura el escritorio) ---
if [ -x "$bin" ]; then
    "$bin" --quit >/dev/null 2>&1 || true
    sleep 1
fi

# --- Copia ---
rm -rf "$dest"
mkdir -p "$dest" "$(dirname "$bin")" "$data/applications"
cp -r "$here/windowsbar" "$dest/"
find "$dest" -name __pycache__ -type d -prune -exec rm -rf {} +

cat > "$bin" <<EOF
#!/bin/sh
PYTHONPATH="$dest\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -P -m windowsbar "\$@"
EOF
chmod +x "$bin"

cat > "$data/applications/windowsbar.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=WindowsBar
Comment=Barra de tareas estilo Windows 11
Exec=$bin
Icon=start-here
Categories=Utility;
EOF

cat > "$data/applications/windowsbar-settings.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Configuración de WindowsBar
Comment=Opciones de la barra de tareas
Exec=$bin --settings
Icon=preferences-desktop
Categories=Settings;
EOF

# --- Arranque, desacoplado de este terminal ---
setsid "$bin" >/dev/null 2>&1 < /dev/null &
echo "WindowsBar instalada en $dest y en marcha."
echo "Para quitarla: $here/uninstall.sh"
