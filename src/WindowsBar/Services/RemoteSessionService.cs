using System;
using System.Windows.Threading;
using Microsoft.Win32;
using WindowsBar.Interop;

namespace WindowsBar.Services
{
    /// <summary>
    /// Indica si la sesión actual es de escritorio remoto (RDP) y permite desconectarla. Desconectar no
    /// cierra las apps: la sesión sigue abierta y se puede reconectar.
    /// </summary>
    public class RemoteSessionService : ObservableObject, IDisposable
    {
        private readonly Dispatcher _dispatcher;
        private readonly DispatcherTimer _timer;
        private bool _isRemote;

        public bool IsRemote { get => _isRemote; private set => Set(ref _isRemote, value); }

        public RemoteSessionService(Dispatcher dispatcher)
        {
            _dispatcher = dispatcher;
            // Respaldo por si se pierde algún aviso de cambio de sesión.
            _timer = new DispatcherTimer(TimeSpan.FromSeconds(5), DispatcherPriority.Background, (_, _) => Refresh(), dispatcher);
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

        public void Disconnect()
        {
            DiagLog.Write("[Sesión] desconexión pedida desde la barra");
            if (!NativeMethods.WTSDisconnectSession(NativeMethods.WTS_CURRENT_SERVER_HANDLE, NativeMethods.WTS_CURRENT_SESSION, false))
            {
                DiagLog.Write($"[Sesión] WTSDisconnectSession falló (error {System.Runtime.InteropServices.Marshal.GetLastWin32Error()})");
            }
        }

        public void Dispose()
        {
            _timer.Stop();
            SystemEvents.SessionSwitch -= SystemEvents_SessionSwitch;
        }
    }
}
