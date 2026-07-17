using System.Windows;
using System.Windows.Input;
using System.Windows.Threading;

namespace PalworldUIDPalEditor.Wpf;

public partial class SaveConfirmationWindow : Window
{
    private const double WorkAreaMargin = 24;
    private readonly DispatcherTimer _themeTimer;
    private bool _lastLightTheme;
    private bool _lastHighContrast;

    public SaveConfirmationWindow(string details, int changeCount)
    {
        InitializeComponent();
        Details = details ?? string.Empty;
        ChangeCount = Math.Max(0, changeCount);
        DataContext = this;
        _lastLightTheme = ThemeManager.IsLightTheme();
        _lastHighContrast = ThemeManager.IsHighContrast();
        _themeTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2) };
        _themeTimer.Tick += (_, _) => RefreshTheme();
        ConstrainToWorkArea();
    }

    public string Details { get; }

    public int ChangeCount { get; }

    public string SummaryText => ChangeCount > 0
        ? $"検証済みの変更: {ChangeCount:N0}項目"
        : "検証済みの変更を保存します";

    private void Window_Loaded(object sender, RoutedEventArgs e)
    {
        ConstrainToWorkArea();
        ThemeManager.Apply(this, _lastLightTheme);
        _themeTimer.Start();
        CancelButton.Focus();
    }

    private void Window_Closed(object? sender, EventArgs e) => _themeTimer.Stop();

    private void Window_PreviewKeyDown(object sender, KeyEventArgs e)
    {
        Key key = e.Key == Key.System ? e.SystemKey : e.Key;
        if (Keyboard.Modifiers == ModifierKeys.Alt && key == Key.S)
        {
            ConfirmSave();
            e.Handled = true;
        }
    }

    private void Confirm_Click(object sender, RoutedEventArgs e) => ConfirmSave();

    private void Cancel_Click(object sender, RoutedEventArgs e) => DialogResult = false;

    private void ConfirmSave() => DialogResult = true;

    private void ConstrainToWorkArea()
    {
        Rect workArea = SystemParameters.WorkArea;
        double maximumWidth = Math.Max(1, workArea.Width - WorkAreaMargin);
        double maximumHeight = Math.Max(1, workArea.Height - WorkAreaMargin);

        // A small or high-DPI screen must still keep the action buttons reachable.
        MinWidth = Math.Min(MinWidth, maximumWidth);
        MinHeight = Math.Min(MinHeight, maximumHeight);
        MaxWidth = maximumWidth;
        MaxHeight = maximumHeight;
        Width = Math.Clamp(Width, MinWidth, MaxWidth);
        Height = Math.Clamp(Height, MinHeight, MaxHeight);
    }

    private void RefreshTheme()
    {
        bool light = ThemeManager.IsLightTheme();
        bool highContrast = ThemeManager.IsHighContrast();
        if (light == _lastLightTheme && highContrast == _lastHighContrast)
        {
            return;
        }
        _lastLightTheme = light;
        _lastHighContrast = highContrast;
        ThemeManager.Apply(this, light);
    }
}
