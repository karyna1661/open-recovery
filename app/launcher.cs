// Open Recovery.exe: starts the app without a terminal. It runs only the
// open_recovery.py that sits beside it, and passes on only one known option.
using System; using System.Diagnostics; using System.IO; using System.Linq; using System.Windows.Forms; using Microsoft.Win32;
using System.Reflection;
[assembly: AssemblyTitle("Open Recovery")] [assembly: AssemblyProduct("Open Recovery")] [assembly: AssemblyVersion("0.2.0.0")]
static class Launcher {
  // The newest Python 3.9 or later, whether installed for this user or for everyone.
  static string Python() {
    var best = new Version(3, 9); string found = null;
    foreach (var hive in new[] { Registry.CurrentUser, Registry.LocalMachine })
      using (var core = hive.OpenSubKey(@"Software\Python\PythonCore")) {
        if (core == null) continue;
        foreach (var name in core.GetSubKeyNames()) {
          Version v; if (!Version.TryParse(name.Split('-')[0], out v) || v < best) continue;
          using (var k = core.OpenSubKey(name + @"\InstallPath")) {
            var dir = k == null ? null : k.GetValue("") as string;
            if (dir != null && File.Exists(Path.Combine(dir, "pythonw.exe"))) { best = v; found = Path.Combine(dir, "pythonw.exe"); }
          }
        }
      }
    return found;
  }
  static int Fail(string words) { MessageBox.Show(words, "Open Recovery", MessageBoxButtons.OK, MessageBoxIcon.Error); return 1; }
  [STAThread] static int Main(string[] args) {
    var here = AppDomain.CurrentDomain.BaseDirectory; var script = Path.Combine(here, "open_recovery.py");
    if (!File.Exists(script)) return Fail("Open Recovery could not find its files.\n\nKeep Open Recovery.exe in the open-recovery folder, and use a shortcut to open it from elsewhere.");
    var python = Python();
    if (python == null) return Fail("Open Recovery needs Python 3.9 or later, and it is not on this PC.\n\nInstall it from python.org, then open this again.");
    try { using (var p = Process.Start(new ProcessStartInfo(python, "-E -s \"" + script + "\" app" + (args.Contains("--after-crash") ? " --after-crash" : "")) { WorkingDirectory = here, UseShellExecute = false })) {
      // Python has no window to complain in. If it dies at once, say so. 3 means it already did.
      if (p.WaitForExit(60000) && p.ExitCode != 0) return p.ExitCode == 3 ? 3 : Fail("Open Recovery stopped as it was starting (code " + p.ExitCode + ").\n\nIts files may be damaged or incomplete.");
      return 0; } }
    catch (Exception e) { return Fail("Open Recovery could not start.\n\n" + e.Message); }
  }
}
