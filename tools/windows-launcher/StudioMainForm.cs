using System.Diagnostics;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace IrodoriStudio.Launcher;

/// <summary>
/// Native Studio shell. The backend remains a child process owned by this
/// form; the existing FastAPI SPA is rendered in WebView2 once it is ready.
/// </summary>
public sealed class StudioMainForm : Form
{
    private readonly string _scriptPath;
    private readonly string _powershellPath;
    private readonly string _workingDirectory;
    private readonly LauncherOptions _options;
    private readonly StudioBackendProcess _backend = new();
    private readonly CancellationTokenSource _lifecycleCancellation = new();
    private readonly Label _statusLabel;
    private readonly Label _detailLabel;
    private WebView2? _webView;
    private Task? _startupTask;
    private Task? _backendMonitorTask;
    private bool _ready;
    private bool _closing;
    private bool _allowClose;
    private bool _startupFailureShown;
    private bool _resourcesDisposed;
    private int _exitCode;

    public StudioMainForm(
        string scriptPath,
        string powershellPath,
        LauncherOptions options,
        string? workingDirectory = null)
    {
        _scriptPath = Path.GetFullPath(scriptPath);
        _powershellPath = powershellPath;
        _workingDirectory = Path.GetFullPath(workingDirectory ?? Path.GetDirectoryName(_scriptPath)!);
        _options = options;

        Text = "Irodori Studio";
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(1440, 900);
        MinimumSize = new Size(1100, 700);
        AutoScaleMode = AutoScaleMode.Dpi;

        _statusLabel = new Label
        {
            AutoSize = false,
            Dock = DockStyle.Fill,
            TextAlign = ContentAlignment.MiddleCenter,
            Font = new Font("Segoe UI", 16F, FontStyle.Regular, GraphicsUnit.Point),
            Text = "Irodori Studioを起動しています",
        };
        _detailLabel = new Label
        {
            AutoSize = false,
            Dock = DockStyle.Bottom,
            Height = 86,
            Padding = new Padding(24, 8, 24, 16),
            TextAlign = ContentAlignment.TopCenter,
            ForeColor = Color.DimGray,
            Text = $"ローカルサーバー 127.0.0.1:{_options.Port} を待機しています…",
        };
        Controls.Add(_statusLabel);
        Controls.Add(_detailLabel);

        Shown += OnShown;
    }

    public int ExitCode => _exitCode;

    public string? BackendLogPath => _backend.LogPath;

    public bool WebViewStarted => _webView is not null;

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (!_allowClose)
        {
            e.Cancel = true;
            if (!_closing)
            {
                _ = ShutdownAndCloseAsync();
            }

            return;
        }

