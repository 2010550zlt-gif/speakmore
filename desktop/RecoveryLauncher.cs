using System;
using System.Diagnostics;
using System.IO;

// A Windows-subsystem entry point. The scheduler must never start a console
// executable directly, even if it would hide its window after initialization.
internal static class RecoveryLauncher
{
    private static int Main()
    {
        try
        {
            string script = Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"),
                @"Programs\SpeakMore\resources\recovery.ps1");
            if (!File.Exists(script)) return 2;
            var start = new ProcessStartInfo {
                FileName = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
                Arguments = "-NoProfile -NonInteractive -File \"" + script + "\" -Mode Check",
                WorkingDirectory = Path.GetDirectoryName(script),
                UseShellExecute = false,
                CreateNoWindow = true
            };
            using (var check = Process.Start(start))
            {
                check.WaitForExit();
                return check.ExitCode;
            }
        }
        catch (Exception) { return 1; }
    }
}
