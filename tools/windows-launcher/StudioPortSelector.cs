using System.Net;
using System.Net.Sockets;

namespace IrodoriStudio.Launcher;

/// <summary>Keep the preferred Studio port, but avoid conflicts with other loopback services.</summary>
public static class StudioPortSelector
{
    // A stable fallback lets external local clients keep their configured URL.
    private const int FirstFallbackPort = 18765;
    private const int LastFallbackPort = 18864;

    // Drama3's shared service owns this port when it is installed. Keep it out
    // of the native Studio fallback range even when the service is stopped:
    // otherwise a cold Studio launch can claim the service port and make the
    // later shared-service start report a misleading address conflict. An
    // explicit -Port is still a diagnostic contract and is never rewritten.
    internal const int ReservedDrama3ServicePort = 18767;

    public static LauncherOptions ResolveForLaunch(LauncherOptions options)
    {
        ArgumentNullException.ThrowIfNull(options);
        if (options.SetupOnly)
        {
            return options;
        }

        // A user-specified port is a contract, not a hint. Fail before starting
        // the expensive Python backend instead of silently changing its address.
        if (options.PortWasProvided)
        {
            if (!CanBindLoopback(options.Port))
            {
                throw new ArgumentException(
                    $"Studio port 127.0.0.1:{options.Port} is already in use. Choose a different -Port.");
            }

            return options;
        }

        int selectedPort = SelectAvailableDefaultPort(options.Port);
        return selectedPort == options.Port ? options : options.WithAutoSelectedPort(selectedPort);
    }

    /// <summary>
    /// Prefer 8765, then a predictable range of fallback ports. A stable
    /// fallback is useful to clients such as the Chrome Reader extension.
    /// </summary>
    public static int SelectAvailableDefaultPort(int preferredPort)
    {
        if (preferredPort is < 1 or > 65535)
        {
            throw new ArgumentOutOfRangeException(nameof(preferredPort));
        }

        if (CanBindLoopback(preferredPort))
        {
            return preferredPort;
        }

        for (int candidate = FirstFallbackPort; candidate <= LastFallbackPort; candidate++)
        {
            if (candidate != preferredPort &&
                candidate != ReservedDrama3ServicePort &&
                CanBindLoopback(candidate))
            {
                return candidate;
            }
        }

        // If the predictable range is exhausted, still let the desktop app
        // start by asking the OS for an ephemeral loopback port.
        using var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.ExclusiveAddressUse = true;
        listener.Start();
        return ((IPEndPoint)listener.LocalEndpoint).Port;
    }

    private static bool CanBindLoopback(int port)
    {
        using var listener = new TcpListener(IPAddress.Loopback, port);
        listener.ExclusiveAddressUse = true;
        try
        {
            listener.Start();
            return true;
        }
        catch (SocketException)
        {
            return false;
        }
    }
}
