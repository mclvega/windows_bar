using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using WindowsBar.Views;

namespace WindowsBar.Services
{
    /// <summary>
    /// WPF trata el clic derecho sobre una opción de menú como un clic y la ejecuta. En Windows 11 ese clic
    /// nunca la ejecuta: muestra las opciones de esa entrada (p. ej. "Abrir ubicación del archivo"), si tiene.
    /// </summary>
    public static class MenuItemOptions
    {
        private static readonly ConditionalWeakTable<MenuItem, Func<IEnumerable<MenuItem>>> Options = new();

        public static void Register()
        {
            EventManager.RegisterClassHandler(typeof(MenuItem), UIElement.PreviewMouseRightButtonUpEvent,
                new MouseButtonEventHandler(MenuItem_PreviewMouseRightButtonUp));
        }

        /// <summary>Opciones que muestra el clic derecho sobre <paramref name="item"/> (se construyen al abrirlas).</summary>
        public static void Attach(MenuItem item, Func<IEnumerable<MenuItem>> options) => Options.AddOrUpdate(item, options);

        private static void MenuItem_PreviewMouseRightButtonUp(object sender, MouseButtonEventArgs e)
        {
            // El evento baja desde los MenuItem padres (submenús): solo cuenta el que está bajo el cursor.
            if (e.Handled || sender is not MenuItem item || ItemUnder(e.OriginalSource as DependencyObject) != item) return;
            e.Handled = true;

            if (!Options.TryGetValue(item, out var build)) return;
            var items = build().Where(i => i != null).ToList();
            if (items.Count == 0) return;

            var parent = ParentMenu(item);
            var target = parent?.PlacementTarget as UIElement;
            var host = target != null ? Window.GetWindow(target) as TaskbarWindow : null;
            if (parent != null) parent.IsOpen = false;

            DiagLog.Write($"[Menú] clic derecho sobre '{item.Header}' → {items.Count} opción(es)");
            var menu = new ContextMenu { PlacementTarget = target, Placement = PlacementMode.MousePoint };
            foreach (var option in items) menu.Items.Add(option);

            // ManagedShell no conoce este menú: mientras esté abierto la barra no se oculta.
            if (host != null)
            {
                menu.Opened += (_, _) => host.PopupOpened();
                menu.Closed += (_, _) => host.PopupClosed();
            }
            menu.IsOpen = true;
        }

        /// <summary>Opción de menú más cercana al elemento pulsado.</summary>
        private static MenuItem ItemUnder(DependencyObject source)
        {
            while (source != null && source is not MenuItem)
                source = source is Visual or System.Windows.Media.Media3D.Visual3D
                    ? VisualTreeHelper.GetParent(source)
                    : LogicalTreeHelper.GetParent(source);
            return source as MenuItem;
        }

        /// <summary>Menú contextual que contiene la opción (también desde un submenú).</summary>
        private static ContextMenu ParentMenu(MenuItem item)
        {
            DependencyObject current = item;
            while (current != null && current is not ContextMenu) current = LogicalTreeHelper.GetParent(current);
            return current as ContextMenu;
        }
    }
}
