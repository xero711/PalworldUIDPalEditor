using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Runtime.CompilerServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Threading;

namespace PalworldUIDPalEditor.Wpf;

public sealed class SkillChoiceItem
{
    public string SaveId { get; init; } = string.Empty;
    public string Name { get; init; } = string.Empty;
    public string Detail { get; init; } = string.Empty;
    public bool IsKnown { get; init; }
    public bool IsEligible { get; init; }
    public bool IsProtectedExisting { get; init; }

    public string SearchValue => $"{Name}\n{SaveId}\n{Detail}";

    public SkillChoiceItem CopyForCurrent() => new()
    {
        SaveId = SaveId,
        Name = Name,
        Detail = Detail,
        IsKnown = IsKnown,
        IsEligible = IsEligible,
        IsProtectedExisting = false,
    };
}

public partial class SkillPickerWindow : Window, INotifyPropertyChanged
{
    private readonly List<SkillChoiceItem> _allCandidates = new();
    private readonly SkillFieldKind _field;
    private readonly int _safeLimit;
    private readonly DispatcherTimer _themeTimer;
    private SkillChoiceItem? _selectedCurrentItem;
    private string _searchText = string.Empty;
    private string _messageText = string.Empty;
    private bool _lastLightTheme;
    private bool _lastHighContrast;
    private bool _hasAuditedCandidates;

