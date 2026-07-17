using System.ComponentModel;
using System.Runtime.CompilerServices;
using System.Windows;
using System.Windows.Threading;

namespace PalworldUIDPalEditor.Wpf;

public partial class DuplicateCountWindow : Window, INotifyPropertyChanged
{
    private readonly DispatcherTimer _themeTimer;
    private bool _lastLightTheme;
    private bool _lastHighContrast;
    private string _countText = "1";
    private readonly int _maximumCount;

    public DuplicateCountWindow(string selectedPalText, int maximumCount)
    {
        if (maximumCount < 1)
        {
            throw new ArgumentOutOfRangeException(
                nameof(maximumCount),
                "複製数の上限は1以上である必要があります。");
        }
        InitializeComponent();
        SelectedPalText = selectedPalText;
        _maximumCount = maximumCount;
        MaximumCount = maximumCount;
        DataContext = this;
        _lastLightTheme = ThemeManager.IsLightTheme();
        _lastHighContrast = ThemeManager.IsHighContrast();
        _themeTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2) };
        _themeTimer.Tick += (_, _) => RefreshTheme();
    }

    public event PropertyChangedEventHandler? PropertyChanged;

    public string SelectedPalText { get; }

    public decimal MaximumCount { get; }

    public string RangeText => $"1～{_maximumCount}体";

    public string CountText
    {
        get => _countText;
        set
        {
            if (_countText == value)
            {
                return;
            }
            _countText = value;
            PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(nameof(CountText)));
        }
    }

    public int DuplicateCount { get; private set; }

    private void Window_Loaded(object sender, RoutedEventArgs e)
    {
        ThemeManager.Apply(this, _lastLightTheme);
        _themeTimer.Start();
        CountTextBox.Focus();
        CountTextBox.SelectAll();
    }

    private void Window_Closed(object? sender, EventArgs e) => _themeTimer.Stop();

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

    private void Confirm_Click(object sender, RoutedEventArgs e)
    {
        if (!int.TryParse(CountText, out int count) || count < 1 || count > _maximumCount)
        {
            MessageBox.Show(
                this,
                $"複製する体数は1～{_maximumCount}の範囲で入力してください。",
                "複製数を確認してください",
                MessageBoxButton.OK,
                MessageBoxImage.Warning);
            CountTextBox.Focus();
            CountTextBox.SelectAll();
            return;
        }
        DuplicateCount = count;
        DialogResult = true;
    }

    private void Cancel_Click(object sender, RoutedEventArgs e) => DialogResult = false;
}
