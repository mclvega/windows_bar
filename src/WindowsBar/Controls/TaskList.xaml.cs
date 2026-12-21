using System;
using System.Collections;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using WindowsBar.Services;
using WindowsBar.Views;

namespace WindowsBar.Controls
{
    public partial class TaskList : UserControl
    {
        private const double DraggedOpacity = 0.6;

        private TaskGroup _pressed;
        private Point _pressPoint;
        private bool _dragging;
        private FrameworkElement _draggedContainer;

        public TaskList()
        {
            InitializeComponent();
            Unloaded += (_, _) => StopAnimation();
        }

        public TaskbarWindow Host { get; set; }

        public IEnumerable ItemsSource
        {
            get => Items.ItemsSource;
            set => Items.ItemsSource = value;
        }

        #region Reordenar arrastrando
        private void Items_PreviewMouseLeftButtonDown(object sender, MouseButtonEventArgs e)
        {
            // No se marca como manejado: el clic normal sobre el botón tiene que seguir funcionando.
            _pressed = (e.OriginalSource as FrameworkElement)?.DataContext as TaskGroup;
            _pressPoint = e.GetPosition(Items);
        }

        private void Items_PreviewMouseMove(object sender, MouseEventArgs e)
        {
            if (!_dragging) Magnify(e);

            if (_pressed == null || e.LeftButton != MouseButtonState.Pressed) return;

            Point position = e.GetPosition(Items);
            if (!_dragging)
            {
                if (!App.Services.Settings.Data.DragToReorder || Host == null) return;
                if (Math.Abs(position.X - _pressPoint.X) < SystemParameters.MinimumHorizontalDragDistance) return;
                StartDrag();
            }

            Host.TaskGroups.DragTo(_pressed, TargetIndex(position.X));
            MarkDraggedContainer();
            e.Handled = true;
        }

        private void Items_PreviewMouseLeftButtonUp(object sender, MouseButtonEventArgs e)
        {
            // Soltar tras arrastrar no debe abrir ni minimizar la app.
            if (_dragging) e.Handled = true;
            FinishDrag();
        }

        private void Items_LostMouseCapture(object sender, MouseEventArgs e)
        {
            // El evento sube también desde el botón (que pierde la captura cuando la toma la lista): solo cuenta la nuestra.
            if (e.OriginalSource == Items) FinishDrag();
        }

        private void StartDrag()
        {
            _dragging = true;
            ResetMagnification();
            Host.TaskPreview.Close();
            Host.TaskGroups.BeginDrag();
            // Al capturar el ratón el botón deja de estar pulsado, así que no se dispara su Click.
            Items.CaptureMouse();
            MarkDraggedContainer();
        }

        private void FinishDrag()
        {
            var group = _pressed;
            _pressed = null;
            if (!_dragging) return;

            _dragging = false;
            if (_draggedContainer != null) _draggedContainer.Opacity = 1;
            _draggedContainer = null;
            if (Items.IsMouseCaptured) Items.ReleaseMouseCapture();
            Host?.TaskGroups.EndDrag(group);
        }

        /// <summary>Atenúa el botón arrastrado (el contenedor puede cambiar al moverse en la lista).</summary>
        private void MarkDraggedContainer()
        {
            var container = Items.ItemContainerGenerator.ContainerFromItem(_pressed) as FrameworkElement;
            if (container == _draggedContainer) return;
            if (_draggedContainer != null) _draggedContainer.Opacity = 1;
            _draggedContainer = container;
            if (container != null) container.Opacity = DraggedOpacity;
        }

        /// <summary>
        /// Posición en la que quedaría el botón arrastrado: cuántos de los demás botones
        /// tienen su centro a la izquierda del ratón.
        /// </summary>
        private int TargetIndex(double mouseX)
        {
            int index = 0;
            for (int i = 0; i < Items.Items.Count; i++)
            {
                if (Items.Items[i] == _pressed) continue;
                if (Items.ItemContainerGenerator.ContainerFromIndex(i) is not FrameworkElement container) continue;
                double centerX = container.TranslatePoint(new Point(container.ActualWidth / 2, 0), Items).X;
                if (centerX < mouseX) index++;
            }
            return index;
        }
        #endregion

        #region Magnificación
        /// <summary>Escala máxima del icono bajo el ratón (24 px → ~34 px).</summary>
        private const double MaxMagnification = 1.4;

