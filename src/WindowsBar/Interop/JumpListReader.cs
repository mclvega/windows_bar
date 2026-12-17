using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using WindowsBar.Services;

namespace WindowsBar.Interop
{
    /// <summary>Tarea de la lista de saltos de una app (p. ej. "Nueva ventana de incógnito" de Brave).</summary>
    public record JumpTask(string Title, string Path, string Arguments, string IconPath);

    /// <summary>
    /// Lee las tareas que las apps publican en su lista de saltos. Windows las guarda en
    /// "%APPDATA%\Microsoft\Windows\Recent\CustomDestinations\*.customDestinations-ms" como una serie
    /// de accesos directos serializados, cada uno precedido del CLSID de ShellLink.
    /// </summary>
    internal static class JumpListReader
    {
        private static readonly string Folder = System.IO.Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
            @"Microsoft\Windows\Recent\CustomDestinations");

        private static readonly byte[] ShellLinkClsid = new Guid("00021401-0000-0000-C000-000000000046").ToByteArray();

        /// <summary>Tareas ya leídas de cada archivo, con su fecha de modificación.</summary>
        private static readonly Dictionary<string, (DateTime Written, List<JumpTask> Tasks)> Cache = new(StringComparer.OrdinalIgnoreCase);

        /// <summary>Tareas cuyo destino es <paramref name="exePath"/>, en el orden de la lista (sin repetir).</summary>
        public static IReadOnlyList<JumpTask> GetTasks(string exePath)
        {
            if (string.IsNullOrEmpty(exePath) || !Directory.Exists(Folder)) return Array.Empty<JumpTask>();

            string exe;
            try { exe = System.IO.Path.GetFullPath(exePath); }
            catch { return Array.Empty<JumpTask>(); }

            var result = new List<JumpTask>();
            try
            {
                foreach (string file in Directory.EnumerateFiles(Folder, "*.customDestinations-ms"))
                {
                    foreach (var task in ReadFile(file))
                    {
                        if (SamePath(task.Path, exe)
                            && !result.Any(t => SamePath(t.Path, task.Path) && string.Equals(t.Arguments, task.Arguments, StringComparison.Ordinal)))
                            result.Add(task);
                    }
                }
            }
            catch (Exception ex)
            {
                DiagLog.Write($"[Tareas] ERROR al leer las listas de saltos: {ex.Message}");
            }
            return result;
        }

        public static bool SamePath(string a, string b)
        {
            if (string.IsNullOrEmpty(a) || string.IsNullOrEmpty(b)) return false;
            try
            {
                return string.Equals(System.IO.Path.GetFullPath(a), System.IO.Path.GetFullPath(b), StringComparison.OrdinalIgnoreCase);
            }
            catch
            {
                return false;
            }
        }

        private static List<JumpTask> ReadFile(string file)
        {
            DateTime written = File.GetLastWriteTimeUtc(file);
            if (Cache.TryGetValue(file, out var cached) && cached.Written == written) return cached.Tasks;

            var tasks = new List<JumpTask>();
            byte[] data;
            try { data = File.ReadAllBytes(file); }
            catch { return tasks; }

            int index = 0;
            while ((index = IndexOf(data, ShellLinkClsid, index)) >= 0)
            {
                index += ShellLinkClsid.Length;
                var task = ReadLink(data, index);
                if (task != null) tasks.Add(task);
            }

            Cache[file] = (written, tasks);
            return tasks;
        }

        /// <summary>Carga el acceso directo serializado que empieza en <paramref name="offset"/>.</summary>
        private static JumpTask ReadLink(byte[] data, int offset)
        {
            object link = null;
            try
            {
                byte[] rest = new byte[data.Length - offset];
                Buffer.BlockCopy(data, offset, rest, 0, rest.Length);
                var stream = NativeMethods.SHCreateMemStream(rest, (uint)rest.Length);
                if (stream == null) return null;

                link = new NativeMethods.CShellLink();
                if (((NativeMethods.IPersistStream)link).Load(stream) != 0) return null;
                var shellLink = (NativeMethods.IShellLinkW)link;

                var sb = new StringBuilder(1024);
                if (shellLink.GetPath(sb, sb.Capacity, IntPtr.Zero, 0) != 0) return null;
                string path = Environment.ExpandEnvironmentVariables(sb.ToString());
                if (string.IsNullOrWhiteSpace(path)) return null; // separadores y entradas sin destino

                sb.Clear();
                shellLink.GetArguments(sb, sb.Capacity);
                string args = sb.ToString().Trim();

                sb.Clear();
                shellLink.GetIconLocation(sb, sb.Capacity, out _);
                string icon = AppIdentity.StripIconIndex(sb.ToString());

                string title = AppIdentity.ResolveIndirect(AppIdentity.GetString((NativeMethods.IPropertyStore)link, NativeMethods.PKEY_Title));
                if (string.IsNullOrWhiteSpace(title)) return null;

                return new JumpTask(title, path, args.Length == 0 ? null : args, icon);
            }
            catch
            {
                return null;
            }
            finally
            {
                if (link != null) Marshal.ReleaseComObject(link);
            }
        }

        private static int IndexOf(byte[] data, byte[] pattern, int start)
        {
            for (int i = start; i <= data.Length - pattern.Length; i++)
            {
                int j = 0;
                while (j < pattern.Length && data[i + j] == pattern[j]) j++;
                if (j == pattern.Length) return i;
            }
            return -1;
        }
    }
}
