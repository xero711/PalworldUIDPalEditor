using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Runtime.CompilerServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

namespace PalworldUIDPalEditor.Wpf;

public partial class PalPickerWindow : Window, INotifyPropertyChanged
{
    private const int PageSize = 6;
    private readonly List<CatalogItem> _allItems;
    private readonly DispatcherTimer _themeTimer;
    private List<CatalogItem> _filteredItems = new();
    private CatalogItem? _selectedCharacter;
    private string _searchText = string.Empty;
    private int _pageIndex;
    private bool _lastLightTheme;
    private bool _lastHighContrast;

    public PalPickerWindow(IEnumerable<CatalogItem> items, string? currentCharacterId)
    {
        InitializeComponent();
        _allItems = items.OrderBy(item => item.Name, StringComparer.CurrentCultureIgnoreCase)
            .ThenBy(item => item.Id, StringComparer.OrdinalIgnoreCase)
            .ToList();
        _selectedCharacter = _allItems.FirstOrDefault(
            item => string.Equals(item.Id, currentCharacterId, StringComparison.OrdinalIgnoreCase));
        if (_selectedCharacter is not null)
        {
            _pageIndex = Math.Max(0, _allItems.IndexOf(_selectedCharacter) / PageSize);
        }
        DataContext = this;
        _lastLightTheme = ThemeManager.IsLightTheme();
        _lastHighContrast = ThemeManager.IsHighContrast();
        _themeTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2) };
        _themeTimer.Tick += (_, _) => RefreshTheme();
        Refresh();
    }

    public event PropertyChangedEventHandler? PropertyChanged;

    public ObservableCollection<CatalogItem> VisibleItems { get; } = new();

    public CatalogItem? SelectedCharacter
    {
        get => _selectedCharacter;
        private set
        {
            if (ReferenceEquals(_selectedCharacter, value))
            {
                return;
            }
            if (_selectedCharacter is not null)
            {
                _selectedCharacter.IsSelected = false;
            }
            _selectedCharacter = value;
            if (_selectedCharacter is not null)
            {
                _selectedCharacter.IsSelected = true;
            }
            Raise();
            Raise(nameof(HasSelection));
        }
    }

    public string SearchText
    {
        get => _searchText;
        set
        {
            if (_searchText == value)
            {
                return;
            }
            _searchText = value;
            Raise();
        }
    }

    public string PageText => _filteredItems.Count == 0
        ? "0 / 0 ページ"
        : $"{_pageIndex + 1} / {PageCount} ページ";

    public string ResultText => $"{_filteredItems.Count:N0}件";
    public bool CanGoPrevious => _pageIndex > 0;
    public bool CanGoNext => _pageIndex + 1 < PageCount;
    public bool HasSelection => SelectedCharacter is not null;
    private int PageCount => Math.Max(1, (int)Math.Ceiling(_filteredItems.Count / (double)PageSize));

    private void Refresh()
    {
        string query = SearchText.Trim();
        _filteredItems = _allItems.Where(item =>
            query.Length == 0 ||
            item.Id.Contains(query, StringComparison.OrdinalIgnoreCase) ||
            item.Name.Contains(query, StringComparison.CurrentCultureIgnoreCase) ||
            item.DisplayLabel.Contains(query, StringComparison.CurrentCultureIgnoreCase))
            .ToList();
        _pageIndex = Math.Clamp(_pageIndex, 0, PageCount - 1);
        VisibleItems.Clear();
        foreach (CatalogItem item in _filteredItems.Skip(_pageIndex * PageSize).Take(PageSize))
        {
            item.IsSelected = ReferenceEquals(item, SelectedCharacter);
            VisibleItems.Add(item);
        }
        Raise(nameof(PageText));
        Raise(nameof(ResultText));
        Raise(nameof(CanGoPrevious));
        Raise(nameof(CanGoNext));
    }

    private void Search_TextChanged(object sender, TextChangedEventArgs e)
    {
        _pageIndex = 0;
        Refresh();
    }

    private void Character_Click(object sender, RoutedEventArgs e)
    {
        if (sender is Button { Tag: CatalogItem item })
        {
            SelectedCharacter = item;
            Refresh();
        }
    }

    private void Previous_Click(object sender, RoutedEventArgs e)
    {
        if (CanGoPrevious)
        {
            _pageIndex--;
            Refresh();
        }
    }

    private void Next_Click(object sender, RoutedEventArgs e)
    {
        if (CanGoNext)
        {
            _pageIndex++;
            Refresh();
        }
    }

    private void Confirm_Click(object sender, RoutedEventArgs e)
    {
        if (SelectedCharacter is not null)
        {
            DialogResult = true;
        }
    }

    private void Cancel_Click(object sender, RoutedEventArgs e)
    {
        DialogResult = false;
    }

    private void Window_Loaded(object sender, RoutedEventArgs e)
    {
        ThemeManager.Apply(this, _lastLightTheme);
        _themeTimer.Start();
    }

    private void Window_Closed(object? sender, EventArgs e)
    {
        _themeTimer.Stop();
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

    private void Raise([CallerMemberName] string? propertyName = null)
    {
        PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(propertyName));
    }
}
