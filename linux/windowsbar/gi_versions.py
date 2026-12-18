"""Fija las versiones de las bibliotecas GObject antes de importarlas en cualquier módulo."""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("Wnck", "3.0")
gi.require_version("XApp", "1.0")

# Opcionales: si faltan, los iconos de red o batería simplemente no se muestran.
for _ns, _ver in (("NM", "1.0"), ("UPowerGlib", "1.0")):
    try:
        gi.require_version(_ns, _ver)
    except ValueError:
        pass
