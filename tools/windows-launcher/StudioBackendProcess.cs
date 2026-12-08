using System.Diagnostics;
using System.Text;
using System.Text.Json;

namespace IrodoriStudio.Launcher;

/// <summary>Raised when the backend exits before opening its Studio port.</summary>
public sealed class StudioBackendStartupException : Exception
{
    public StudioBackendStartupException(string message, int? exitCode, string? logPath)
        : base(message)
    {
        ExitCode = exitCode;
        LogPath = logPath;
    }

    public int? ExitCode { get; }

    public string? LogPath { get; }
}

/// <summary>
/// Owns the PowerShell process launched by the native shell and all descendants.
/// This type deliberately has no WinForms dependency so its lifecycle and
/// readiness behavior can be exercised with a small process stub.
/// </summary>
public sealed class StudioBackendProcess : IDisposable, IAsyncDisposable
{
    private readonly object _logLock = new();
    private Process? _process;
    private StreamWriter? _logWriter;
    private Task? _stdoutPump;
    private Task? _stderrPump;
    private bool _disposed;

    public Process? Process => _process;

    public int? ProcessId => _process?.Id;

    public string? LogPath { get; private set; }

    public bool HasStarted => _process is not null;

    public bool HasExited
    {
        get
        {
            try
            {
                return _process is null || _process.HasExited;
            }
            catch (InvalidOperationException)
            {
                return true;
            }
        }
    }

    public int? ExitCode
    {
        get
        {
            if (_process is null || !HasExited)
            {
                return null;
            }

            try
            {
                return _process.ExitCode;
            }
            catch (InvalidOperationException)
            {
                return null;
            }
        }
    }

