using System.Security.Cryptography;
using System.Text;

namespace IrodoriStudio.Launcher;

/// <summary>
/// Keeps the normal desktop entry point single-instance for one Studio
/// checkout. Explicit <c>-Port</c> launches intentionally bypass this guard so
/// diagnostics can run multiple isolated Studio instances side by side.
/// </summary>
public sealed class LauncherInstanceGuard : IDisposable
{
    private readonly Mutex _mutex;
    private bool _disposed;

    private LauncherInstanceGuard(Mutex mutex, string name)
    {
        _mutex = mutex;
        Name = name;
    }

    public string Name { get; }

    /// <summary>
    /// Attempts to reserve a per-checkout desktop instance slot. The mutex is
    /// deliberately local to the interactive session; another Windows user or
    /// service account must not be able to block this user's Studio window.
    /// </summary>
    public static bool TryAcquire(
        string workingDirectory,
        int preferredPort,
        out LauncherInstanceGuard? guard)
    {
        if (string.IsNullOrWhiteSpace(workingDirectory))
        {
            throw new ArgumentException("A Studio working directory is required.", nameof(workingDirectory));
        }

        if (preferredPort is < 1 or > 65535)
        {
            throw new ArgumentOutOfRangeException(nameof(preferredPort));
        }

        string name = BuildName(workingDirectory, preferredPort);
        Mutex mutex = new(initiallyOwned: false, name, out bool createdNew);
        if (!createdNew)
        {
            mutex.Dispose();
            guard = null;
            return false;
        }

        guard = new LauncherInstanceGuard(mutex, name);
        return true;
    }

    public static string BuildName(string workingDirectory, int preferredPort)
    {
        string canonicalDirectory = Path.GetFullPath(workingDirectory)
            .TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar)
            .ToUpperInvariant();
        string identity = $"{canonicalDirectory}\n{preferredPort}";
        byte[] digest = SHA256.HashData(Encoding.UTF8.GetBytes(identity));
        // A short digest keeps the named-mutex value comfortably below the
        // Windows object-manager limit while retaining collision resistance for
        // local checkout paths.
        string token = Convert.ToHexString(digest.AsSpan(0, 20));
        return $"Local\\IrodoriStudio-{token}";
    }

    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
        _mutex.Dispose();
    }
}
