using System.IO;
using System.Text;
using System.Windows;
using System.Windows.Threading;

namespace PalworldUIDPalEditor.Wpf;

public partial class App : Application
{
    internal static bool IsLayoutSmokeTest { get; private set; }

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        CrashReporter.Install(this);
        IsLayoutSmokeTest = e.Args.Any(
            value => value.Equals("--layout-smoke-test", StringComparison.OrdinalIgnoreCase));
        string? outputDirectory = ArgumentValue(e.Args, "--output");
        try
        {
            MainWindow window = new();
            MainWindow = window;
            if (!IsLayoutSmokeTest)
            {
                window.Show();
                return;
            }

            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            window.ShowActivated = false;
            window.ShowInTaskbar = false;
            // Keep the dedicated smoke-test HWND inside the desktop compositor.
            // WPF may return an empty RenderTargetBitmap for a window parked far
            // outside the virtual screen, even though its layout measurements work.
            window.Left = SystemParameters.WorkArea.Left;
            window.Top = SystemParameters.WorkArea.Top;
            window.Show();
            // Run only after OnStartup has returned and WPF has completed its
            // first compositor pass.  Synchronous capture inside OnStartup can
            // produce correctly measured but fully transparent bitmaps.
            _ = Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle, new Action(async () =>
            {
                int exitCode;
                try
                {
                    exitCode = await LayoutSmokeRunner.RunAsync(
                        window,
                        outputDirectory ?? Path.Combine(Path.GetTempPath(), "PalworldUIDPalEditor-layout-smoke"));
                }
                catch (Exception exception)
                {
                    WriteSmokeFailure(outputDirectory, exception);
                    exitCode = 1;
                }
                window.Close();
                Shutdown(exitCode);
            }));
        }
        catch (Exception exception)
        {
            if (IsLayoutSmokeTest)
            {
                WriteSmokeFailure(outputDirectory, exception);
            }
            else
            {
                ShowStartupFailure(exception);
            }
            Shutdown(1);
        }
    }

    private static void ShowStartupFailure(Exception exception)
    {
        string logPath;
        try
        {
            logPath = CrashReporter.Write(exception, "アプリ起動");
        }
        catch
        {
            logPath = "（ログファイルの作成にも失敗しました）";
        }

        MessageBox.Show(
            "アプリの起動中にエラーが発生しました。\n\n" +
            $"エラーログ:\n{logPath}",
            "Palworld UIDパルエディター - 起動エラー",
            MessageBoxButton.OK,
            MessageBoxImage.Error);
    }

    private static void WriteSmokeFailure(string? outputDirectory, Exception exception)
    {
        if (string.IsNullOrWhiteSpace(outputDirectory))
        {
            return;
        }
        Directory.CreateDirectory(outputDirectory);
        File.WriteAllText(
            Path.Combine(outputDirectory, "fatal-error.txt"),
            exception.ToString(),
            new UTF8Encoding(encoderShouldEmitUTF8Identifier: false));
    }

    private static string? ArgumentValue(IReadOnlyList<string> arguments, string name)
    {
        for (int index = 0; index + 1 < arguments.Count; index++)
        {
            if (arguments[index].Equals(name, StringComparison.OrdinalIgnoreCase))
            {
                return arguments[index + 1];
            }
        }
        return null;
    }
}