    public void Start(
        string powershellPath,
        string scriptPath,
        IReadOnlyList<string> arguments,
        string workingDirectory)
    {
        if (_disposed)
        {
            throw new ObjectDisposedException(nameof(StudioBackendProcess));
        }

        if (_process is not null)
        {
            throw new InvalidOperationException("The Studio backend has already been started.");
        }

        if (string.IsNullOrWhiteSpace(powershellPath))
        {
            throw new ArgumentException("PowerShell path is required.", nameof(powershellPath));
        }

        if (!File.Exists(scriptPath))
        {
            throw new FileNotFoundException("The Studio startup script was not found.", scriptPath);
        }

        if (!Directory.Exists(workingDirectory))
        {
            throw new DirectoryNotFoundException($"Studio working directory was not found: {workingDirectory}");
        }

        LogPath = CreateSessionLogPath(workingDirectory);
        _logWriter = new StreamWriter(
            new FileStream(LogPath, FileMode.CreateNew, FileAccess.Write, FileShare.Read),
            new UTF8Encoding(encoderShouldEmitUTF8Identifier: false))
        {
            AutoFlush = true,
        };
        WriteLog($"[launcher] starting PowerShell: {powershellPath}");
        WriteLog($"[launcher] script: {scriptPath}");
        WriteLog($"[launcher] working directory: {workingDirectory}");
        WriteLog($"[launcher] arguments: {string.Join(" ", arguments.Select(QuoteForLog))}");

        var startInfo = new ProcessStartInfo
        {
            FileName = powershellPath,
            WorkingDirectory = workingDirectory,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false),
            StandardErrorEncoding = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false),
        };
        startInfo.ArgumentList.Add("-NoLogo");
        startInfo.ArgumentList.Add("-NoProfile");
        startInfo.ArgumentList.Add("-ExecutionPolicy");
        startInfo.ArgumentList.Add("Bypass");
        startInfo.ArgumentList.Add("-File");
        startInfo.ArgumentList.Add(Path.GetFullPath(scriptPath));
        foreach (string argument in arguments)
        {
            startInfo.ArgumentList.Add(argument);
        }
        SanitizeWindowsPowerShellModulePath(startInfo, powershellPath);

        try
        {
            var process = new Process { StartInfo = startInfo, EnableRaisingEvents = true };
            if (!process.Start())
            {
                process.Dispose();
                throw new InvalidOperationException("PowerShell did not start.");
            }

            _process = process;
            _stdoutPump = PumpOutputAsync(process.StandardOutput, "stdout");
            _stderrPump = PumpOutputAsync(process.StandardError, "stderr");
        }
        catch
        {
            WriteLog("[launcher] failed to start PowerShell.");
            DisposeLogWriter();
            throw;
        }
    }

    /// <summary>
    /// Waits until the Studio health identity is reachable on loopback. There
    /// is no fixed startup timeout: setup and dependency synchronization can
    /// legitimately take several minutes. The wait fails only when the child
    /// exits or the caller cancels it.
    /// </summary>
    public async Task WaitUntilListeningAsync(int port, CancellationToken cancellationToken = default)
    {
        if (_process is null)
        {
            throw new InvalidOperationException("The Studio backend has not been started.");
        }

        if (port is < 1 or > 65535)
        {
            throw new ArgumentOutOfRangeException(nameof(port));
        }

        using var handler = new SocketsHttpHandler { UseProxy = false };
        using var client = new HttpClient(handler)
        {
            // This is a per-probe timeout only. WaitUntilListeningAsync has no
            // overall timeout and continues probing while the child is alive.
            Timeout = TimeSpan.FromSeconds(2),
        };

        while (true)
        {
            cancellationToken.ThrowIfCancellationRequested();

            if (HasExited)
            {
                await FlushOutputAsync().ConfigureAwait(false);
                int? exitCode = ExitCode;
                throw new StudioBackendStartupException(
                    $"Studio backend exited before opening 127.0.0.1:{port} (exit code: {exitCode?.ToString() ?? "unknown"}).",
                    exitCode,
                    LogPath);
            }

            if (await IsStudioHealthyAsync(client, port, cancellationToken).ConfigureAwait(false) && !HasExited)
            {
                return;
            }

            await Task.Delay(TimeSpan.FromMilliseconds(250), cancellationToken).ConfigureAwait(false);
        }
    }

    public async Task<int> WaitForExitAsync(CancellationToken cancellationToken = default)
    {
        if (_process is null)
        {
            throw new InvalidOperationException("The Studio backend has not been started.");
        }

        await _process.WaitForExitAsync(cancellationToken).ConfigureAwait(false);
        await FlushOutputAsync().ConfigureAwait(false);
        return ExitCode ?? -1;
    }

    public async Task StopAsync()
    {
        if (_process is null)
        {
            DisposeLogWriter();
            return;
        }

        try
        {
            if (!HasExited)
            {
                WriteLog("[launcher] stopping backend process tree.");
                try
                {
                    _process.Kill(entireProcessTree: true);
                }
                catch (InvalidOperationException)
                {
                    // The process can exit between HasExited and Kill.
                }
                catch (NotSupportedException)
                {
                    // Keep the Windows taskkill fallback below for runtimes
                    // where process-tree Kill is unavailable.
                    TryTaskKillTree(_process.Id);
                }
                catch (System.ComponentModel.Win32Exception)
                {
                    TryTaskKillTree(_process.Id);
                }
            }

            try
            {
                await _process.WaitForExitAsync().ConfigureAwait(false);
            }
            catch (InvalidOperationException)
            {
                // Already disposed/exited.
            }

            await FlushOutputAsync().ConfigureAwait(false);
        }
        finally
        {
            DisposeLogWriter();
        }
    }

    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
        try
        {
            StopAsync().GetAwaiter().GetResult();
        }
        catch
        {
            // Disposal must not mask the original startup/shutdown exception.
            DisposeLogWriter();
        }
        finally
        {
            _process?.Dispose();
            _process = null;
        }
    }

    public async ValueTask DisposeAsync()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
        try
        {
            await StopAsync().ConfigureAwait(false);
        }
        catch
        {
            DisposeLogWriter();
        }
        finally
        {
            _process?.Dispose();
            _process = null;
        }
    }

    private static async Task<bool> IsStudioHealthyAsync(
        HttpClient client,
        int port,
        CancellationToken cancellationToken)
    {
        try
        {
            using HttpResponseMessage response = await client.GetAsync(
                $"http://127.0.0.1:{port}/api/health",
                HttpCompletionOption.ResponseHeadersRead,
                cancellationToken).ConfigureAwait(false);
            if ((int)response.StatusCode != 200)
            {
                return false;
            }

            await using Stream body = await response.Content.ReadAsStreamAsync(cancellationToken).ConfigureAwait(false);
            using JsonDocument document = await JsonDocument.ParseAsync(body, cancellationToken: cancellationToken)
                .ConfigureAwait(false);
            JsonElement root = document.RootElement;
            return root.ValueKind == JsonValueKind.Object &&
                   root.TryGetProperty("service", out JsonElement service) &&
                   service.ValueKind == JsonValueKind.String &&
                   string.Equals(service.GetString(), "irodori-studio", StringComparison.Ordinal) &&
                   root.TryGetProperty("ok", out JsonElement ok) &&
                   ok.ValueKind == JsonValueKind.True &&
                   root.TryGetProperty("ready", out JsonElement ready) &&
                   ready.ValueKind == JsonValueKind.True;
        }
        catch (HttpRequestException)
        {
            return false;
        }
        catch (JsonException)
        {
            return false;
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            return false;
        }
    }

    private async Task PumpOutputAsync(StreamReader reader, string streamName)
    {
        try
        {
            while (true)
            {
                string? line = await reader.ReadLineAsync().ConfigureAwait(false);
                if (line is null)
                {
                    break;
                }

                WriteLog($"[{streamName}] {line}");
            }
        }
        catch (ObjectDisposedException)
        {
            // Shutdown closes the process streams after the tree is stopped.
        }
        catch (IOException exception)
        {
            WriteLog($"[{streamName}] stream ended: {exception.Message}");
        }
    }

    private async Task FlushOutputAsync()
    {
        Task[] pumps = new[] { _stdoutPump, _stderrPump }.Where(task => task is not null).Cast<Task>().ToArray();
        if (pumps.Length > 0)
        {
            try
            {
                await Task.WhenAll(pumps).ConfigureAwait(false);
            }
            catch (Exception exception) when (exception is IOException or ObjectDisposedException)
            {
                WriteLog($"[launcher] output flush ended: {exception.Message}");
            }
        }

        lock (_logLock)
        {
            _logWriter?.Flush();
        }
    }

    private void WriteLog(string message)
    {
        lock (_logLock)
        {
            try
            {
                _logWriter?.WriteLine($"{DateTimeOffset.Now:O} {message}");
            }
            catch (ObjectDisposedException)
            {
                // A late output line after shutdown is harmless.
            }
        }
    }

    private void DisposeLogWriter()
    {
        lock (_logLock)
        {
            if (_logWriter is null)
            {
                return;
            }

            try
            {
                _logWriter.Flush();
                _logWriter.Dispose();
            }
            finally
            {
                _logWriter = null;
            }
        }
    }

    private static string CreateSessionLogPath(string workingDirectory)
    {
        // Keep diagnostics alongside this Studio checkout, not in user AppData.
        string directory = Path.Combine(Path.GetFullPath(workingDirectory), "logs");
        Directory.CreateDirectory(directory);
        return Path.Combine(
            directory,
            $"launcher-{DateTime.UtcNow:yyyyMMdd-HHmmss}-{Environment.ProcessId}-{Guid.NewGuid():N}.log");
    }

    private static string QuoteForLog(string argument)
    {
        if (argument.Length == 0)
        {
            return "\"\"";
        }

        return argument.Any(char.IsWhiteSpace) || argument.Contains('"')
            ? $"\"{argument.Replace("\"", "\\\"")}\""
            : argument;
    }

    private static void TryTaskKillTree(int processId)
    {
        if (!OperatingSystem.IsWindows())
        {
            return;
        }

        try
        {
            using var taskKill = Process.Start(new ProcessStartInfo
            {
                FileName = "taskkill.exe",
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                ArgumentList = { "/PID", processId.ToString(), "/T", "/F" },
            });
            taskKill?.WaitForExit(5000);
        }
        catch
        {
            // Best effort only; Kill(entireProcessTree: true) remains the normal path.
        }
    }

    private static void SanitizeWindowsPowerShellModulePath(ProcessStartInfo startInfo, string powershellPath)
    {
        // Windows PowerShell resolves Microsoft.PowerShell.Utility from
        // PSModulePath. A desktop host can carry an injected module directory
        // (for example, a development shell's shadow module) that breaks
        // Get-FileHash and other startup-script cmdlets. Do not pass that
        // ambient path through; retain only the standard user/program/system
        // WindowsPowerShell module roots, with the system root first.
        string executableName = Path.GetFileName(powershellPath);
        if (!string.Equals(executableName, "powershell.exe", StringComparison.OrdinalIgnoreCase))
        {
            return;
        }

        string windowsDirectory = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        string userDirectory = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
        string programFilesDirectory = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        var candidates = new[]
        {
            Path.Combine(windowsDirectory, "System32", "WindowsPowerShell", "v1.0", "Modules"),
            Path.Combine(programFilesDirectory, "WindowsPowerShell", "Modules"),
            Path.Combine(userDirectory, "WindowsPowerShell", "Modules"),
        };

        var paths = new List<string>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string candidate in candidates)
        {
            if (string.IsNullOrWhiteSpace(candidate) || !Directory.Exists(candidate))
            {
                continue;
            }

            string fullPath = Path.GetFullPath(candidate);
            if (seen.Add(fullPath))
            {
                paths.Add(fullPath);
            }
        }

        if (paths.Count > 0)
        {
            startInfo.Environment["PSModulePath"] = string.Join(Path.PathSeparator, paths);
        }
    }
}
