using System;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Threading;
using WindowsBar.Interop;
using WindowsBar.Views;

namespace WindowsBar.Services
{
    /// <summary>
    /// Con un menú contextual abierto, WPF usa el siguiente clic derecho solo para cerrarlo y lo descarta.
    /// En Windows 11 ese clic abre el menú de lo que haya debajo (el mismo botón u otro de la barra).
    /// Al soltar el botón derecho se repite el clic, y WPF abre el menú que corresponda.
    /// </summary>
    public static class ContextMenuReclick
    {
        /// <summary>Tiempo máximo esperando a que se suelte el botón derecho.</summary>
        private static readonly TimeSpan ReleaseTimeout = TimeSpan.FromSeconds(2);
        /// <summary>Mientras dura, un cierre de menú lo provoca nuestro clic repetido: no se repite otra vez.</summary>
        private static readonly TimeSpan ReplayGuard = TimeSpan.FromMilliseconds(500);

        private static DispatcherTimer _releaseTimer;
        private static DateTime _waitingSince;
        private static DateTime _ignoreUntil;
        private static int _openMenus;

        public static void Register()
        {
            EventManager.RegisterClassHandler(typeof(ContextMenu), ContextMenu.OpenedEvent, new RoutedEventHandler(Menu_Opened));
            EventManager.RegisterClassHandler(typeof(ContextMenu), ContextMenu.ClosedEvent, new RoutedEventHandler(Menu_Closed));
        }

        private static void Menu_Opened(object sender, RoutedEventArgs e) => _openMenus++;

        private static void Menu_Closed(object sender, RoutedEventArgs e)
        {
            _openMenus = Math.Max(0, _openMenus - 1);

            // Solo un cierre provocado por un clic derecho real sobre la barra.
            if (DateTime.Now < _ignoreUntil || !IsRightButtonDown() || !IsCursorOverBar()) return;

            _waitingSince = DateTime.Now;
            if (_releaseTimer == null)
            {
                _releaseTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(15) };
                _releaseTimer.Tick += ReleaseTimer_Tick;
            }
            _releaseTimer.Start();
        }

        private static void ReleaseTimer_Tick(object sender, EventArgs e)
        {
            if (IsRightButtonDown())
            {
                if (DateTime.Now - _waitingSince > ReleaseTimeout) _releaseTimer.Stop();
                return;
            }

            _releaseTimer.Stop();
            // Si WPF ya abrió un menú con ese clic, o el cursor salió de la barra, no se repite.
            if (_openMenus > 0 || !IsCursorOverBar()) return;

            _ignoreUntil = DateTime.Now + ReplayGuard;
            SendRightClick();
        }

        private static bool IsRightButtonDown()
            => (NativeMethods.GetAsyncKeyState(NativeMethods.VK_RBUTTON) & 0x8000) != 0;

        /// <summary>Si el cursor está sobre una barra de WindowsBar (no sobre otra app ni un menú).</summary>
        private static bool IsCursorOverBar()
        {
            if (!NativeMethods.GetCursorPos(out var pt)) return false;
            IntPtr hwnd = NativeMethods.GetAncestor(NativeMethods.WindowFromPoint(pt), NativeMethods.GA_ROOT);
            return hwnd != IntPtr.Zero && HwndSource.FromHwnd(hwnd)?.RootVisual is TaskbarWindow;
        }

        /// <summary>Clic derecho (pulsar y soltar) en la posición actual del cursor.</summary>
        private static void SendRightClick()
        {
            var inputs = new[] { Mouse(NativeMethods.MOUSEEVENTF_RIGHTDOWN), Mouse(NativeMethods.MOUSEEVENTF_RIGHTUP) };
            NativeMethods.SendInput((uint)inputs.Length, inputs, Marshal.SizeOf<NativeMethods.INPUT>());
        }

        private static NativeMethods.INPUT Mouse(uint flags) => new()
        {
            type = NativeMethods.INPUT_MOUSE,
            u = new NativeMethods.InputUnion { mi = new NativeMethods.MOUSEINPUT { dwFlags = flags } }
        };
    }
}