    public SkillPickerWindow(
        UiCatalogResponse catalog,
        string characterId,
        SkillFieldKind field,
        IEnumerable<string> currentValues,
        int safeLimit)
    {
        InitializeComponent();
        _field = field;
        _safeLimit = safeLimit > 0 ? safeLimit : throw new ArgumentOutOfRangeException(nameof(safeLimit));
        Heading = field switch
        {
            SkillFieldKind.Passive => "パッシブスキルを選択",
            SkillFieldKind.Active => "装備するアクティブ技を選択",
            SkillFieldKind.Mastered => "習得済みアクティブ技を選択",
            _ => "スキルを選択",
        };
        Title = Heading;

        CatalogItem? character = catalog.Characters.FirstOrDefault(item =>
            string.Equals(item.Id, characterId, StringComparison.OrdinalIgnoreCase));
        CharacterText = $"対象パル: {character?.Name ?? characterId}  [{characterId}]";

        IReadOnlyList<CatalogItem> globalItems = field == SkillFieldKind.Passive
            ? catalog.Passives
            : catalog.ActiveSkills;
        Dictionary<string, CatalogItem> lookup = globalItems
            .Where(item => !string.IsNullOrWhiteSpace(item.Id))
            .GroupBy(item => SkillId.Identity(item.Id), StringComparer.OrdinalIgnoreCase)
            .ToDictionary(group => group.Key, group => group.First(), StringComparer.OrdinalIgnoreCase);

        HashSet<string> eligibleIdentities = new(StringComparer.OrdinalIgnoreCase);
        CharacterSkillSet? auditedSkillSet = null;
        if (catalog.TryGetCharacterSkillSet(characterId, out CharacterSkillSet? skillSet))
        {
            auditedSkillSet = skillSet;
            _hasAuditedCandidates = true;
            IReadOnlyList<string> allowedValues;
            if (field == SkillFieldKind.Passive)
            {
                allowedValues = skillSet.PassiveSkills.Count == 0
                    ? catalog.DefaultPassiveSkillIds
                    : skillSet.PassiveSkills;
            }
            else
            {
                // The catalog normalizes the large universally usable pool at
                // the root and stores only this species' direct PAK learnset in
                // each set.  Union only after the CharacterID set is found;
                // an unknown CharacterID must never inherit the global defaults.
                allowedValues = catalog.DefaultActiveSkillIds
                    .Concat(skillSet.ForField(field))
                    .ToArray();
            }
            foreach (string allowedId in allowedValues)
            {
                string identity = SkillId.Identity(allowedId);
                if (!eligibleIdentities.Add(identity) || !lookup.TryGetValue(identity, out CatalogItem? item))
                {
                    continue;
                }
                _allCandidates.Add(CreateCatalogChoice(
                    item,
                    allowedId,
                    field,
                    skillSet.DetailFor(allowedId)));
            }
        }

        HashSet<string> currentIdentities = new(StringComparer.OrdinalIgnoreCase);
        foreach (string raw in currentValues)
        {
            string value = raw.Trim();
            if (value.Length == 0)
            {
                continue;
            }
            string identity = SkillId.Identity(value);
            currentIdentities.Add(identity);
            bool known = lookup.TryGetValue(identity, out CatalogItem? item);
            bool eligible = eligibleIdentities.Contains(identity);
            CurrentItems.Add(new SkillChoiceItem
            {
                SaveId = value, // no-op round trips preserve the exact enum spelling
                Name = known ? item!.Name : "不明な既存スキル（保持）",
                Detail = known
                    ? BuildDetail(
                        item!,
                        eligible
                            ? "現在値 / 使用可能"
                            : "現在値 / このパルの監査済み候補外",
                        auditedSkillSet?.DetailFor(value))
                    : "未知IDのため安全に保持します。この画面では削除できません。",
                IsKnown = known,
                IsEligible = eligible,
                IsProtectedExisting = !known,
            });
        }

        DataContext = this;
        _lastLightTheme = ThemeManager.IsLightTheme();
        _lastHighContrast = ThemeManager.IsHighContrast();
        _themeTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2) };
        _themeTimer.Tick += (_, _) => RefreshTheme();
        RefreshCandidates();
    }

    public event PropertyChangedEventHandler? PropertyChanged;

    public ObservableCollection<SkillChoiceItem> VisibleCandidates { get; } = new();
    public ObservableCollection<SkillChoiceItem> CurrentItems { get; } = new();
    public IReadOnlyList<string> SelectedSkillIds => CurrentItems.Select(item => item.SaveId).ToArray();

    public string Heading { get; }
    public string CharacterText { get; }
    public string LimitText => $"安全上限: {_safeLimit:N0}件";
    public string CandidateCountText => $"候補 {VisibleCandidates.Count:N0}件";
    public string CurrentCountText => CurrentItems.Count > _safeLimit
        ? $"現在 {CurrentItems.Count:N0}件（既存の上限超過を保持）"
        : $"現在 {CurrentItems.Count:N0} / {_safeLimit:N0}件";
    public string AuditNotice => _hasAuditedCandidates
        ? "解析済みゲームデータから、このCharacterIDで使用可能と確認できた候補だけを表示しています。"
        : "このCharacterIDの解析済み候補データがありません。安全のため新しい候補の追加は無効です。既存値は保持されます。";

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

    public string MessageText
    {
        get => _messageText;
        private set
        {
            if (_messageText == value)
            {
                return;
            }
            _messageText = value;
            Raise();
        }
    }

    public SkillChoiceItem? SelectedCurrentItem
    {
        get => _selectedCurrentItem;
        set
        {
            if (ReferenceEquals(_selectedCurrentItem, value))
            {
                return;
            }
            _selectedCurrentItem = value;
            Raise();
            RaiseActionState();
        }
    }

    public bool CanAdd => _hasAuditedCandidates &&
        CandidateList.SelectedItems.Count > 0 &&
        CurrentItems.Count <= _safeLimit &&
        CurrentItems.Count + CandidateList.SelectedItems.Count <= _safeLimit;
    public bool CanRemove => SelectedCurrentItem is not null && !SelectedCurrentItem.IsProtectedExisting;
    public bool CanMoveUp => SelectedCurrentItem is not null && CurrentItems.IndexOf(SelectedCurrentItem) > 0;
    public bool CanMoveDown => SelectedCurrentItem is not null &&
        CurrentItems.IndexOf(SelectedCurrentItem) >= 0 &&
        CurrentItems.IndexOf(SelectedCurrentItem) < CurrentItems.Count - 1;

    private static SkillChoiceItem CreateCatalogChoice(
        CatalogItem item,
        string allowedId,
        SkillFieldKind field,
        CharacterSkillDetail? characterDetail)
    {
        string saveId = string.IsNullOrWhiteSpace(item.SaveId)
            ? SkillId.ForSave(field, allowedId)
            : item.SaveId!;
        return new SkillChoiceItem
        {
            SaveId = saveId,
            Name = string.IsNullOrWhiteSpace(item.Name) ? item.Id : item.Name,
            Detail = BuildDetail(item, "使用可能", characterDetail),
            IsKnown = true,
            IsEligible = true,
        };
    }

    private static string BuildDetail(
        CatalogItem item,
        string status,
        CharacterSkillDetail? characterDetail = null)
    {
        List<string> parts = new() { status };
        bool hasStructuredMetadata = false;
        if (!string.IsNullOrWhiteSpace(item.Classification))
        {
            parts.Add($"付与元区分: {PassiveClassName(item.Classification)}");
            hasStructuredMetadata = true;
        }
        if (item.Rank is double rank)
        {
            parts.Add($"ランク {rank:0.##}");
            hasStructuredMetadata = true;
        }
        if (!string.IsNullOrWhiteSpace(item.Element))
        {
            parts.Add($"属性: {ElementName(item.Element)}");
            hasStructuredMetadata = true;
        }
        if (item.Power is double power)
        {
            parts.Add($"威力 {power:0.##}");
            hasStructuredMetadata = true;
        }
        if (item.Cooldown is double cooldown)
        {
            parts.Add($"CT {cooldown:0.##}秒");
            hasStructuredMetadata = true;
        }
        int? firstLearnLevel = characterDetail?.FirstLearnLevel ?? characterDetail?.Level;
        if (firstLearnLevel is int level)
        {
            parts.Add($"レベル{level}習得");
            hasStructuredMetadata = true;
        }
        IReadOnlyList<string> sources = characterDetail?.Sources.Count > 0
            ? characterDetail.Sources
            : !string.IsNullOrWhiteSpace(characterDetail?.Source)
                ? new[] { characterDetail!.Source! }
                : Array.Empty<string>();
        if (sources.Count > 0)
        {
            parts.Add($"習得元: {string.Join("・", sources.Select(LearnSourceName).Distinct())}");
            hasStructuredMetadata = true;
        }
        else if (characterDetail?.UniversallyUsable == true ||
                 characterDetail?.Universal == true ||
                 item.UniversallyUsable)
        {
            parts.Add("習得元: 監査済み汎用技");
            hasStructuredMetadata = true;
        }
        string description = item.Description;
        if (!string.IsNullOrWhiteSpace(description))
        {
            parts.Add(description.Replace("\r", " ").Replace("\n", " "));
        }
        else if (!hasStructuredMetadata && !string.IsNullOrWhiteSpace(item.Detail))
        {
            parts.Add(item.Detail.Replace("\r", " ").Replace("\n", " "));
        }
        return string.Join(" / ", parts.Distinct(StringComparer.CurrentCultureIgnoreCase));
    }

    private static string ElementName(string value) => value switch
    {
        "Normal" => "無",
        "Fire" => "炎",
        "Water" => "水",
        "Electricity" => "雷",
        "Leaf" => "草",
        "Dark" => "闇",
        "Dragon" => "竜",
        "Earth" => "地",
        "Ice" => "氷",
        _ => value,
    };

    private static string PassiveClassName(string value) => value switch
    {
        "normal" => "通常",
        "limited" => "限定",
        "rare" => "希少個体",
        "world_tree" => "世界樹",
        "mutation" => "突然変異",
        "internal" => "内部データ",
        _ => value,
    };

    private static string LearnSourceName(string value) => value switch
    {
        "levelup" => "レベルアップ",
        "egg" => "タマゴ技",
        "universal" => "監査済み汎用技",
        _ => value,
    };

    private void RefreshCandidates()
    {
        HashSet<string> selected = CurrentItems
            .Select(item => SkillId.Identity(item.SaveId))
            .ToHashSet(StringComparer.OrdinalIgnoreCase);
        string query = SearchText.Trim();
        IEnumerable<SkillChoiceItem> filtered = _allCandidates
            .Where(item => !selected.Contains(SkillId.Identity(item.SaveId)))
            .Where(item => query.Length == 0 ||
                item.SearchValue.Contains(query, StringComparison.CurrentCultureIgnoreCase))
            .OrderBy(item => item.Name, StringComparer.CurrentCultureIgnoreCase)
            .ThenBy(item => item.SaveId, StringComparer.OrdinalIgnoreCase);

        VisibleCandidates.Clear();
        foreach (SkillChoiceItem item in filtered)
        {
            VisibleCandidates.Add(item);
        }
        Raise(nameof(CandidateCountText));
        Raise(nameof(CurrentCountText));
        Raise(nameof(AuditNotice));
        RaiseActionState();
    }

    private void AddSelectedCandidates()
    {
        List<SkillChoiceItem> selected = CandidateList.SelectedItems.Cast<SkillChoiceItem>().ToList();
        if (selected.Count == 0)
        {
            MessageText = "左の候補を1件以上選択してください。Ctrlキーで複数選択できます。";
            return;
        }
        if (!_hasAuditedCandidates)
        {
            MessageText = "解析済み候補がないため追加できません。";
            return;
        }
        if (CurrentItems.Count > _safeLimit)
        {
            MessageText = "既存値が安全上限を超えています。既存値は保持できますが、新しい項目は追加できません。";
            return;
        }
        if (CurrentItems.Count + selected.Count > _safeLimit)
        {
            MessageText = $"選択すると安全上限{_safeLimit:N0}件を超えます。選択数を減らしてください。";
            return;
        }
        foreach (SkillChoiceItem item in selected)
        {
            CurrentItems.Add(item.CopyForCurrent());
        }
        MessageText = $"{selected.Count:N0}件を現在値へ追加しました。";
        RefreshCandidates();
    }

    private void Add_Click(object sender, RoutedEventArgs e) => AddSelectedCandidates();

    private void Candidate_DoubleClick(object sender, MouseButtonEventArgs e)
    {
        if (CandidateList.SelectedItems.Count == 1)
        {
            AddSelectedCandidates();
        }
    }

    private void Remove_Click(object sender, RoutedEventArgs e)
    {
        if (SelectedCurrentItem is null)
        {
            return;
        }
        if (SelectedCurrentItem.IsProtectedExisting)
        {
            MessageText = "未知の既存IDは、意図しないデータ消失を防ぐためこの画面では削除できません。";
            return;
        }
        int index = CurrentItems.IndexOf(SelectedCurrentItem);
        CurrentItems.RemoveAt(index);
        SelectedCurrentItem = CurrentItems.ElementAtOrDefault(Math.Min(index, CurrentItems.Count - 1));
        MessageText = "選択した項目を外しました。";
        RefreshCandidates();
    }

    private void Up_Click(object sender, RoutedEventArgs e)
    {
        MoveCurrent(-1);
    }

    private void Down_Click(object sender, RoutedEventArgs e)
    {
        MoveCurrent(1);
    }

    private void MoveCurrent(int offset)
    {
        if (SelectedCurrentItem is null)
        {
            return;
        }
        int oldIndex = CurrentItems.IndexOf(SelectedCurrentItem);
        int newIndex = oldIndex + offset;
        if (oldIndex < 0 || newIndex < 0 || newIndex >= CurrentItems.Count)
        {
            return;
        }
        CurrentItems.Move(oldIndex, newIndex);
        CurrentList.SelectedItem = SelectedCurrentItem;
        RaiseActionState();
    }

    private void Search_TextChanged(object sender, TextChangedEventArgs e)
    {
        RefreshCandidates();
    }

    private void Candidate_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        MessageText = string.Empty;
        RaiseActionState();
    }

    private void Current_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (SelectedCurrentItem?.IsProtectedExisting == true)
        {
            MessageText = "この未知IDは既存セーブの値です。安全のため保持され、削除は無効です。";
        }
        RaiseActionState();
    }

    private void Confirm_Click(object sender, RoutedEventArgs e)
    {
        DialogResult = true;
    }

    private void Cancel_Click(object sender, RoutedEventArgs e)
    {
        DialogResult = false;
    }

    private void Window_Loaded(object sender, RoutedEventArgs e)
    {
        ThemeManager.Apply(this, _lastLightTheme);
        _themeTimer.Start();
        SearchBox.Focus();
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

    private void RaiseActionState()
    {
        Raise(nameof(CanAdd));
        Raise(nameof(CanRemove));
        Raise(nameof(CanMoveUp));
        Raise(nameof(CanMoveDown));
        Raise(nameof(CurrentCountText));
    }

    private void Raise([CallerMemberName] string? propertyName = null)
    {
        PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(propertyName));
    }
}