        /// <summary>Distancia, en botones, a la que el efecto se desvanece del todo (solo los vecinos inmediatos).</summary>
        private const double MagnifyRadius = 1.5;

        /// <summary>Constante de tiempo del suavizado: cada icono recorre ~63 % del camino a su objetivo en este tiempo.</summary>
        private const double SmoothingMs = 90;

        private bool _animating;
        private TimeSpan _lastFrame;

        /// <summary>
        /// Fija el tamaño objetivo de cada icono según la distancia del ratón al centro de su botón, medida en
        /// botones (índice del botón + fracción dentro de él). El tamaño real lo alcanza la animación.
        /// </summary>
        private void Magnify(MouseEventArgs e)
        {
            if (!App.Services.Settings.Data.MagnifyTaskIcons)
            {
                ResetMagnification();
                return;
            }

            var containers = Containers();
            double? mouseSlot = null;
            for (int i = 0; i < containers.Length; i++)
            {
                var container = containers[i];
                if (container == null || container.ActualWidth <= 0) continue;
                double x = e.GetPosition(container).X;
                if (x >= 0 && x < container.ActualWidth)
                {
                    mouseSlot = i + x / container.ActualWidth;
                    break;
                }
            }
            if (mouseSlot is not double slot) return;

            for (int i = 0; i < containers.Length; i++)
            {
                var button = FindTaskButton(containers[i]);
                if (button == null) continue;
                double distance = Math.Abs(i + 0.5 - slot);
                double weight = distance >= MagnifyRadius ? 0 : Math.Cos(Math.PI / 2 * distance / MagnifyRadius);
                button.TargetMagnification = 1 + (MaxMagnification - 1) * weight;
            }
            StartAnimation();
        }

        private void Items_MouseLeave(object sender, MouseEventArgs e)
        {
            foreach (var container in Containers())
            {
                var button = FindTaskButton(container);
                if (button != null) button.TargetMagnification = 1;
            }
            StartAnimation();
        }

        private void StartAnimation()
        {
            if (_animating) return;
            _animating = true;
            _lastFrame = TimeSpan.Zero;
            CompositionTarget.Rendering += OnRendering;
        }

        private void StopAnimation()
        {
            if (!_animating) return;
            _animating = false;
            CompositionTarget.Rendering -= OnRendering;
        }

        /// <summary>
        /// Un paso por fotograma: cada icono se acerca a su objetivo con suavizado exponencial
        /// (independiente de la frecuencia de refresco). Se para cuando todos han llegado.
        /// </summary>
        private void OnRendering(object sender, EventArgs e)
        {
            var now = ((RenderingEventArgs)e).RenderingTime;
            if (now == _lastFrame) return;
            double dt = _lastFrame == TimeSpan.Zero ? 16 : (now - _lastFrame).TotalMilliseconds;
            _lastFrame = now;
            double k = 1 - Math.Exp(-Math.Min(dt, 100) / SmoothingMs);

            bool moving = false;
            foreach (var container in Containers())
            {
                var button = FindTaskButton(container);
                if (button == null) continue;
                double diff = button.TargetMagnification - button.Magnification;
                if (Math.Abs(diff) < 0.002)
                {
                    button.Magnification = button.TargetMagnification;
                    continue;
                }
                button.Magnification += diff * k;
                moving = true;
            }
            if (!moving) StopAnimation();
        }

        /// <summary>Devuelve todos los iconos a su tamaño normal al instante.</summary>
        public void ResetMagnification()
        {
            StopAnimation();
            foreach (var container in Containers())
            {
                var button = FindTaskButton(container);
                if (button == null) continue;
                button.TargetMagnification = 1;
                button.Magnification = 1;
            }
        }

        private FrameworkElement[] Containers()
        {
            var result = new FrameworkElement[Items.Items.Count];
            for (int i = 0; i < result.Length; i++)
                result[i] = Items.ItemContainerGenerator.ContainerFromIndex(i) as FrameworkElement;
            return result;
        }

        private static TaskButton FindTaskButton(DependencyObject container)
        {
            if (container == null) return null;
            if (container is TaskButton button) return button;
            for (int i = 0; i < VisualTreeHelper.GetChildrenCount(container); i++)
            {
                var found = FindTaskButton(VisualTreeHelper.GetChild(container, i));
                if (found != null) return found;
            }
            return null;
        }
        #endregion
    }
}
