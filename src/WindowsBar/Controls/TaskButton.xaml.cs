using System;
using System.Collections.Generic;
using System.Collections.Specialized;
using System.Diagnostics;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;
using ManagedShell.Interop;
using ManagedShell.WindowsTasks;
using WindowsBar.Services;
using WindowsBar.Views;

namespace WindowsBar.Controls
{
    /// <summary>Botón de una app en la barra (DataContext = <see cref="TaskGroup"/>).</summary>
    public partial class TaskButton : UserControl
    {
        private TaskGroup _group;
        private bool _wasActiveOnPress;
        private readonly HashSet<ApplicationWindow> _rectHandlers = new();

        public TaskButton()
        {
            InitializeComponent();
            _dragHoverTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(DragHoverDelayMs) };
            _dragHoverTimer.Tick += DragHoverTimer_Tick;
            _dragWatchTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(DragWatchIntervalMs) };
            _dragWatchTimer.Tick += DragWatchTimer_Tick;
        }

        private TaskbarWindow Host => Window.GetWindow(this) as TaskbarWindow;

        #region Magnificación
        private double _magnification = 1;

        /// <summary>Escala hacia la que anima el icono (la fija <see cref="TaskList"/> según el ratón).</summary>
        public double TargetMagnification { get; set; } = 1;

        /// <summary>
        /// Escala actual del icono (1 = normal). Es una escala de render: no cambia el tamaño del botón ni
        /// recoloca nada, así que no tiembla y el icono nunca se sale de la barra.
        /// </summary>
        public double Magnification
        {
            get => _magnification;
            set
            {
                value = Math.Max(1, value);
                if (value == _magnification) return;
                _magnification = value;
                IconScale.ScaleX = IconScale.ScaleY = value;
            }
        }
        #endregion

        private void TaskButton_Loaded(object sender, RoutedEventArgs e)
        {
            _group = DataContext as TaskGroup;
            if (_group == null) return;
            _group.Windows.CollectionChanged += Windows_CollectionChanged;
            SyncButtonRectHandlers();
        }

        private void TaskButton_Unloaded(object sender, RoutedEventArgs e)
        {
            EndDragHover();
            if (_group != null) _group.Windows.CollectionChanged -= Windows_CollectionChanged;
            foreach (var w in _rectHandlers) w.GetButtonRect -= Window_GetButtonRect;
            _rectHandlers.Clear();
            _group = null;
        }

        private void Windows_CollectionChanged(object sender, NotifyCollectionChangedEventArgs e) => SyncButtonRectHandlers();

        /// <summary>
        /// Windows pregunta dónde está el botón de cada ventana para animar el minimizado hacia él.
        /// </summary>
        private void SyncButtonRectHandlers()
        {
            var current = _group?.Windows.ToList() ?? new List<ApplicationWindow>();
            foreach (var w in current.Where(w => _rectHandlers.Add(w)))
                w.GetButtonRect += Window_GetButtonRect;
            foreach (var gone in _rectHandlers.Where(w => !current.Contains(w)).ToList())
            {
                gone.GetButtonRect -= Window_GetButtonRect;
                _rectHandlers.Remove(gone);
            }
        }

        private void Window_GetButtonRect(ref NativeMethods.ShortRect rect)
        {
            var host = Host;
            if (host == null || !IsVisible) return;

            // Con varias barras mostrando la misma ventana, responde la del monitor de la ventana.
            var window = _group?.Windows.FirstOrDefault();
            if (window != null && window.HMonitor != host.Screen.HMonitor && !host.Screen.Primary) return;

            Point topLeft = PointToScreen(new Point(0, 0));
            Point bottomRight = PointToScreen(new Point(ActualWidth, ActualHeight));
            rect.Left = (short)topLeft.X;
            rect.Top = (short)topLeft.Y;
            rect.Right = (short)bottomRight.X;
            rect.Bottom = (short)bottomRight.Y;
        }

        #region Clics
        private void AppButton_PreviewMouseLeftButtonDown(object sender, MouseButtonEventArgs e)
        {
            // Se guarda antes de que el clic cambie el foco.
            _wasActiveOnPress = _group?.IsActive == true;
        }

        private void AppButton_Click(object sender, RoutedEventArgs e)
        {
            if (_group == null) return;

            // Solo cuentan ventanas que siguen existiendo y se pueden mostrar: al cerrar una app a veces
            // queda registrada una ventana fantasma y la barra intentaba "traerla al frente" en vez de abrir la app.
            var windows = _group.Windows.Where(IsRealWindow).ToList();
            DiagLog.Write($"[Clic] '{_group.Name}' ventanas={_group.Windows.Count} reales={windows.Count} anclada={_group.IsPinned}");

            if (windows.Count == 0 || (Keyboard.Modifiers & ModifierKeys.Shift) != 0)
            {
                Preview?.Close();
                Launch();
                return;
            }

            if (windows.Count == 1)
            {
                Preview?.Close();
                var w = windows[0];

                // En otra pantalla: se trae a la de esta barra (sin minimizarla aunque fuera la activa).
                if (!LaunchPlacer.IsOnScreen(w.Handle, Host))
                {
                    LaunchPlacer.MoveToScreen(w.Handle, Host, _group.Name);
                    w.BringToFront();
                    return;
                }

                if (_wasActiveOnPress && w.CanMinimize) w.Minimize();
                else w.BringToFront();
                return;
            }

            // Ctrl+clic: ir rotando entre las ventanas de la app (la elegida se trae a esta pantalla).
            if ((Keyboard.Modifiers & ModifierKeys.Control) != 0)
            {
                int active = windows.FindIndex(w => w.State == ApplicationWindow.WindowState.Active);
                var next = windows[(active + 1) % windows.Count];
                LaunchPlacer.MoveToScreen(next.Handle, Host, _group.Name);
                next.BringToFront();
                return;
            }

            // Varias ventanas: miniaturas para elegir cuál traer al frente.
            Preview?.ShowNow(AppButton, _group);
        }

        private void AppButton_MouseUp(object sender, MouseButtonEventArgs e)
        {
            // Clic central: nueva instancia, como en Windows.
            if (e.ChangedButton == MouseButton.Middle)
            {
                e.Handled = true;
                Launch();
            }
        }

        #region Vistas previas
        private TaskPreview Preview => Host?.TaskPreview;

        private void AppButton_MouseEnter(object sender, MouseEventArgs e)
        {
            if (_group?.IsRunning == true) Preview?.HoverEnter(AppButton, _group);
        }

        private void AppButton_MouseLeave(object sender, MouseEventArgs e) => Preview?.HoverLeave();
        #endregion

        /// <summary>Ventana que sigue existiendo y se puede mostrar (descarta ventanas fantasma ya cerradas).</summary>
        internal static bool IsRealWindow(ApplicationWindow w) =>
            Interop.NativeMethods.IsWindow(w.Handle)
            && (Interop.NativeMethods.IsWindowVisible(w.Handle) || Interop.NativeMethods.IsIconic(w.Handle));

        private void Launch()
        {
            string path = _group?.LaunchPath;
            if (string.IsNullOrEmpty(path))
            {
                DiagLog.Write($"[Abrir] '{_group?.Name}' sin ruta para abrir");
                return;
            }

            string args = _group.LaunchArguments;
            DiagLog.Write($"[Abrir] '{_group.Name}' → {path} {args} (monitor {Host?.Screen.DeviceName})");
            // La app se abre en el monitor de esta barra; si aparece en otro, LaunchPlacer la trae.
            App.Services.LaunchPlacer.Expect(_group, Host);
            ShellCommands.Launch(path, args, Host);
        }
        #endregion

        #region Arrastrar archivos y carpetas
        // Como la barra de Windows: al detenerse sobre una app abierta se trae su ventana al frente
        // (o se muestran sus miniaturas si tiene varias) y al soltar sobre el botón se abren con esa app.
        private const int DragHoverDelayMs = 500;
        private readonly DispatcherTimer _dragHoverTimer;

        // DragLeave no siempre llega bien (movimientos rápidos, Esc, soltar fuera): mientras dura el
        // arrastre sobre el botón se comprueba el cursor real para no dejar el aviso abierto.
        private const int DragWatchIntervalMs = 100;
        private readonly DispatcherTimer _dragWatchTimer;

        /// <summary>Rutas de los archivos o carpetas arrastrados, o null si lo arrastrado no son archivos.</summary>
        internal static string[] DroppedPaths(IDataObject data) =>
            data?.GetDataPresent(DataFormats.FileDrop) == true && data.GetData(DataFormats.FileDrop) is string[] { Length: > 0 } paths
                ? paths
                : null;

        private bool CanOpenDropped => ShellCommands.OpenWithTarget(_group) != null;

        private void AppButton_DragEnter(object sender, DragEventArgs e)
        {
            UpdateDragFeedback(e);
            if (_group == null || DroppedPaths(e.Data) == null) return;

            if (CanOpenDropped)
            {
                DropHintText.Text = $"Abrir con {_group.Name}";
                DropHint.IsOpen = true;
            }
            if (_group.IsRunning && !_dragHoverTimer.IsEnabled) _dragHoverTimer.Start();
            if (!_dragWatchTimer.IsEnabled) _dragWatchTimer.Start();
        }

        private void AppButton_DragOver(object sender, DragEventArgs e) => UpdateDragFeedback(e);

        private void AppButton_DragLeave(object sender, DragEventArgs e)
        {
            // Al pasar entre los elementos internos del botón también llega DragLeave: solo cuenta salir de él.
            // Se usa el cursor real: la posición del evento puede quedar atrasada al moverse rápido.
            if (IsCursorOverButton()) return;
            EndDragHover();
            Preview?.HoverLeave();
        }

        private void AppButton_Drop(object sender, DragEventArgs e)
        {
            EndDragHover();
            Preview?.Close();
            var paths = DroppedPaths(e.Data);
            e.Handled = true;
            if (paths == null || !ShellCommands.OpenWith(_group, paths, Host)) e.Effects = DragDropEffects.None;
        }

        private void UpdateDragFeedback(DragEventArgs e)
        {
            e.Effects = DroppedPaths(e.Data) != null && CanOpenDropped ? DragDropEffects.Copy : DragDropEffects.None;
            e.Handled = true;
        }

        private void DragHoverTimer_Tick(object sender, EventArgs e)
        {
            _dragHoverTimer.Stop();
            if (_group == null) return;

            var windows = _group.Windows.Where(IsRealWindow).ToList();
            if (windows.Count == 1)
            {
                Preview?.Close();
                ShellCommands.BringToFrontWhileDragging(windows[0], Host, _group.Name);
            }
            else if (windows.Count > 1)
            {
                Preview?.ShowNow(AppButton, _group);
            }
        }

        private void DragWatchTimer_Tick(object sender, EventArgs e)
        {
            bool mouseDown = (Interop.NativeMethods.GetAsyncKeyState(Interop.NativeMethods.VK_LBUTTON) & 0x8000) != 0
                          || (Interop.NativeMethods.GetAsyncKeyState(Interop.NativeMethods.VK_RBUTTON) & 0x8000) != 0;
            if (mouseDown && IsCursorOverButton()) return;
            EndDragHover();
        }

        /// <summary>Si el cursor (posición real, no la del evento) está sobre el botón.</summary>
        private bool IsCursorOverButton()
        {
            if (!AppButton.IsVisible || PresentationSource.FromVisual(AppButton) == null) return false;
            if (!Interop.NativeMethods.GetCursorPos(out var pt)) return false;
            Point p = AppButton.PointFromScreen(new Point(pt.X, pt.Y));
            return p.X >= 0 && p.Y >= 0 && p.X < AppButton.ActualWidth && p.Y < AppButton.ActualHeight;
        }

        private void EndDragHover()
        {
            _dragHoverTimer.Stop();
            _dragWatchTimer.Stop();
            DropHint.IsOpen = false;
        }
        #endregion

        #region Menú contextual
        private void AppButton_ContextMenuOpening(object sender, ContextMenuEventArgs e)
        {
            if (_group == null)
            {
                e.Handled = true;
                return;
            }

            Preview?.Close();
            Menu.Items.Clear();
            Menu.Placement = PlacementMode.Top;

            AddJumpTasks();

            var open = new MenuItem
            {
                Header = _group.Name,
                Icon = new Image { Source = _group.Icon, Width = 16, Height = 16 }
            };
            open.Click += (_, _) => Launch();
            MenuItemOptions.Attach(open, AppOptions);
            Menu.Items.Add(open);

            var pins = App.Services.Pins;
            if (_group.IsPinned)
            {
                var unpin = new MenuItem { Header = "Desanclar de la barra de tareas", Icon = Glyph("") };
                unpin.Click += (_, _) => pins.Unpin(_group.Pin);
                Menu.Items.Add(unpin);
            }
            else if (_group.IsRunning)
            {
                var pin = new MenuItem { Header = "Anclar a la barra de tareas", Icon = Glyph("") };
                var window = _group.Windows[0];
                pin.Click += (_, _) => pins.Pin(window);
                Menu.Items.Add(pin);
            }

            // Cambiar el orden solo está permitido con la opción de arrastrar activada.
            if (_group.IsPinned && App.Services.Settings.Data.DragToReorder)
            {
                int index = pins.Apps.ToList().IndexOf(_group.Pin);
                if (index > 0)
                {
                    var left = new MenuItem { Header = "Mover a la izquierda", Icon = Glyph("") };
                    left.Click += (_, _) => pins.Move(_group.Pin, index - 1);
                    Menu.Items.Add(left);
                }
                if (index >= 0 && index < pins.Apps.Count - 1)
                {
                    var right = new MenuItem { Header = "Mover a la derecha", Icon = Glyph("") };
                    right.Click += (_, _) => pins.Move(_group.Pin, index + 1);
                    Menu.Items.Add(right);
                }
            }

            if (_group.IsRunning)
            {
                Menu.Items.Add(new Separator());
                var windows = _group.Windows.ToList();
                var close = new MenuItem
                {
                    Header = windows.Count == 1 ? "Cerrar ventana" : "Cerrar todas las ventanas",
                    Icon = Glyph("")
                };
                close.Click += (_, _) => windows.ForEach(w => w.Close());
                Menu.Items.Add(close);

                var processIds = KillableProcessIds();
                var endTask = new MenuItem
                {
                    Header = "Finalizar tarea",
                    Icon = Glyph(""),
                    IsEnabled = processIds.Count > 0
                };
                endTask.Click += (_, _) => EndTask(processIds);
                Menu.Items.Add(endTask);
            }
        }

        /// <summary>
        /// Tareas de la lista de saltos de la app (p. ej. "Nueva ventana de incógnito"), arriba del menú
        /// como en Windows 11. Clic: la abre. Clic derecho: menú para anclarla como botón propio.
        /// </summary>
        private void AddJumpTasks()
        {
            var tasks = Interop.JumpListReader.GetTasks(ShellCommands.OpenWithTarget(_group));
            if (tasks.Count == 0) return;

            foreach (var task in tasks)
            {
                var item = new MenuItem
                {
                    Header = task.Title,
                    Icon = new Image { Source = Interop.ShellItemHelper.GetIcon(task.IconPath ?? task.Path, 16), Width = 16, Height = 16 }
                };
                item.Click += (_, _) => LaunchTask(task);
                MenuItemOptions.Attach(item, () => TaskOptions(task));
                Menu.Items.Add(item);
            }
            Menu.Items.Add(new Separator());
        }

        private void LaunchTask(Interop.JumpTask task)
        {
            DiagLog.Write($"[Tareas] '{task.Title}' → {task.Path} {task.Arguments} (monitor {Host?.Screen.DeviceName})");
            App.Services.LaunchPlacer.Expect(_group, Host);
            ShellCommands.Launch(task.Path, task.Arguments, Host);
        }

        /// <summary>Opciones del clic derecho sobre una tarea: anclarla como botón propio o desanclarla.</summary>
        private static IEnumerable<MenuItem> TaskOptions(Interop.JumpTask task)
        {
            var pins = App.Services.Pins;
            var existing = pins.FindTaskPin(task);
            var item = existing != null
                ? new MenuItem { Header = "Desanclar de la barra de tareas", Icon = Glyph("\uE77A") }
                : new MenuItem { Header = "Anclar a la barra de tareas", Icon = Glyph("\uE718") };
            item.Click += (_, _) =>
            {
                if (existing != null) pins.Unpin(existing);
                else pins.PinTask(task);
            };
            yield return item;
            yield return LocationOption(task.Path);
        }

        /// <summary>"Abrir ubicación del archivo", en todos los submenús; desactivada si no se sabe dónde está.</summary>
        private static MenuItem LocationOption(string path)
        {
            bool known = !string.IsNullOrEmpty(path) && (System.IO.File.Exists(path) || System.IO.Directory.Exists(path));
            var location = new MenuItem { Header = "Abrir ubicación del archivo", Icon = Glyph("\uE838"), IsEnabled = known };
            location.Click += (_, _) => ShellCommands.OpenFileLocation(path);
            return location;
        }

        /// <summary>
        /// Archivo o carpeta de la app: su .exe; en las de la Store, el ejecutable que declara su paquete
        /// (o el de su ventana abierta, o la carpeta del paquete si no se encuentra).
        /// </summary>
        private static string AppLocation(TaskGroup group, string exe)
        {
            if (exe != null && !exe.StartsWith("shell:", StringComparison.OrdinalIgnoreCase)) return exe;

            var window = group.Windows.FirstOrDefault();
            string aumid = Interop.AppIdentity.IsPackaged(group.Pin?.Aumid) ? group.Pin.Aumid
                : window != null ? Interop.AppIdentity.GetAumid(window) : null;
            if (!Interop.AppIdentity.IsPackaged(aumid)) return null;

            // El ejecutable que declara el paquete, con la app abierta o cerrada.
            string declared = Interop.AppIdentity.GetPackageExecutable(aumid);
            if (declared != null) return declared;

            string running = null;
            try { running = window?.WinFileName; } catch { }
            string package = Interop.AppIdentity.GetPackageInstallPath(aumid);
            // La ventana puede ser de un anfitrión (ApplicationFrameHost): solo vale si está dentro del paquete.
            if (running != null && package != null && running.StartsWith(package, StringComparison.OrdinalIgnoreCase))
                return running;
            return package;
        }

        /// <summary>Opciones del clic derecho sobre la entrada con el nombre de la app, como en Windows 11.</summary>
        private IEnumerable<MenuItem> AppOptions()
        {
            if (_group == null) yield break;
            var group = _group;
            var host = Host;

            var open = new MenuItem { Header = "Abrir", Icon = Glyph("\uE8A7") };
            open.Click += (_, _) => Launch();
            yield return open;

            // Las apps empaquetadas no tienen un .exe que ejecutar como administrador.
            string exe = ShellCommands.OpenWithTarget(group);
            bool hasExe = exe != null && !exe.StartsWith("shell:", StringComparison.OrdinalIgnoreCase) && System.IO.File.Exists(exe);
            if (hasExe)
            {
                var admin = new MenuItem { Header = "Ejecutar como administrador", Icon = Glyph("\uE7EF") };
                admin.Click += (_, _) =>
                {
                    DiagLog.Write($"[Abrir] '{group.Name}' como administrador → {exe} {group.LaunchArguments}");
                    ShellCommands.Launch(exe, group.LaunchArguments, host, "runas");
                };
                yield return admin;
            }

            yield return LocationOption(AppLocation(group, hasExe ? exe : null));

            var pins = App.Services.Pins;
            if (group.IsPinned)
            {
                var unpin = new MenuItem { Header = "Desanclar de la barra de tareas", Icon = Glyph("\uE77A") };
                unpin.Click += (_, _) => pins.Unpin(group.Pin);
                yield return unpin;
            }
            else if (group.IsRunning)
            {
                var pin = new MenuItem { Header = "Anclar a la barra de tareas", Icon = Glyph("\uE718") };
                var window = group.Windows[0];
                pin.Click += (_, _) => pins.Pin(window);
                yield return pin;
            }
        }

        // Procesos que nunca se finalizan desde la barra: el shell (todas las carpetas y el escritorio)
        // y el anfitrión de apps UWP (aloja varias apps a la vez).
        private static readonly HashSet<string> ProtectedProcesses = new(StringComparer.OrdinalIgnoreCase)
        {
            "explorer", "ApplicationFrameHost", "WindowsBar"
        };

        /// <summary>Procesos distintos de las ventanas reales del grupo que se pueden finalizar.</summary>
        private List<int> KillableProcessIds()
        {
            var ids = new List<int>();
            foreach (var w in _group.Windows.Where(IsRealWindow))
            {
                uint? pid = null;
                try { pid = w.ProcId; } catch { }
                if (pid is null or 0 || ids.Contains((int)pid.Value)) continue;

                try
                {
                    using var p = Process.GetProcessById((int)pid.Value);
                    if (!ProtectedProcesses.Contains(p.ProcessName)) ids.Add(p.Id);
                }
                catch
                {
                    // El proceso ya terminó.
                }
            }
            return ids;
        }

        /// <summary>Finaliza los procesos a la fuerza, como "Finalizar tarea" de Windows.</summary>
        private void EndTask(List<int> processIds)
        {
            string appName = _group?.Name ?? "la aplicación";
            foreach (int id in processIds)
            {
                try
                {
                    using var p = Process.GetProcessById(id);
                    string name = p.ProcessName;
                    p.Kill();
                    DiagLog.Write($"[Finalizar tarea] '{appName}' → proceso {name} ({id}) finalizado");
                }
                catch (ArgumentException)
                {
                    // Ya no existe: nada que hacer.
                }
                catch (Exception ex)
                {
                    DiagLog.Write($"[Finalizar tarea] '{appName}' → ERROR con el proceso {id}: {ex.Message}");
                    MessageBox.Show($"No se pudo finalizar {appName}.\n\nPuede que se esté ejecutando como administrador.",
                        "Finalizar tarea", MessageBoxButton.OK, MessageBoxImage.Warning);
                }
            }
        }

        private static TextBlock Glyph(string glyph) => new()
        {
            Text = glyph,
            FontSize = 14,
            FontFamily = (FontFamily)Application.Current.FindResource("IconFont"),
            Foreground = (Brush)Application.Current.FindResource("Foreground"),
            VerticalAlignment = VerticalAlignment.Center
        };
        #endregion
    }
}
