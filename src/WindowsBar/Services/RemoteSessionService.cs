using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows;
using System.Windows.Threading;
using Microsoft.Win32;
using WindowsBar.Interop;

namespace WindowsBar.Services
{
    /// <summary>
    /// Indica si la sesión actual es de escritorio remoto (RDP) y pide al equipo cliente que minimice
    /// su ventana de Remmina. Desde el servidor no se puede mandar nada al cliente salvo por los canales
    /// redirigidos, así que se usa el portapapeles: se copia <see cref="MinimizeSignalPrefix"/> (más una
    /// marca de tiempo para que cada clic sea un cambio nuevo), un programa del lado Linux lo detecta y
    /// minimiza Remmina, y al rato se devuelve el portapapeles a lo que tenía.
    /// </summary>
    public class RemoteSessionService : ObservableObject, IDisposable
    {
        private readonly Dispatcher _dispatcher;
        private readonly DispatcherTimer _timer;
        private readonly DispatcherTimer _restoreTimer;
        private IDataObject _savedClipboard;
        private string _pendingSignal;

        /// <summary>Texto que el lado Linux reconoce como orden de minimizar Remmina.</summary>
        public const string MinimizeSignalPrefix = "windowsbar:minimize-remmina:";

        /// <summary>Tiempo que se deja la señal en el portapapeles para que el cliente la lea.</summary>
        private static readonly TimeSpan RestoreDelay = TimeSpan.FromSeconds(2);
        private bool _isRemote;

        public bool IsRemote { get => _isRemote; private set => Set(ref _isRemote, value); }

        public RemoteSessionService(Dispatcher dispatcher)
        {
            _dispatcher = dispatcher;
            // Respaldo por si se pierde algún aviso de cambio de sesión.
            _timer = new DispatcherTimer(TimeSpan.FromSeconds(5), DispatcherPriority.Background, (_, _) => Refresh(), dispatcher);
            _restoreTimer = new DispatcherTimer(DispatcherPriority.Normal, dispatcher) { Interval = RestoreDelay };
            _restoreTimer.Tick += (_, _) => RestoreClipboard();
            SystemEvents.SessionSwitch += SystemEvents_SessionSwitch;
            Refresh();
        }

        private void SystemEvents_SessionSwitch(object sender, SessionSwitchEventArgs e)
        {
            if (e.Reason is SessionSwitchReason.RemoteConnect or SessionSwitchReason.RemoteDisconnect
                or SessionSwitchReason.ConsoleConnect or SessionSwitchReason.ConsoleDisconnect
                or SessionSwitchReason.SessionUnlock)
            {
                _dispatcher.BeginInvoke(new Action(Refresh));
            }
        }

        private void Refresh() => IsRemote = NativeMethods.GetSystemMetrics(NativeMethods.SM_REMOTESESSION) != 0;

        /// <summary>Pide al cliente (Remmina) que minimice su ventana, a través del portapapeles.</summary>
        public void MinimizeClient()
        {
            DiagLog.Write("[Sesión] minimizar Remmina pedido desde la barra");
            // Con un clic anterior todavía pendiente se conserva el portapapeles guardado entonces,
            // no la señal que hay ahora.
            if (_pendingSignal == null) _savedClipboard = SnapshotClipboard();

            string signal = MinimizeSignalPrefix + DateTime.UtcNow.Ticks;
            if (!TryClipboard(() => Clipboard.SetDataObject(signal, true)))
            {
                DiagLog.Write("[Sesión] no se pudo escribir la señal en el portapapeles");
                return;
            }
            _pendingSignal = signal;
            _restoreTimer.Stop();
            _restoreTimer.Start();
        }

        private void RestoreClipboard()
        {
            _restoreTimer.Stop();
            string signal = _pendingSignal;
            IDataObject saved = _savedClipboard;
            _pendingSignal = null;
            _savedClipboard = null;

            // Si mientras tanto se copió otra cosa, no se pisa.
            string current = null;
            TryClipboard(() => current = Clipboard.ContainsText() ? Clipboard.GetText() : null);
            if (current != signal) return;

            TryClipboard(() =>
            {
                if (saved != null) Clipboard.SetDataObject(saved, true);
                else Clipboard.Clear();
            });
        }

        /// <summary>
        /// Copia de todo lo que se pueda leer del portapapeles. Hay que leerlo ya: el objeto que da
        /// Windows deja de servir en cuanto se copia otra cosa.
        /// </summary>
        private static IDataObject SnapshotClipboard()
        {
            IDataObject copy = null;
            TryClipboard(() =>
            {
                IDataObject source = Clipboard.GetDataObject();
                if (source == null) return;
                var data = new DataObject();
                bool any = false;
                foreach (string format in source.GetFormats(false))
                {
                    try
                    {
                        object value = source.GetData(format, false);
                        if (value == null) continue;
                        data.SetData(format, value, false);
                        any = true;
                    }
                    catch (Exception) { } // formatos que no se pueden leer: se pierden
                }
                if (any) copy = data;
            });
            return copy;
        }

        /// <summary>El portapapeles puede estar ocupado por otra app un instante: se reintenta.</summary>
        private static bool TryClipboard(Action action)
        {
            for (int attempt = 0; ; attempt++)
            {
                try
                {
                    action();
                    return true;
                }
                catch (ExternalException ex) // COMException incluida (CLIPBRD_E_CANT_OPEN)
                {
                    if (attempt >= 4)
                    {
                        DiagLog.Write($"[Sesión] portapapeles ocupado: {ex.Message}");
                        return false;
                    }
                    Thread.Sleep(50);
                }
            }
        }

        public void Dispose()
        {
            _timer.Stop();
            if (_pendingSignal != null) RestoreClipboard();
            SystemEvents.SessionSwitch -= SystemEvents_SessionSwitch;
        }
    }
}
