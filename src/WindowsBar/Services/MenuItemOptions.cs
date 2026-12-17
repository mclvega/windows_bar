using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace WindowsBar.Services
{
    /// <summary>
    /// WPF trata el clic derecho sobre una opción de menú como un clic y la ejecuta. En Windows 11 ese clic
    /// nunca la ejecuta: muestra las opciones de esa entrada (p. ej. "Abrir ubicación del archivo"), si tiene.
    /// </summary>
    public static class MenuItemOptions
    {
        private static readonly ConditionalWeakTable<MenuItem, Func<IEnumerable<MenuItem>>> Options = new();

        /// <summary>Opciones con el submenú relleno por nosotros (se vacía al cerrarse).</summary>
        private static readonly ConditionalWeakTable<MenuItem, object> Populated = new();

        /// <summary>Entrada a la que pertenece cada opción (WPF lanza el clic cuando el submenú ya se cerró).</summary>
        private static readonly ConditionalWeakTable<MenuItem, MenuItem> OptionOwner = new();

        public static void Register()
        {
            EventManager.RegisterClassHandler(typeof(MenuItem), UIElement.PreviewMouseRightButtonUpEvent,
                new MouseButtonEventHandler(MenuItem_PreviewMouseRightButtonUp));
            EventManager.RegisterClassHandler(typeof(MenuItem), MenuItem.ClickEvent,
                new RoutedEventHandler(MenuItem_Click));
            EventManager.RegisterClassHandler(typeof(MenuItem), MenuItem.SubmenuClosedEvent,
                new RoutedEventHandler(MenuItem_SubmenuClosed));
        }

        /// <summary>Opciones que muestra el clic derecho sobre <paramref name="item"/> (se construyen al abrirlas).</summary>
        public static void Attach(MenuItem item, Func<IEnumerable<MenuItem>> options) => Options.AddOrUpdate(item, options);

        private static void MenuItem_PreviewMouseRightButtonUp(object sender, MouseButtonEventArgs e)
        {
            // El evento baja desde los MenuItem padres (submenús): solo cuenta el que está bajo el cursor.
            if (e.Handled || sender is not MenuItem item || ItemUnder(e.OriginalSource as DependencyObject) != item) return;
            e.Handled = true;

            if (!Options.TryGetValue(item, out var build)) return;
            if (item.IsSubmenuOpen) return;
            if (Populated.TryGetValue(item, out _)) item.Items.Clear();
            var items = build().Where(i => i != null).ToList();
            if (items.Count == 0) return;

            // Como submenú de la propia opción: forma parte del mismo menú, que sigue abierto.
            foreach (var option in items)
            {
                OptionOwner.AddOrUpdate(option, item);
                item.Items.Add(option);
            }
            Populated.AddOrUpdate(item, null);
            DiagLog.Write($"[Menú] clic derecho sobre '{item.Header}' → {items.Count} opción(es)");
            item.Dispatcher.BeginInvoke(new Action(() =>
            {
                item.Focus();
                item.IsSubmenuOpen = true;
            }), System.Windows.Threading.DispatcherPriority.Input);
        }

        /// <summary>
        /// El clic en una de sus opciones sube hasta la opción que las muestra: se detiene ahí para que
        /// esta no se ejecute también (p. ej. "Anclar" no debe abrir además la tarea).
        /// </summary>
        private static void MenuItem_Click(object sender, RoutedEventArgs e)
        {
            if (sender is MenuItem item && e.OriginalSource is MenuItem option && option != item
                && OptionOwner.TryGetValue(option, out var owner) && owner == item)
                e.Handled = true;
        }

        /// <summary>Al cerrarse sus opciones, la opción vuelve a ser normal (el clic izquierdo la ejecuta).</summary>
        private static void MenuItem_SubmenuClosed(object sender, RoutedEventArgs e)
        {
            if (sender is not MenuItem item || e.OriginalSource != item || !Populated.TryGetValue(item, out _)) return;
            Populated.Remove(item);
            item.Dispatcher.BeginInvoke(new Action(() => { if (!item.IsSubmenuOpen) item.Items.Clear(); }));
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
    }
}