        base.OnFormClosing(e);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing && !_resourcesDisposed)
        {
            _resourcesDisposed = true;
            _lifecycleCancellation.Cancel();
            _lifecycleCancellation.Dispose();
            _webView?.Dispose();
            _webView = null;
            _backend.Dispose();
        }

        base.Dispose(disposing);
    }

    private void OnShown(object? sender, EventArgs e)
    {
        Shown -= OnShown;
        _startupTask = StartStudioAsync();
    }

    private async Task StartStudioAsync()
    {
        try
        {
            _backend.Start(_powershellPath, _scriptPath, _options.ForwardedArguments, _workingDirectory);
            SetDetail($"ログ: {_backend.LogPath}");

            if (_options.SetupOnly)
            {
                SetStatus("初回セットアップを完了しています");
                int setupExitCode = await _backend.WaitForExitAsync(_lifecycleCancellation.Token).ConfigureAwait(true);
                if (setupExitCode != 0)
                {
                    await ShowStartupFailureAsync(setupExitCode).ConfigureAwait(true);
                    return;
                }

                _exitCode = 0;
                SetStatus("セットアップが完了しました");
                await CloseAfterShortDelayAsync().ConfigureAwait(true);
                return;
            }

            SetStatus("Irodori Studioを起動しています");
            Task slowStartupNotice = ShowSlowStartupNoticeAsync(_lifecycleCancellation.Token);
            await _backend.WaitUntilListeningAsync(_options.Port, _lifecycleCancellation.Token).ConfigureAwait(true);
            _ready = true;
            _ = slowStartupNotice;

            if (_closing)
            {
                return;
            }

            await InitializeWebViewAsync().ConfigureAwait(true);
            _backendMonitorTask = MonitorBackendAsync();
        }
        catch (OperationCanceledException) when (_lifecycleCancellation.IsCancellationRequested)
        {
            // User closed the window while startup was in progress.
        }
        catch (StudioBackendStartupException exception)
        {
            await ShowStartupFailureAsync(exception.ExitCode).ConfigureAwait(true);
        }
        catch (Exception exception)
        {
            await ShowStartupFailureAsync(_backend.ExitCode, exception).ConfigureAwait(true);
        }
    }

    private async Task InitializeWebViewAsync()
    {
        SetStatus("Studioを表示しています");

        string localAppData = Environment.GetEnvironmentVariable("LOCALAPPDATA") ??
                              Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        if (string.IsNullOrWhiteSpace(localAppData))
        {
            localAppData = AppContext.BaseDirectory;
        }

        string userDataFolder = Path.Combine(localAppData, "Irodori Studio", "WebView2");
        Directory.CreateDirectory(userDataFolder);

        var webView = new WebView2
        {
            Dock = DockStyle.Fill,
            CreationProperties = null,
            AllowExternalDrop = true,
        };
        _webView = webView;
        Controls.Add(webView);
        webView.BringToFront();

        CoreWebView2Environment environment = await CoreWebView2Environment.CreateAsync(
            browserExecutableFolder: null,
            userDataFolder: userDataFolder).ConfigureAwait(true);
        await webView.EnsureCoreWebView2Async(environment).ConfigureAwait(true);

        CoreWebView2 core = webView.CoreWebView2 ?? throw new InvalidOperationException("WebView2 did not initialize.");
        core.NavigationStarting += OnNavigationStarting;
        core.NavigationCompleted += (_, args) =>
        {
            if (!args.IsSuccess || _closing) return;
            _statusLabel.Hide();
            _detailLabel.Hide();
        };
        core.NewWindowRequested += OnNewWindowRequested;
        core.PermissionRequested += OnPermissionRequested;
        core.DownloadStarting += OnDownloadStarting;
        core.Navigate($"http://127.0.0.1:{_options.Port}/");
    }

    private async Task MonitorBackendAsync()
    {
        try
        {
            int exitCode = await _backend.WaitForExitAsync(_lifecycleCancellation.Token).ConfigureAwait(false);
            if (_closing || _lifecycleCancellation.IsCancellationRequested)
            {
                return;
            }

            await InvokeOnUiAsync(() => ShowStartupFailureAsync(exitCode)).ConfigureAwait(false);
        }
        catch (OperationCanceledException) when (_lifecycleCancellation.IsCancellationRequested)
        {
        }
    }

    private async Task ShowSlowStartupNoticeAsync(CancellationToken cancellationToken)
    {
        try
        {
            await Task.Delay(TimeSpan.FromSeconds(15), cancellationToken).ConfigureAwait(true);
            if (!_ready && !_closing)
            {
                SetDetail("初回セットアップや依存関係の更新中は時間がかかることがあります。しばらくお待ちください。\n" +
                          $"ログ: {_backend.LogPath}");
            }
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
        }
    }

    private async Task ShowStartupFailureAsync(int? exitCode, Exception? exception = null)
    {
        if (_startupFailureShown || _closing)
        {
            return;
        }

        _startupFailureShown = true;
        _exitCode = exitCode.GetValueOrDefault(1) == 0 ? 1 : exitCode.GetValueOrDefault(1);
        string detail = exception is null ? string.Empty : $"\n詳細: {exception.Message}";
        string message =
            $"終了コード: {exitCode?.ToString() ?? "不明"}\n" +
            $"ログ: {_backend.LogPath ?? "作成されていません"}{detail}";
        SetStatus("Irodori Studioを起動できませんでした");
        SetDetail(message);

        MessageBox.Show(
            this,
            $"Irodori Studioを起動できませんでした\n\n{message}",
            "Irodori Studio",
            MessageBoxButtons.OK,
            MessageBoxIcon.Error);
        await CloseAfterShortDelayAsync().ConfigureAwait(true);
    }

    private async Task CloseAfterShortDelayAsync()
    {
        await Task.Delay(80).ConfigureAwait(true);
        if (IsDisposed)
        {
            return;
        }

        _allowClose = true;
        Close();
    }

    private async Task ShutdownAndCloseAsync()
    {
        if (_closing)
        {
            return;
        }

        _closing = true;
        _webView?.Hide();
        _statusLabel.Show();
        _detailLabel.Show();
        SetStatus("Irodori Studioを終了しています");
        SetDetail("バックエンドを終了しています…");
        _lifecycleCancellation.Cancel();

        try
        {
            _webView?.CoreWebView2?.Stop();
        }
        catch
        {
            // WebView2 may already be tearing down; backend ownership still
            // has to be released even when navigation cancellation is late.
        }

        try
        {
            await _backend.StopAsync().ConfigureAwait(true);
        }
        catch (Exception exception)
        {
            SetDetail($"バックエンド終了時の警告: {exception.Message}");
        }
        finally
        {
            _webView?.Dispose();
            _webView = null;
            _allowClose = true;
            Close();
        }
    }

    private void OnNavigationStarting(object? sender, CoreWebView2NavigationStartingEventArgs e)
    {
        if (IsInternalUri(e.Uri))
        {
            return;
        }

        e.Cancel = true;
        OpenExternalUri(e.Uri);
    }

    private void OnNewWindowRequested(object? sender, CoreWebView2NewWindowRequestedEventArgs e)
    {
        if (IsInternalUri(e.Uri))
        {
            // Keep local Studio links inside the one native surface rather than
            // creating an unmanaged popup WebView.
            e.Handled = true;
            _webView?.CoreWebView2?.Navigate(e.Uri);
            return;
        }

        e.Handled = true;
        OpenExternalUri(e.Uri);
    }

    private void OnPermissionRequested(object? sender, CoreWebView2PermissionRequestedEventArgs e)
    {
        if (!Uri.TryCreate(e.Uri, UriKind.Absolute, out Uri? uri) || !IsStudioOrigin(uri))
        {
            // Never grant privileged WebView2 permissions to an external or
            // non-canonical loopback origin. Canonical Studio permissions are
            // intentionally left at WebView2's default state so the standard
            // browser prompt remains responsible for user consent.
            e.State = CoreWebView2PermissionState.Deny;
            e.Handled = true;
            return;
        }
        // Do not auto-allow microphone, camera, clipboard, or file access.
        // Leaving the event unhandled keeps WebView2's standard prompt and
        // preserves Recorder's user-approved microphone flow.
    }

    private static void OnDownloadStarting(object? sender, CoreWebView2DownloadStartingEventArgs e)
    {
        // Leave the default WebView2 download flow intact. Setting Handled or
        // Cancel here would break the SPA's audio/file exports.
        e.Handled = false;
    }

    private bool IsInternalUri(string rawUri)
    {
        if (!Uri.TryCreate(rawUri, UriKind.Absolute, out Uri? uri))
        {
            return false;
        }

        if (string.Equals(uri.AbsoluteUri, "about:blank", StringComparison.OrdinalIgnoreCase))
        {
            return true;
        }

        if (string.Equals(uri.Scheme, "blob", StringComparison.OrdinalIgnoreCase))
        {
            string innerUri = uri.AbsoluteUri["blob:".Length..];
            return Uri.TryCreate(innerUri, UriKind.Absolute, out Uri? blobOrigin) && IsStudioOrigin(blobOrigin);
        }

        return IsStudioOrigin(uri);
    }

    private bool IsStudioOrigin(Uri uri)
    {
        if (!uri.IsAbsoluteUri || uri.Scheme is not "http" || uri.Port != _options.Port)
        {
            return false;
        }

        return string.Equals(uri.Host, "127.0.0.1", StringComparison.OrdinalIgnoreCase);
    }

    private static void OpenExternalUri(string rawUri)
    {
        try
        {
            Process.Start(new ProcessStartInfo(rawUri) { UseShellExecute = true });
        }
        catch
        {
            // A malformed external link should not tear down the Studio shell.
        }
    }

    private void SetStatus(string text)
    {
        if (IsDisposed || !_statusLabel.IsHandleCreated)
        {
            return;
        }

        if (_statusLabel.InvokeRequired)
        {
            _statusLabel.BeginInvoke((Action)(() => SetStatus(text)));
            return;
        }

        _statusLabel.Text = text;
    }

    private void SetDetail(string text)
    {
        if (IsDisposed || !_detailLabel.IsHandleCreated)
        {
            return;
        }

        if (_detailLabel.InvokeRequired)
        {
            _detailLabel.BeginInvoke((Action)(() => SetDetail(text)));
            return;
        }

        _detailLabel.Text = text;
    }

    private Task InvokeOnUiAsync(Func<Task> action)
    {
        if (IsDisposed || !IsHandleCreated)
        {
            return Task.CompletedTask;
        }

        var completion = new TaskCompletionSource<object?>(TaskCreationOptions.RunContinuationsAsynchronously);
        BeginInvoke(new Action(async () =>
        {
            try
            {
                await action().ConfigureAwait(true);
                completion.TrySetResult(null);
            }
            catch (Exception exception)
            {
                completion.TrySetException(exception);
            }
        }));
        return completion.Task;
    }
}
