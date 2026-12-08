using System.ComponentModel;
using System.Diagnostics;
using System.Reflection;
using System.Windows.Forms;

namespace IrodoriStudio.Launcher;

internal static class Program
{
    private const string ScriptName = "start-studio.ps1";

    [STAThread]
    public static int Main(string[] args)
    {
        if (IsHelpRequest(args))
        {
            PrintHelp();
            return 0;
        }

        if (IsVersionRequest(args))
        {
            Console.WriteLine(GetVersion());
            return 0;
        }

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);

        LauncherOptions options;
        try
        {
            options = StudioPortSelector.ResolveForLaunch(LauncherOptions.Parse(args));
        }
        catch (ArgumentException exception)
        {
            ShowError("起動オプションが正しくありません", exception.Message);
            return 2;
        }

        string executableDirectory = AppContext.BaseDirectory;
        string scriptPath = Path.Combine(executableDirectory, ScriptName);
        if (!File.Exists(scriptPath))
        {
            ShowError(
                "Irodori Studioを起動できませんでした",
                $"起動スクリプトが見つかりません。\n\nパス: {scriptPath}");
            return 2;
        }

        string? powershell = FindPowerShell();
        if (powershell is null)
        {
            ShowError(
                "Irodori Studioを起動できませんでした",
                "PowerShellが見つかりません。Windows PowerShell 5.1またはPowerShell 7をインストールしてください。");
            return 3;
        }

        // The ordinary desktop entry point owns one Studio instance per
        // checkout. A caller that supplies -Port is explicitly asking for an
        // isolated diagnostic instance, so it is allowed to bypass this guard.
        // The guard is acquired only after argument/script validation and is
        // held until the native form (and its child process tree) is closed.
        LauncherInstanceGuard? instanceGuard = null;
        try
        {
            if (!options.PortWasProvided)
            {
                if (!LauncherInstanceGuard.TryAcquire(
                        executableDirectory,
                        LauncherOptions.DefaultPort,
                        out instanceGuard))
                {
                    ShowError(
                        "Irodori Studioは既に起動しています",
                        "このチェックアウトのIrodori Studioは既に起動しています。\n\n" +
                        "別の診断インスタンスを起動する場合は、空いているポートを -Port で指定してください。");
                    return 5;
                }
            }

            using (instanceGuard)
            using (var form = new StudioMainForm(scriptPath, powershell, options, executableDirectory))
            {
                Application.Run(form);
                return form.ExitCode;
            }
        }
        catch (Exception exception) when (
            exception is Win32Exception or InvalidOperationException or UnauthorizedAccessException)
        {
            ShowError(
                "Irodori Studioを起動できませんでした",
                $"PowerShellを起動できませんでした。\n\n{exception.Message}");
            return 4;
        }
    }

    private static bool IsHelpRequest(IReadOnlyList<string> args) =>
        args.Count == 1 && (string.Equals(args[0], "--help", StringComparison.OrdinalIgnoreCase) ||
                            string.Equals(args[0], "-h", StringComparison.OrdinalIgnoreCase));

    private static bool IsVersionRequest(IReadOnlyList<string> args) =>
        args.Count == 1 && (string.Equals(args[0], "--version", StringComparison.OrdinalIgnoreCase) ||
                            string.Equals(args[0], "-v", StringComparison.OrdinalIgnoreCase));

    private static void PrintHelp()
    {
        Console.WriteLine("Irodori Studio Windows launcher");
        Console.WriteLine("Usage: IrodoriStudio.exe [start-studio.ps1 options]");
        Console.WriteLine();
        Console.WriteLine("The launcher runs start-studio.ps1 -NoOpen and opens Studio in a native WebView2 window.");
        Console.WriteLine("  --help       Show this help.");
        Console.WriteLine("  --version    Show the launcher version.");
        Console.WriteLine("  -Port <n>    Use this exact Studio port (default 8765; auto-fallback when occupied).");
        Console.WriteLine("  -SetupOnly   Run setup and exit without opening WebView2.");
    }

    private static string GetVersion()
    {
        string? informationalVersion = Assembly.GetEntryAssembly()
            ?.GetCustomAttribute<AssemblyInformationalVersionAttribute>()
            ?.InformationalVersion;
        if (!string.IsNullOrWhiteSpace(informationalVersion))
        {
            return informationalVersion.Split('+', 2)[0];
        }

        return Assembly.GetEntryAssembly()?.GetName().Version?.ToString() ?? "0.0.0";
    }

    internal static string? FindPowerShell()
    {
        // An override makes diagnostics and hermetic contract tests possible without
        // changing the production launch path. It is intentionally not used by the
        // normal build or release package.
        string? overridePath = Environment.GetEnvironmentVariable("IRODORI_STUDIO_POWERSHELL");
        if (!string.IsNullOrWhiteSpace(overridePath) && File.Exists(overridePath))
        {
            return overridePath;
        }

        foreach (string candidate in PowerShellCandidates())
        {
            if (Path.IsPathRooted(candidate))
            {
                if (File.Exists(candidate))
                {
                    return candidate;
                }
                continue;
            }

            string? resolved = ResolveOnPath(candidate);
            if (resolved is not null)
            {
                return resolved;
            }
        }

        return null;
    }

    private static IEnumerable<string> PowerShellCandidates()
    {
        if (OperatingSystem.IsWindows())
        {
            yield return "powershell.exe";
            yield return "pwsh.exe";
            yield break;
        }

        yield return "pwsh";
        yield return "powershell";
    }

    private static string? ResolveOnPath(string command)
    {
        string? path = Environment.GetEnvironmentVariable("PATH");
        if (string.IsNullOrWhiteSpace(path))
        {
            return null;
        }

        foreach (string directory in path.Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries))
        {
            string candidate = Path.Combine(directory.Trim('"'), command);
            if (File.Exists(candidate))
            {
                return candidate;
            }
        }

        return null;
    }

    private static void ShowError(string title, string message)
    {
        try
        {
            MessageBox.Show(message, title, MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        catch (Exception exception) when (exception is InvalidOperationException or Win32Exception)
        {
            // In a headless diagnostic invocation there may be no window station.
            // Keep a best-effort console record without making normal operation
            // depend on a console.
            Console.Error.WriteLine($"{title}: {message}");
        }
    }
}
