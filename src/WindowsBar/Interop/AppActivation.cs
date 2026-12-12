using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

namespace WindowsBar.Interop
{
    /// <summary>
    /// Abre archivos con una app empaquetada (Store/WinUI) mediante IApplicationActivationManager,
    /// que es lo que hace Windows al soltar archivos sobre su botón en la barra.
    /// </summary>
    internal static class AppActivation
    {
        private static readonly Guid CLSID_ApplicationActivationManager = new("45BA127D-10A8-46EA-8AB7-56EA9078943C");

        /// <summary>Abre los elementos con la app del AUMID. Devuelve false si no fue posible.</summary>
        public static bool ActivateForFiles(string aumid, IReadOnlyList<string> paths)
        {
            var pidls = new List<IntPtr>();
            IntPtr itemArray = IntPtr.Zero;
            try
            {
                foreach (string path in paths)
                {
                    if (SHParseDisplayName(path, IntPtr.Zero, out IntPtr pidl, 0, out _) == 0 && pidl != IntPtr.Zero)
                        pidls.Add(pidl);
                }
                if (pidls.Count == 0) return false;

                if (SHCreateShellItemArrayFromIDLists((uint)pidls.Count, pidls.ToArray(), out itemArray) != 0) return false;

                var type = Type.GetTypeFromCLSID(CLSID_ApplicationActivationManager);
                var manager = (IApplicationActivationManager)Activator.CreateInstance(type);
                return manager.ActivateForFile(aumid, itemArray, "open", out _) == 0;
            }
            catch
            {
                return false;
            }
            finally
            {
                if (itemArray != IntPtr.Zero) Marshal.Release(itemArray);
                foreach (var pidl in pidls) Marshal.FreeCoTaskMem(pidl);
            }
        }

        [ComImport, Guid("2e941141-7f97-4756-ba1d-9decde894a3d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IApplicationActivationManager
        {
            [PreserveSig]
            int ActivateApplication([MarshalAs(UnmanagedType.LPWStr)] string appUserModelId,
                [MarshalAs(UnmanagedType.LPWStr)] string arguments, int options, out uint processId);

            [PreserveSig]
            int ActivateForFile([MarshalAs(UnmanagedType.LPWStr)] string appUserModelId, IntPtr itemArray,
                [MarshalAs(UnmanagedType.LPWStr)] string verb, out uint processId);

            [PreserveSig]
            int ActivateForProtocol([MarshalAs(UnmanagedType.LPWStr)] string appUserModelId, IntPtr itemArray, out uint processId);
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
        private static extern int SHParseDisplayName(string name, IntPtr bindingContext, out IntPtr pidl, uint sfgaoIn, out uint sfgaoOut);

        [DllImport("shell32.dll")]
        private static extern int SHCreateShellItemArrayFromIDLists(uint count, IntPtr[] pidls, out IntPtr itemArray);
    }
}
