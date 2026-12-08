using System.Collections.ObjectModel;
using System.Globalization;

namespace IrodoriStudio.Launcher;

/// <summary>
/// The command-line contract between the native shell and start-studio.ps1.
/// The raw argument values are intentionally retained; PowerShell performs the
/// final binding and quoting is never reconstructed by the launcher.
/// </summary>
public sealed class LauncherOptions
{
    public const int DefaultPort = 8765;

    private LauncherOptions(
        IReadOnlyList<string> rawArguments,
        IReadOnlyList<string> forwardedArguments,
        int port,
        bool setupOnly,
        bool noOpenWasProvided,
        bool portWasProvided)
    {
        RawArguments = rawArguments;
        ForwardedArguments = forwardedArguments;
        Port = port;
        SetupOnly = setupOnly;
        NoOpenWasProvided = noOpenWasProvided;
        PortWasProvided = portWasProvided;
    }

    /// <summary>Arguments exactly as received by the process.</summary>
    public IReadOnlyList<string> RawArguments { get; }

    /// <summary>
    /// Arguments passed to start-studio.ps1. This is the original sequence plus
    /// one <c>-NoOpen</c> switch when the caller did not provide it.
    /// </summary>
    public IReadOnlyList<string> ForwardedArguments { get; }

    /// <summary>The Studio HTTP port used for readiness and WebView navigation.</summary>
    public int Port { get; }

    /// <summary>Whether setup should complete without creating a WebView.</summary>
    public bool SetupOnly { get; }

    /// <summary>Whether the caller already supplied the no-browser switch.</summary>
    public bool NoOpenWasProvided { get; }

    /// <summary>Whether -Port was explicitly requested; never silently override it.</summary>
    public bool PortWasProvided { get; }

    public bool UsesWebView => !SetupOnly;

    public static LauncherOptions Parse(IEnumerable<string>? arguments)
    {
        string[] raw = (arguments ?? Array.Empty<string>()).ToArray();
        int port = DefaultPort;
        bool setupOnly = false;
        bool noOpen = false;
        bool portWasProvided = false;

        for (int index = 0; index < raw.Length; index++)
        {
            string argument = raw[index] ?? string.Empty;
            if (IsFalseSwitch(argument, "NoOpen"))
            {
                throw new ArgumentException(
                    "-NoOpen:$false/-NoOpen:false is not supported by the native shell; omit the switch or use -NoOpen.",
                    nameof(arguments));
            }

            if (IsSwitch(argument, "SetupOnly"))
            {
                setupOnly = true;
            }

            if (IsSwitch(argument, "NoOpen"))
            {
                noOpen = true;
            }

            if (TryGetInlineOption(argument, "Port", out string? inlinePort))
            {
                port = ParsePort(inlinePort);
                portWasProvided = true;
                continue;
            }

            if (IsOption(argument, "Port"))
            {
                if (index + 1 >= raw.Length || string.IsNullOrWhiteSpace(raw[index + 1]))
                {
                    throw new ArgumentException("-Port requires a TCP port number.", nameof(arguments));
                }

                port = ParsePort(raw[++index]);
                portWasProvided = true;
            }
        }

        var forwarded = new List<string>(raw.Length + (noOpen ? 0 : 1));
        forwarded.AddRange(raw);
        if (!noOpen)
        {
            forwarded.Add("-NoOpen");
        }

        return new LauncherOptions(
            new ReadOnlyCollection<string>(raw),
            new ReadOnlyCollection<string>(forwarded),
            port,
            setupOnly,
            noOpen,
            portWasProvided);
    }

    /// <summary>
    /// Append an explicit, internally selected -Port only when the caller
    /// left the default available for fallback. Keep raw arguments unchanged.
    /// </summary>
    internal LauncherOptions WithAutoSelectedPort(int port)
    {
        if (PortWasProvided)
        {
            throw new InvalidOperationException("An explicitly requested port cannot be overridden.");
        }

        if (port is < 1 or > 65535)
        {
            throw new ArgumentOutOfRangeException(nameof(port));
        }

        var forwarded = ForwardedArguments.ToList();
        forwarded.Add("-Port");
        forwarded.Add(port.ToString(CultureInfo.InvariantCulture));
        return new LauncherOptions(RawArguments, new ReadOnlyCollection<string>(forwarded),
            port, SetupOnly, NoOpenWasProvided, portWasProvided: false);
    }

    public static LauncherOptions Parse(IReadOnlyList<string> arguments) => Parse((IEnumerable<string>)arguments);

    private static int ParsePort(string? value)
    {
        if (!int.TryParse(value, out int port) || port is < 1 or > 65535)
        {
            throw new ArgumentException($"Invalid -Port value '{value}'. Expected an integer from 1 to 65535.");
        }

        return port;
    }

    private static bool IsOption(string argument, string name) =>
        string.Equals(argument, $"-{name}", StringComparison.OrdinalIgnoreCase);

    private static bool IsSwitch(string argument, string name)
    {
        if (IsOption(argument, name))
        {
            return true;
        }

        return argument.StartsWith($"-{name}:", StringComparison.OrdinalIgnoreCase) &&
               !argument.EndsWith(":$false", StringComparison.OrdinalIgnoreCase) &&
               !argument.EndsWith(":false", StringComparison.OrdinalIgnoreCase);
    }

    private static bool IsFalseSwitch(string argument, string name) =>
        argument.StartsWith($"-{name}:", StringComparison.OrdinalIgnoreCase) &&
        (argument.EndsWith(":$false", StringComparison.OrdinalIgnoreCase) ||
         argument.EndsWith(":false", StringComparison.OrdinalIgnoreCase));

    private static bool TryGetInlineOption(string argument, string name, out string? value)
    {
        string prefix = $"-{name}";
        if (argument.StartsWith(prefix + "=", StringComparison.OrdinalIgnoreCase) ||
            argument.StartsWith(prefix + ":", StringComparison.OrdinalIgnoreCase))
        {
            value = argument[(prefix.Length + 1)..];
            return true;
        }

        value = null;
        return false;
    }
}
