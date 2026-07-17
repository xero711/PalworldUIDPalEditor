using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Runtime.CompilerServices;
using System.Windows;
using System.Windows.Threading;

namespace PalworldUIDPalEditor.Wpf;

public sealed class BulkDeletePalItem : NotifyModel
{
    private bool _isChecked;

    public BulkDeletePalItem(PalViewModel pal)
    {
        Pal = pal;
    }

    public PalViewModel Pal { get; }
    public string InstanceId => Pal.InstanceId;
    public string DisplayName => Pal.DisplayName;
    public string CharacterId => Pal.CharacterId;
    public string LevelText => $"Lv {Pal.Level}";
    public string LocationText => Pal.LocationDisplay;
    public string InstanceIdText => $"ID …{Tail(Pal.InstanceId, 12)}";
    public string PassiveText => Pal.PassiveSkillIds.Count == 0
        ? "パッシブなし"
        : string.Join(" / ", Pal.PassiveSkillIds);

    public bool IsChecked
    {
        get => _isChecked;
        set => Set(ref _isChecked, value);
    }

    private static string Tail(string value, int length) =>
        value.Length <= length ? value : value[^length..];
}

public partial class BulkDeleteWindow : Window, INotifyPropertyChanged
{
    private const int PageSize = 8;
    private const double WorkAreaMargin = 24;
    private readonly List<BulkDeletePalItem> _allItems;
    private readonly int _maximumSelection;
    private List<BulkDeletePalItem> _filteredItems = new();
    private readonly DispatcherTimer _themeTimer;
    private bool _lastLightTheme;
    private bool _lastHighContrast;
    private string _searchText = string.Empty;
    private string _selectedLocation = "パルボックス";
    private int _pageIndex;

