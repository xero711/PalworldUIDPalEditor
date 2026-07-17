using System.Collections.Concurrent;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace PalworldUIDPalEditor.Wpf;

internal sealed record CliResult(int ExitCode, string StandardOutput, string StandardError)
{
    public string CombinedOutput => string.Join(
        Environment.NewLine,
        new[] { StandardOutput.Trim(), StandardError.Trim() }.Where(value => value.Length > 0));
}

internal sealed class BackendCommandException : Exception
{
    public BackendCommandException(string message, CliResult result)
        : base(message)
    {
        Result = result;
    }

    public CliResult Result { get; }
}

internal sealed class PythonCliClient
{
    private readonly string? _packagedExecutable;
    private readonly string? _mainPy;
    private readonly ConcurrentDictionary<string, string> _iconPathCache =
        new(StringComparer.OrdinalIgnoreCase);

    public PythonCliClient()
    {
        string baseDirectory = AppContext.BaseDirectory;
        string packaged = Path.Combine(baseDirectory, "PalworldUIDPalEditor.exe");
        if (File.Exists(packaged))
        {
            _packagedExecutable = packaged;
            RepositoryRoot = baseDirectory;
        }
        else
        {
            RepositoryRoot = FindRepositoryRoot(baseDirectory)
                ?? FindRepositoryRoot(Environment.CurrentDirectory)
                ?? throw new FileNotFoundException(
                    "PalworldUIDPalEditorのmain.pyまたは配布EXEを見つけられません。" +
                    "環境変数PAL_UID_EDITOR_ROOTでリポジトリを指定できます。");
            _mainPy = Path.Combine(RepositoryRoot, "main.py");
        }
    }

    public string RepositoryRoot { get; }

    public string ResolveIconPath(string? iconName)
    {
        string fileName = string.IsNullOrWhiteSpace(iconName) ? "unknown_pal.png" : iconName;
        return _iconPathCache.GetOrAdd(fileName, ResolveIconPathCore);
    }

    private string ResolveIconPathCore(string fileName)
    {
        string[] roots =
        {
            Path.Combine(RepositoryRoot, "resources", "pal_icons"),
            Path.Combine(AppContext.BaseDirectory, "resources", "pal_icons"),
            Path.Combine(AppContext.BaseDirectory, "_internal", "resources", "pal_icons"),
        };
        foreach (string root in roots)
        {
            string candidate = Path.Combine(root, fileName);
            if (File.Exists(candidate))
            {
                return candidate;
            }
        }
        foreach (string root in roots)
        {
            string fallback = Path.Combine(root, "unknown_pal.png");
            if (File.Exists(fallback))
            {
                return fallback;
            }
        }
        return string.Empty;
    }

    public async Task<CliResult> RunAsync(
        IEnumerable<string> arguments,
        CancellationToken cancellationToken = default)
    {
        using Process process = new();
        ProcessStartInfo startInfo = new()
        {
            FileName = _packagedExecutable ?? "py.exe",
            WorkingDirectory = RepositoryRoot,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };
        if (_packagedExecutable is null)
        {
            startInfo.ArgumentList.Add("-3.13");
            startInfo.ArgumentList.Add(_mainPy!);
        }
        foreach (string argument in arguments)
        {
            startInfo.ArgumentList.Add(argument);
        }
        startInfo.Environment["PYTHONUTF8"] = "1";
        startInfo.Environment["PYTHONIOENCODING"] = "utf-8";
        process.StartInfo = startInfo;

        if (!process.Start())
        {
            throw new InvalidOperationException("Pythonバックエンドを起動できませんでした。");
        }

        // Drain both pipes concurrently.  Cancellation is handled around the
        // process itself so a killed backend cannot leave either read task hung.
        Task<string> stdoutTask = process.StandardOutput.ReadToEndAsync();
        Task<string> stderrTask = process.StandardError.ReadToEndAsync();
        using CancellationTokenSource timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(TimeSpan.FromMinutes(15));
        try
        {
            await process.WaitForExitAsync(timeout.Token).ConfigureAwait(false);
        }
        catch (OperationCanceledException) when (!process.HasExited)
        {
            try
            {
                process.Kill(entireProcessTree: true);
                await process.WaitForExitAsync(CancellationToken.None).ConfigureAwait(false);
            }
            catch
            {
                // Preserve the original cancellation/timeout as the useful error.
            }
            if (!cancellationToken.IsCancellationRequested)
            {
                throw new TimeoutException("バックエンド処理が15分以内に完了しなかったため停止しました。");
            }
            throw;
        }
        string stdout = await stdoutTask.ConfigureAwait(false);
        string stderr = await stderrTask.ConfigureAwait(false);
        CliResult result = new(process.ExitCode, stdout, stderr);
        if (result.ExitCode != 0)
        {
            string details = result.CombinedOutput;
            throw new BackendCommandException(
                details.Length > 0 ? details : $"バックエンドが終了コード{result.ExitCode}を返しました。",
                result);
        }
        return result;
    }

    public async Task<JsonObject> RunJsonAsync(
        IEnumerable<string> arguments,
        CancellationToken cancellationToken = default)
    {
        // Do the potentially large JSON parse off the WPF dispatcher thread.
        CliResult result = await RunAsync(arguments, cancellationToken).ConfigureAwait(false);
        JsonNode? node;
        try
        {
            node = JsonNode.Parse(result.StandardOutput);
        }
        catch (Exception exception)
        {
            throw new InvalidDataException(
                "バックエンドのJSON応答を解析できませんでした。\n" + result.StandardOutput,
                exception);
        }
        return node as JsonObject
            ?? throw new InvalidDataException("バックエンドのJSON応答ルートがオブジェクトではありません。");
    }

    public async Task<T> RunJsonAsync<T>(
        IEnumerable<string> arguments,
        JsonSerializerOptions? options = null,
        CancellationToken cancellationToken = default)
    {
        CliResult result = await RunAsync(arguments, cancellationToken).ConfigureAwait(false);
        try
        {
            T? value = JsonSerializer.Deserialize<T>(result.StandardOutput, options);
            return value is not null
                ? value
                : throw new InvalidDataException(
                    "バックエンドのJSON応答を型付きモデルへ変換できませんでした。");
        }
        catch (JsonException exception)
        {
            throw new InvalidDataException(
                "バックエンドのJSON応答を型付きモデルへ変換できませんでした。\n" +
                result.StandardOutput,
                exception);
        }
    }

    public static string CreateTemporaryJsonPath(string purpose)
    {
        string directory = Path.Combine(Path.GetTempPath(), "PalworldUIDPalEditor", "Wpf");
        Directory.CreateDirectory(directory);
        return Path.Combine(directory, $"{purpose}-{Guid.NewGuid():N}.json");
    }

    private static string? FindRepositoryRoot(string start)
    {
        string? configured = Environment.GetEnvironmentVariable("PAL_UID_EDITOR_ROOT");
        if (!string.IsNullOrWhiteSpace(configured) && File.Exists(Path.Combine(configured, "main.py")))
        {
            return Path.GetFullPath(configured);
        }

        DirectoryInfo? current;
        try
        {
            current = new DirectoryInfo(start);
        }
        catch
        {
            return null;
        }
        for (int depth = 0; current is not null && depth < 12; depth++, current = current.Parent)
        {
            if (File.Exists(Path.Combine(current.FullName, "main.py")) &&
                Directory.Exists(Path.Combine(current.FullName, "src", "uid_pal_editor")))
            {
                return current.FullName;
            }
        }
        return null;
    }
}
