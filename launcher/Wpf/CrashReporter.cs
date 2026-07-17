using System.IO;
using System.Text;
using System.Windows;
using System.Windows.Threading;

namespace PalworldUIDPalEditor.Wpf;

internal static class CrashReporter
{
    private static int _dialogShown;

    public static void Install(Application application)
    {
        application.DispatcherUnhandledException += OnDispatcherUnhandledException;
        AppDomain.CurrentDomain.UnhandledException += (_, eventArgs) =>
        {
            Exception exception = eventArgs.ExceptionObject as Exception
                ?? new InvalidOperationException(eventArgs.ExceptionObject?.ToString() ?? "不明な致命的エラー");
            Write(exception, "AppDomain");
        };
        TaskScheduler.UnobservedTaskException += (_, eventArgs) =>
        {
            Write(eventArgs.Exception, "TaskScheduler");
            eventArgs.SetObserved();
        };
    }

    public static string Write(Exception exception, string source)
    {
        string directory = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "PalworldUIDPalEditor",
            "Logs");
        Directory.CreateDirectory(directory);
        string path = Path.Combine(directory, $"error-{DateTime.Now:yyyy-MM-dd_HH-mm-ss-fff}.log");
        string text = $"発生日時: {DateTimeOffset.Now:O}{Environment.NewLine}" +
                      $"発生元: {source}{Environment.NewLine}" +
                      $"ツール: Palworld UIDパルエディター 2.3.3{Environment.NewLine}" +
                      $"OS: {Environment.OSVersion}{Environment.NewLine}" +
                      $".NET: {Environment.Version}{Environment.NewLine}{Environment.NewLine}" +
                      exception;
        File.WriteAllText(path, text, new UTF8Encoding(encoderShouldEmitUTF8Identifier: false));
        return path;
    }

    private static void OnDispatcherUnhandledException(
        object sender,
        DispatcherUnhandledExceptionEventArgs eventArgs)
    {
        string logPath;
        try
        {
            logPath = Write(eventArgs.Exception, "WPF Dispatcher");
        }
        catch
        {
            logPath = "（ログファイルの作成にも失敗しました）";
        }

        if (Interlocked.Exchange(ref _dialogShown, 1) == 0)
        {
            MessageBox.Show(
                "予期しないエラーが発生したため、安全のため処理を中止しました。\n" +
                "セーブデータは変更されていません。\n\n" +
                $"エラーログ:\n{logPath}",
                "Palworld UIDパルエディター - エラー",
                MessageBoxButton.OK,
                MessageBoxImage.Error);
        }

        eventArgs.Handled = true;
        Application.Current.Shutdown(1);
    }
}