    public BulkDeleteWindow(IEnumerable<PalViewModel> pals, int maximumSelection)
    {
        if (maximumSelection < 1)
        {
            throw new ArgumentOutOfRangeException(nameof(maximumSelection));
        }
        InitializeComponent();
        _maximumSelection = maximumSelection;
        _allItems = pals
            .Where(pal => pal.IsEditable)
            .Select(pal => new BulkDeletePalItem(pal))
            .ToList();
        foreach (BulkDeletePalItem item in _allItems)
        {
            item.PropertyChanged += Item_PropertyChanged;
        }
        DataContext = this;
        _lastLightTheme = ThemeManager.IsLightTheme();
        _lastHighContrast = ThemeManager.IsHighContrast();
        _themeTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2) };
        _themeTimer.Tick += (_, _) => RefreshTheme();
        ConstrainToWorkArea();
        RefreshItems();
    }

    public event PropertyChangedEventHandler? PropertyChanged;
    public ObservableCollection<BulkDeletePalItem> VisibleItems { get; } = new();
    public IReadOnlyList<string> LocationOptions { get; } =
        new[] { "パルボックス", "すべて", "手持ち", "拠点配置", "その他" };

    public string SearchText
    {
        get => _searchText;
        set
        {
            if (Set(ref _searchText, value))
            {
                _pageIndex = 0;
                RefreshItems();
            }
        }
    }

    public string SelectedLocation
    {
        get => _selectedLocation;
        set
        {
            if (Set(ref _selectedLocation, value))
            {
                _pageIndex = 0;
                RefreshItems();
            }
        }
    }

    public bool CanGoPrevious => _pageIndex > 0;
    public bool CanGoNext => _pageIndex + 1 < PageCount;
    public string PageText => _filteredItems.Count == 0
        ? "0 / 0 ページ"
        : $"{_pageIndex + 1} / {PageCount} ページ";
    public string ResultCountText => $"候補 {_filteredItems.Count:N0}体 / 全 {_allItems.Count:N0}体";
    public string SelectedCountText =>
        $"削除対象: {_allItems.Count(item => item.IsChecked):N0}体 / 上限 {_maximumSelection:N0}体";
    public IReadOnlyList<PalViewModel> SelectedPals { get; private set; } =
        Array.Empty<PalViewModel>();
    private int PageCount => Math.Max(1, (int)Math.Ceiling(_filteredItems.Count / (double)PageSize));

    private bool Set<T>(ref T field, T value, [CallerMemberName] string? propertyName = null)
    {
        if (EqualityComparer<T>.Default.Equals(field, value))
        {
            return false;
        }
        field = value;
        PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(propertyName));
        return true;
    }

    private void Raise(string propertyName) =>
        PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(propertyName));

    private void RefreshItems()
    {
        string query = SearchText.Trim();
        _filteredItems = _allItems.Where(item =>
            (query.Length == 0 ||
             item.DisplayName.Contains(query, StringComparison.CurrentCultureIgnoreCase) ||
             item.CharacterId.Contains(query, StringComparison.OrdinalIgnoreCase) ||
             item.InstanceId.Contains(query, StringComparison.OrdinalIgnoreCase)) &&
            (SelectedLocation == "すべて" ||
             item.LocationText == SelectedLocation ||
             (SelectedLocation == "その他" && item.LocationText is not ("手持ち" or "パルボックス" or "拠点配置"))))
            .ToList();
        _pageIndex = Math.Clamp(_pageIndex, 0, PageCount - 1);
        VisibleItems.Clear();
        foreach (BulkDeletePalItem item in _filteredItems.Skip(_pageIndex * PageSize).Take(PageSize))
        {
            VisibleItems.Add(item);
        }
        Raise(nameof(CanGoPrevious));
        Raise(nameof(CanGoNext));
        Raise(nameof(PageText));
        Raise(nameof(ResultCountText));
    }

    private void Item_PropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName == nameof(BulkDeletePalItem.IsChecked))
        {
            Raise(nameof(SelectedCountText));
        }
    }

    private void PreviousPage_Click(object sender, RoutedEventArgs e)
    {
        if (CanGoPrevious)
        {
            _pageIndex--;
            RefreshItems();
        }
    }

    private void NextPage_Click(object sender, RoutedEventArgs e)
    {
        if (CanGoNext)
        {
            _pageIndex++;
            RefreshItems();
        }
    }

    private void SelectPage_Click(object sender, RoutedEventArgs e)
    {
        foreach (BulkDeletePalItem item in VisibleItems)
        {
            item.IsChecked = true;
        }
    }

    private void ClearSelection_Click(object sender, RoutedEventArgs e)
    {
        foreach (BulkDeletePalItem item in _allItems)
        {
            item.IsChecked = false;
        }
    }

    private void Confirm_Click(object sender, RoutedEventArgs e)
    {
        PalViewModel[] selected = _allItems
            .Where(item => item.IsChecked)
            .Select(item => item.Pal)
            .ToArray();
        if (selected.Length == 0)
        {
            MessageBox.Show(
                this,
                "削除するパルを1体以上選択してください。",
                "削除対象が未選択です",
                MessageBoxButton.OK,
                MessageBoxImage.Information);
            return;
        }
        if (selected.Length > _maximumSelection)
        {
            MessageBox.Show(
                this,
                $"一度に削除できるのは{_maximumSelection:N0}体までです。選択数を減らしてください。",
                "削除対象が多すぎます",
                MessageBoxButton.OK,
                MessageBoxImage.Warning);
            return;
        }
        SelectedPals = selected;
        DialogResult = true;
    }

    private void Cancel_Click(object sender, RoutedEventArgs e) => DialogResult = false;

    private void Window_Loaded(object sender, RoutedEventArgs e)
    {
        ConstrainToWorkArea();
        ThemeManager.Apply(this, _lastLightTheme);
        _themeTimer.Start();
    }

    private void Window_Closed(object? sender, EventArgs e)
    {
        _themeTimer.Stop();
        foreach (BulkDeletePalItem item in _allItems)
        {
            item.PropertyChanged -= Item_PropertyChanged;
        }
    }

    private void ConstrainToWorkArea()
    {
        Rect workArea = SystemParameters.WorkArea;
        double maximumWidth = Math.Max(1, workArea.Width - WorkAreaMargin);
        double maximumHeight = Math.Max(1, workArea.Height - WorkAreaMargin);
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
