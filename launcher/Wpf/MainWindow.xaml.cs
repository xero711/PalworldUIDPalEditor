using System.Diagnostics;
using Microsoft.Win32;
using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

namespace PalworldUIDPalEditor.Wpf;

public partial class MainWindow : Window, INotifyPropertyChanged
{
    private const int MinimumPageSize = 5;
    private const int MaximumPageSize = 8;
    private const double PalRowHeight = 48;
    private const double PalRowSpacing = 4;
    private const string AlphaCharacterPrefix = "BOSS_";
    internal static IReadOnlyList<string> BaseOptimizationPassiveIds { get; } = new[]
    {
        "CraftSpeed_up3", // 超絶技巧: 作業速度 +75%
        "Rare", // 希少: 攻撃 +15%、作業速度 +20%
        "CraftSpeed_up2", // 職人気質: 作業速度 +50%
        "CraftSpeed_up1", // まじめ: 作業速度 +20%
    };
    internal static IReadOnlyList<string> FarmOptimizationPassiveIds { get; } = new[]
    {
        "PAL_Sanity_Down_2", // ワーカーホリック: SAN減少 -15%
        "PAL_FullStomach_Down_2", // ダイエットマスター: 満腹度減少 -15%
        "PAL_Sanity_Down_1", // ポジティブ思考: SAN減少 -10%
        "PAL_FullStomach_Down_1", // 小食: 満腹度減少 -10%
    };
    internal static IReadOnlyList<string> MovementOptimizationPassiveIds { get; } = new[]
    {
        "Legend", // 伝説: 攻撃・防御・移動速度 +20%
        "MoveSpeed_up_3", // 神速: 移動速度 +30%
        "MoveSpeed_up_2", // 走るのが得意: 移動速度 +20%
        "MoveSpeed_up_1", // すばしこい: 移動速度 +10%
    };
    internal static IReadOnlyList<string> CombatOptimizationCorePassiveIds { get; } = new[]
    {
        "PAL_ALLAttack_up3", // 鬼神: 攻撃 +30%、防御 +5%
        "Noukin", // 脳筋: 攻撃 +30%、作業速度 -50%
        "CoolTimeReduction_Up_1", // 冷静沈着: CT -30%、攻撃 +10%
    };
    private static readonly IReadOnlyDictionary<string, string> StatusLabels =
        new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            ["dry_run"] = "事前検証完了（未保存）",
            ["saved"] = "保存完了",
            ["no_changes"] = "変更なし",
            ["error"] = "エラー",
        };
    private static readonly IReadOnlyDictionary<string, string> FieldLabels =
        new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            ["nickname"] = "ニックネーム",
            ["character_id"] = "パルID / キャラクターID",
            ["level"] = "レベル",
            ["exp"] = "経験値",
            ["hp"] = "現在HP",
            ["max_hp"] = "最大HP",
            ["attack"] = "攻撃力",
            ["defense"] = "防御力",
            ["work_speed"] = "作業速度",
            ["gender"] = "性別",
            ["awakening"] = "覚醒",
            ["friendship_points"] = "親密度",
            ["favorite_index"] = "お気に入り番号",
            ["is_rare_pal"] = "ラッキー / 希少",
            ["is_imported_character"] = "インポートキャラクター / DNA",
            ["hp_iv"] = "HP個体値",
            ["melee_iv"] = "近接個体値",
            ["attack_iv"] = "攻撃個体値",
            ["defense_iv"] = "防御個体値",
            ["condensation_rank"] = "濃縮ランク",
            ["soul_hp"] = "HPソウル強化",
            ["soul_attack"] = "攻撃ソウル強化",
            ["soul_defense"] = "防御ソウル強化",
            ["soul_work_speed"] = "作業速度ソウル強化",
            ["passive_skills"] = "パッシブスキル",
            ["active_skills"] = "装備中の技",
            ["mastered_skills"] = "習得済み技",
            ["work_suitability"] = "作業適性",
        };
    private static readonly IReadOnlyList<string> PersistedEditableFields = new[]
    {
        "nickname", "character_id", "level", "exp", "hp", "gender",
        "awakening", "friendship_points", "favorite_index", "is_rare_pal",
        "is_imported_character", "hp_iv", "melee_iv", "attack_iv",
        "defense_iv", "condensation_rank", "soul_hp", "soul_attack",
        "soul_defense", "soul_work_speed", "passive_skills", "active_skills",
        "mastered_skills", "work_suitability",
    };
    private static readonly JsonSerializerOptions SerializerOptions = new()
    {
        PropertyNameCaseInsensitive = true,
        WriteIndented = true,
    };
    private static readonly JsonSerializerOptions CompactSerializerOptions = new()
    {
        PropertyNameCaseInsensitive = true,
        WriteIndented = false,
    };

    private readonly PythonCliClient _backend;
    private readonly DispatcherTimer _themeTimer;
    private readonly DispatcherTimer _busyElapsedTimer;
    private readonly List<PalViewModel> _allPals = new();
    private List<PalViewModel> _filteredPals = new();
    private Dictionary<string, CatalogItem> _characters = new(StringComparer.OrdinalIgnoreCase);
    private UiCatalogResponse? _catalog;
    private JsonObject? _exportPayload;
    private JsonObject? _diskPayloadSnapshot;
    private string? _diskEditorState;
    private string? _diskOperationBlockReason;
    private bool _isBusy;
    private bool _lastLightTheme;
    private bool _lastHighContrast;
    private string _serverRoot = string.Empty;
    private WorldItem? _selectedWorld;
    private UserItem? _selectedUser;
    private PalViewModel? _selectedPal;
    private string _palSearchText = string.Empty;
    private string _locationFilter = "すべて";
    private string _statusText = "バックエンドを準備しています。";
    private string _busyText = string.Empty;
    private string _busyElapsedText = string.Empty;
    private string _diffText = "まだ保存前の事前検証を実行していません。";
    private string _logText = string.Empty;
    private string _versionText = "画面 2.3.3";
    private int _pageIndex;
    private int _pageSize = MinimumPageSize;
    private int _selectedTabIndex;
    private bool _palPageSizeUpdateQueued;
    private Stopwatch? _busyStopwatch;

    public MainWindow()
    {
        InitializeComponent();
        try
        {
            _backend = new PythonCliClient();
            DirectoryInfo repository = new(_backend.RepositoryRoot);
            string candidate = repository.Parent?.FullName ?? string.Empty;
            if (Directory.Exists(Path.Combine(candidate, "Pal", "Saved", "SaveGames")))
            {
                _serverRoot = candidate;
            }
        }
        catch (Exception exception)
        {
            _backend = null!;
            _statusText = exception.Message;
            _logText = exception.ToString();
        }

        DataContext = this;
        _lastLightTheme = ThemeManager.IsLightTheme();
        _lastHighContrast = ThemeManager.IsHighContrast();
        _themeTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2) };
        _themeTimer.Tick += (_, _) => RefreshTheme();
        _busyElapsedTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(100) };
        _busyElapsedTimer.Tick += (_, _) => UpdateBusyElapsedText();
    }

    public event PropertyChangedEventHandler? PropertyChanged;

    public ObservableCollection<WorldItem> Worlds { get; } = new();
    public ObservableCollection<UserItem> Users { get; } = new();
    public ObservableCollection<PalViewModel> VisiblePals { get; } = new();

    public string ServerRoot
    {
        get => _serverRoot;
        set => Set(ref _serverRoot, value);
    }

    public WorldItem? SelectedWorld
    {
        get => _selectedWorld;
        set
        {
            if (!Set(ref _selectedWorld, value))
            {
                return;
            }
            Users.Clear();
            SelectedUser = null;
            ClearPals();
            if (value is not null)
            {
                StatusText = $"ワールドを選択しました: {value.DisplayLabel}";
            }
        }
    }

    public UserItem? SelectedUser
    {
        get => _selectedUser;
        set
        {
            if (!Set(ref _selectedUser, value))
            {
                return;
            }
            ClearPals();
            if (value is not null)
            {
                StatusText = $"ユーザーを選択しました: {value}";
            }
        }
    }

    public PalViewModel? SelectedPal
    {
        get => _selectedPal;
        private set
        {
            if (ReferenceEquals(_selectedPal, value))
            {
                return;
            }
            if (_selectedPal is not null)
            {
                _selectedPal.PropertyChanged -= SelectedPal_PropertyChanged;
                _selectedPal.IsSelected = false;
            }
            _selectedPal = value;
            if (_selectedPal is not null)
            {
                _selectedPal.IsSelected = true;
                _selectedPal.PropertyChanged += SelectedPal_PropertyChanged;
            }
            Raise();
            Raise(nameof(HasSelectedPal));
            Raise(nameof(CanConvertSelectedPalToAlpha));
        }
    }

    public string PalSearchText
    {
        get => _palSearchText;
        set => Set(ref _palSearchText, value);
    }

    public string StatusText
    {
        get => _statusText;
        private set => Set(ref _statusText, value);
    }

    public string BusyText
    {
        get => _busyText;
        private set => Set(ref _busyText, value);
    }

    public string BusyElapsedText
    {
        get => _busyElapsedText;
        private set => Set(ref _busyElapsedText, value);
    }

    public string DiffText
    {
        get => _diffText;
        private set => Set(ref _diffText, value);
    }

    public string LogText
    {
        get => _logText;
        private set => Set(ref _logText, value);
    }

    public string VersionText
    {
        get => _versionText;
        private set => Set(ref _versionText, value);
    }

    public bool IsBusy
    {
        get => _isBusy;
        private set
        {
            if (Set(ref _isBusy, value))
            {
                Raise(nameof(CanInteract));
            }
        }
    }

    public bool CanInteract => !IsBusy && _backend is not null;
    public bool IsBusyAnimationEnabled =>
        !App.IsLayoutSmokeTest && SystemParameters.ClientAreaAnimation;
    public bool HasSelectedPal => SelectedPal is not null;
    public bool HasLoadedPals => _exportPayload is not null && _allPals.Count > 0;
    public bool CanConvertSelectedPalToAlpha
    {
        get
        {
            if (SelectedPal is not { CanChangeCharacter: true } pal ||
                !TryResolveAlphaVariant(_catalog, pal.CharacterId, out CatalogItem alphaCharacter))
            {
                return false;
            }

            bool isAlreadyAlpha =
                string.Equals(pal.CharacterId, alphaCharacter.Id, StringComparison.OrdinalIgnoreCase) &&
                !pal.IsRarePal;
            if (isAlreadyAlpha)
            {
                return false;
            }

            // A lucky Pal uses the same BOSS_ form identifier.  Converting it
            // to an Alpha Pal must clear IsRarePal, so a read-only rare flag
            // makes the operation unavailable rather than creating ambiguity.
            return !pal.IsRarePal || pal.CanEditRarePal;
        }
    }
    public bool CanGoPrevious => _pageIndex > 0;
    public bool CanGoNext => _pageIndex + 1 < PageCount;
    public string PalPageText => _filteredPals.Count == 0
        ? "0 / 0 ページ"
        : $"{_pageIndex + 1} / {PageCount} ページ（{_pageSize}体）";
    public string PalCountText => $"表示 {_filteredPals.Count:N0}体 / 全 {_allPals.Count:N0}体";
    public decimal LevelMaximum => GetCatalogNumericLimit("level", 80);
    public decimal ExpMaximum => GetCatalogNumericLimit("exp", 144_829_235);
    public decimal HpMaximum => GetCatalogNumericLimit("hp_storage", 9_223_372_036_854_775);
    public decimal IvMaximum => GetCatalogNumericLimit("iv", 100);
    public decimal CondensationMaximum => GetCatalogNumericLimit("condensation", 5);
    public decimal FriendshipMaximum => GetCatalogNumericLimit("friendship", 250_000);
    public decimal SoulMaximum => GetCatalogNumericLimit("soul", 20);
    public decimal FavoriteMaximum => 3;

    public int SelectedTabIndex
    {
        get => _selectedTabIndex;
        set => Set(ref _selectedTabIndex, value);
    }

    internal int CurrentPalPageSize => _pageSize;
    private int PageCount => Math.Max(1, (int)Math.Ceiling(_filteredPals.Count / (double)_pageSize));
    private string? CurrentLevelPath => SelectedWorld?.LevelPath;
    private string? CurrentUid => SelectedUser?.Uid;

    private async void Window_Loaded(object sender, RoutedEventArgs e)
    {
        ThemeManager.Apply(this, _lastLightTheme);
        QueuePalPageSizeUpdate();
        if (App.IsLayoutSmokeTest)
        {
            return;
        }
        _themeTimer.Start();
        if (_backend is null)
        {
            MessageBox.Show(this, StatusText, "バックエンドが見つかりません", MessageBoxButton.OK, MessageBoxImage.Error);
            return;
        }
        await RunBusyAsync("ゲームデータとワールド情報を読み込んでいます…", async () =>
        {
            Task catalogTask = LoadCatalogCoreAsync();
            Task worldsTask = Directory.Exists(ServerRoot)
                ? RefreshWorldsCoreAsync()
                : Task.CompletedTask;
            await Task.WhenAll(catalogTask, worldsTask);
        });
    }

    internal void LoadLayoutSmokeData(
        IReadOnlyList<PalViewModel> pals,
        UiCatalogResponse? catalog = null)
    {
        if (catalog is not null)
        {
            _catalog = catalog;
            _characters = catalog.Characters
                .GroupBy(item => item.Id, StringComparer.OrdinalIgnoreCase)
                .ToDictionary(group => group.Key, group => group.First(), StringComparer.OrdinalIgnoreCase);
        }
        Worlds.Clear();
        Worlds.Add(new WorldItem
        {
            WorldId = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            WorldName = "日本語テストワールド",
            DisplayLabel = "日本語テストワールド [AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA]",
            SaveFolder = @"C:\PalServer\Pal\Saved\SaveGames\0\AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            LevelPath = @"C:\PalServer\Pal\Saved\SaveGames\0\AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\Level.sav",
            PlayerFileCount = 3,
        });
        SelectedWorld = Worlds[0];
        Users.Clear();
        Users.Add(new UserItem
        {
            Uid = "11111111000000000000000000000000",
            Name = "サンプルユーザーA",
            Level = 80,
            GuildName = "無名のギルド",
            DisplayLabel = "サンプルユーザーA (レベル 80) - 無名のギルド - 11111111000000000000000000000000",
        });
        Users.Add(new UserItem
        {
            Uid = "22222222000000000000000000000000",
            Name = "日本語ユーザー",
            Level = 77,
            GuildName = "テストギルド",
            DisplayLabel = "日本語ユーザー (レベル 77) - テストギルド - 22222222000000000000000000000000",
        });
        Users.Add(new UserItem
        {
            Uid = "33333333000000000000000000000000",
            Name = "サンプルユーザーB",
            Level = 2,
            GuildName = "無名のギルド",
            DisplayLabel = "サンプルユーザーB (レベル 2) - 無名のギルド - 33333333000000000000000000000000",
        });
        SelectedUser = Users[0];
        _allPals.Clear();
        _allPals.AddRange(pals);
        _filteredPals = pals.ToList();
        _pageIndex = 0;
        RefreshPalPage();
        QueuePalPageSizeUpdate();
        SelectedPal = pals.FirstOrDefault();
        StatusText = "描画検証: 日本語の長い状態メッセージ、ライト／ダークテーマ、全タブとページングを確認中です。";
        DiffText = "レベル: 1 → 80\n覚醒: いいえ → はい\n習得済み技: 安全な監査済み技だけを追加";
        LogText = "WPF実起動成功\n読み取り専用バインド検証\n文字欠け・透明化・はみ出し検証";
    }

    internal void SetLayoutSmokeBusyState(string message)
    {
        if (!App.IsLayoutSmokeTest)
        {
            throw new InvalidOperationException("描画検証時だけ使用できます。");
        }
        BusyText = message;
        BusyElapsedText = "経過 12.3 秒";
        IsBusy = true;
    }

    internal void ClearLayoutSmokeBusyState()
    {
        BusyText = string.Empty;
        BusyElapsedText = string.Empty;
        IsBusy = false;
    }

    private void Window_Closed(object? sender, EventArgs e)
    {
        _themeTimer.Stop();
        _busyElapsedTimer.Stop();
    }

    private void Window_SizeChanged(object sender, SizeChangedEventArgs e)
    {
        QueuePalPageSizeUpdate();
    }

    private void QueuePalPageSizeUpdate()
    {
        if (!IsLoaded || _palPageSizeUpdateQueued)
        {
            return;
        }

        _palPageSizeUpdateQueued = true;
        _ = Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(() =>
        {
            _palPageSizeUpdateQueued = false;
            UpdatePalPageSize();
        }));
    }

    private void UpdatePalPageSize()
    {
        if (PalList.ActualHeight <= 0 || !double.IsFinite(PalList.ActualHeight))
        {
            return;
        }

        int nextPageSize = Math.Clamp(
            (int)Math.Floor((PalList.ActualHeight + PalRowSpacing) / (PalRowHeight + PalRowSpacing)),
            MinimumPageSize,
            MaximumPageSize);
        if (nextPageSize == _pageSize)
        {
            return;
        }

        int firstVisibleIndex = _pageIndex * _pageSize;
        _pageSize = nextPageSize;
        _pageIndex = firstVisibleIndex / _pageSize;
        RefreshPalPage();
    }

    private void SelectedPal_PropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName is nameof(PalViewModel.CharacterId) or nameof(PalViewModel.IsRarePal))
        {
            Raise(nameof(CanConvertSelectedPalToAlpha));
        }
    }

    private void RefreshTheme()
    {
        bool light = ThemeManager.IsLightTheme();
        bool highContrast = ThemeManager.IsHighContrast();
        if (light != _lastLightTheme || highContrast != _lastHighContrast)
        {
            _lastLightTheme = light;
            _lastHighContrast = highContrast;
            ThemeManager.Apply(this, light);
            AppendLog(
                highContrast
                    ? "Windowsのハイコントラスト配色へ切り替えました。"
                    : light
                        ? "Windowsの明るい配色へ切り替えました。"
                        : "Windowsの暗い配色へ切り替えました。");
        }
    }

    private async Task LoadCatalogCoreAsync()
    {
        _catalog = await _backend.RunJsonAsync<UiCatalogResponse>(
            new[] { "ui-catalog", "--compact" },
            SerializerOptions);
        foreach (CatalogItem item in _catalog.Characters)
        {
            item.IconPath = _backend.ResolveIconPath(item.IconName);
        }
        foreach (CatalogItem item in _catalog.SelectableCharacters)
        {
            item.IconPath = _backend.ResolveIconPath(item.IconName);
        }
        _characters = _catalog.Characters
            .GroupBy(item => item.Id, StringComparer.OrdinalIgnoreCase)
            .ToDictionary(group => group.Key, group => group.First(), StringComparer.OrdinalIgnoreCase);
        Raise(nameof(CanConvertSelectedPalToAlpha));
        VersionText = $"画面 2.3.3 / 処理部 {_catalog.ToolVersion} / {_catalog.CatalogId}";
        foreach (string propertyName in new[]
        {
            nameof(LevelMaximum), nameof(ExpMaximum), nameof(HpMaximum),
            nameof(IvMaximum), nameof(CondensationMaximum),
            nameof(FriendshipMaximum), nameof(SoulMaximum),
        })
        {
            Raise(propertyName);
        }
        StatusText =
            $"カタログ読込完了: 既存表示ID {_catalog.Characters.Count:N0}件、" +
            $"捕獲可能な変更候補 {_catalog.SelectableCharacters.Count:N0}件、" +
            $"CharacterID別技対応 {_catalog.CharacterSkillSets.Count:N0}件、" +
            $"パッシブ {_catalog.Passives.Count:N0}件、技 {_catalog.ActiveSkills.Count:N0}件";
        AppendLog(StatusText);
    }

    private async void BrowseRoot_Click(object sender, RoutedEventArgs e)
    {
        OpenFolderDialog dialog = new()
        {
            Title = "PalServerフォルダーを選択",
            InitialDirectory = Directory.Exists(ServerRoot) ? ServerRoot : null,
        };
        if (dialog.ShowDialog(this) == true)
        {
            ServerRoot = dialog.FolderName;
            await RunBusyAsync("ワールドを検索しています…", RefreshWorldsCoreAsync);
        }
    }

    private async void RefreshWorlds_Click(object sender, RoutedEventArgs e)
    {
        await RunBusyAsync("ワールドを検索しています…", RefreshWorldsCoreAsync);
    }

    private async Task RefreshWorldsCoreAsync()
    {
        if (!Directory.Exists(ServerRoot))
        {
            throw new DirectoryNotFoundException("有効なPalServerフォルダーを指定してください。");
        }
        JsonObject response = await _backend.RunJsonAsync(new[] { "list-worlds", "--server-root", ServerRoot });
        List<WorldItem> worlds = JsonSerializer.Deserialize<List<WorldItem>>(
            response["worlds"]?.ToJsonString() ?? "[]", SerializerOptions) ?? new();
        Worlds.Clear();
        foreach (WorldItem world in worlds)
        {
            Worlds.Add(world);
        }
        SelectedWorld = Worlds.FirstOrDefault();
        StatusText = worlds.Count == 0 ? "有効なワールドは見つかりませんでした。" : $"ワールドを{worlds.Count}件検出しました。";
        AppendLog(StatusText);
    }

    private async void LoadUsers_Click(object sender, RoutedEventArgs e)
    {
        await RunBusyAsync("ユーザー情報を読み込んでいます。安全バックアップも作成します…", LoadUsersCoreAsync);
    }

    private async Task LoadUsersCoreAsync()
    {
        string levelPath = RequireLevelPath();
        JsonObject response = await _backend.RunJsonAsync(new[] { "list-users", "--save", levelPath });
        List<UserItem> users = JsonSerializer.Deserialize<List<UserItem>>(
            response["users"]?.ToJsonString() ?? "[]", SerializerOptions) ?? new();
        Users.Clear();
        foreach (UserItem user in users)
        {
            Users.Add(user);
        }
        SelectedUser = Users.FirstOrDefault();
        string backup = response["opening_backup"]?.GetValue<string>() ?? "不明";
        StatusText = $"ユーザーを{users.Count}件検出しました。バックアップ: {backup}";
        AppendLog(StatusText);
    }

    private async void LoadPals_Click(object sender, RoutedEventArgs e)
    {
        await RunBusyAsync("所有パルを読み込んでいます…", () => LoadPalsCoreAsync(null));
    }

    private async Task LoadPalsCoreAsync(string? preferredInstanceId)
    {
        string levelPath = RequireLevelPath();
        string uid = RequireUid();
        string temporary = PythonCliClient.CreateTemporaryJsonPath("export");
        try
        {
            CliResult result = await _backend.RunAsync(new[]
            {
                "export-pals", "--save", levelPath, "--uid", uid, "--out", temporary,
                "--fast-read-only",
            });
            JsonObject payload = await Task.Run(() =>
                JsonNode.Parse(File.ReadAllText(temporary, Encoding.UTF8)) as JsonObject
                ?? throw new InvalidDataException("エクスポートJSONが不正です。"));
            LoadPayload(payload, preferredInstanceId);
            _diskOperationBlockReason = null;
            StatusText = $"{SelectedUser} の所有パルを{_allPals.Count:N0}体読み込みました。";
            AppendLog(result.CombinedOutput);
            AppendLog(StatusText);
        }
        finally
        {
            TryDelete(temporary);
        }
    }

    private void LoadPayload(
        JsonObject payload,
        string? preferredInstanceId,
        bool markAsDiskBaseline = true)
    {
        string payloadUid = payload["target_player_uid"]?.GetValue<string>() ?? string.Empty;
        string currentUid = CurrentUid ?? string.Empty;
        if (currentUid.Length > 0 && !UidEquals(payloadUid, currentUid))
        {
            throw new InvalidDataException("JSONの対象UIDが現在選択中のユーザーと一致しません。");
        }
        _exportPayload = payload;
        if (markAsDiskBaseline)
        {
            _diskPayloadSnapshot = (JsonObject)payload.DeepClone();
        }
        _allPals.Clear();
        if (payload["pals"] is JsonArray pals)
        {
            foreach (JsonObject palNode in pals.OfType<JsonObject>())
            {
                _allPals.Add(PalViewModel.FromJson(palNode, _characters, _backend.ResolveIconPath));
            }
        }
        PalViewModel? preferredPal = _allPals.FirstOrDefault(item =>
            string.Equals(item.InstanceId, preferredInstanceId, StringComparison.OrdinalIgnoreCase));
        if (preferredPal is not null)
        {
            // A save can change the name/species used by the active search,
            // and duplication always creates a PalBox entry.  Clear filters so
            // the explicitly restored selection is also visible in the list.
            PalSearchText = string.Empty;
            _locationFilter = "すべて";
            LocationFilterComboBox.SelectedIndex = 0;
        }
        _pageIndex = 0;
        RefreshPalPage();
        SelectedPal = preferredPal ?? _filteredPals.FirstOrDefault() ?? _allPals.FirstOrDefault();
        if (SelectedPal is not null)
        {
            int selectedIndex = _filteredPals.IndexOf(SelectedPal);
            if (selectedIndex >= 0)
            {
                _pageIndex = selectedIndex / _pageSize;
                RefreshPalPage();
            }
        }
        if (markAsDiskBaseline)
        {
            _diskEditorState = CaptureEditorState();
        }
        Raise(nameof(HasLoadedPals));
    }

    private void Filter_TextChanged(object sender, TextChangedEventArgs e)
    {
        _pageIndex = 0;
        RefreshPalPage();
        SelectFirstVisiblePal();
    }

    private void LocationFilter_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (sender is ComboBox { SelectedItem: ComboBoxItem item })
        {
            _locationFilter = item.Content?.ToString() ?? "すべて";
            _pageIndex = 0;
            RefreshPalPage();
            SelectFirstVisiblePal();
        }
    }

    private void RefreshPalPage()
    {
        string query = PalSearchText.Trim();
        _filteredPals = _allPals.Where(pal =>
            (query.Length == 0 ||
             pal.DisplayName.Contains(query, StringComparison.CurrentCultureIgnoreCase) ||
             pal.CharacterId.Contains(query, StringComparison.OrdinalIgnoreCase) ||
             pal.InstanceId.Contains(query, StringComparison.OrdinalIgnoreCase)) &&
            (_locationFilter == "すべて" || pal.LocationDisplay == _locationFilter ||
             (_locationFilter == "その他" && pal.LocationDisplay is not ("手持ち" or "パルボックス" or "拠点配置"))))
            .ToList();
        _pageIndex = Math.Clamp(_pageIndex, 0, PageCount - 1);
        VisiblePals.Clear();
        foreach (PalViewModel pal in _filteredPals.Skip(_pageIndex * _pageSize).Take(_pageSize))
        {
            VisiblePals.Add(pal);
        }
        Raise(nameof(PalPageText));
        Raise(nameof(PalCountText));
        Raise(nameof(CanGoPrevious));
        Raise(nameof(CanGoNext));
    }

    private void PreviousPage_Click(object sender, RoutedEventArgs e)
    {
        if (CanGoPrevious)
        {
            _pageIndex--;
            RefreshPalPage();
            SelectFirstVisiblePal();
        }
    }

    private void NextPage_Click(object sender, RoutedEventArgs e)
    {
        if (CanGoNext)
        {
            _pageIndex++;
            RefreshPalPage();
            SelectFirstVisiblePal();
        }
    }

    private void SelectFirstVisiblePal()
    {
        SelectedPal = VisiblePals.FirstOrDefault();
    }

    private void PalRow_Click(object sender, RoutedEventArgs e)
    {
        if (sender is Button { Tag: PalViewModel pal })
        {
            SelectedPal = pal;
        }
    }

    private void OpenPalPicker_Click(object sender, RoutedEventArgs e)
    {
        if (SelectedPal is null || _catalog is null)
        {
            return;
        }
        if (_catalog.SelectableCharacters.Count == 0)
        {
            MessageBox.Show(
                this,
                "捕獲可能な通常個体の監査済み一覧がカタログにありません。ボス・NPC・内部形態への誤変換を防ぐため、パルIDの変更を無効にしました。",
                "パルID候補を確認できません",
                MessageBoxButton.OK,
                MessageBoxImage.Warning);
            return;
        }
        List<CatalogItem> pickerItems = _catalog.SelectableCharacters.ToList();
        if (!pickerItems.Any(item => string.Equals(
                item.Id,
                SelectedPal.CharacterId,
                StringComparison.Ordinal)))
        {
            // An existing save may legitimately contain a boss/special form from
            // a newer build.  Show that one exact current ID so no-op confirmation
            // remains possible, but never expose the other non-capturable forms.
            CatalogItem? existingSpecial = pickerItems.FirstOrDefault(item =>
                string.Equals(item.Id, SelectedPal.CharacterId, StringComparison.OrdinalIgnoreCase))
                ?? _catalog.Characters.FirstOrDefault(item =>
                string.Equals(item.Id, SelectedPal.CharacterId, StringComparison.OrdinalIgnoreCase));
            pickerItems.RemoveAll(item =>
                string.Equals(item.Id, SelectedPal.CharacterId, StringComparison.OrdinalIgnoreCase));
            string displayName = existingSpecial?.Name ?? "不明な既存パルID";
            // Catalog casing is not authoritative for a concrete save (for
            // example BOSS_Anubis vs Boss_Anubis).  Clone presentation data
            // while retaining the exact current ID so confirming a no-op does
            // not rewrite bytes semantically.
            pickerItems.Insert(0, new CatalogItem
            {
                Id = SelectedPal.CharacterId,
                Name = displayName,
                DisplayLabel = $"{displayName}  [{SelectedPal.CharacterId}]（現在値）",
                Description = existingSpecial?.Description ?? "カタログ外の既存値を保持します。",
                Detail = existingSpecial?.Detail ?? string.Empty,
                IconName = existingSpecial?.IconName,
                IconPath = existingSpecial?.IconPath ?? _backend.ResolveIconPath(null),
            });
        }
        PalPickerWindow dialog = new(pickerItems, SelectedPal.CharacterId) { Owner = this };
        if (dialog.ShowDialog() == true && dialog.SelectedCharacter is CatalogItem item)
        {
            SelectedPal.ChangeCharacter(item);
            RefreshPalPage();
            StatusText = $"パルIDを{item.Id}へ変更しました。保存前に事前検証されます。";
            AppendLog(StatusText);
        }
    }

    private void ConvertToAlphaPal_Click(object sender, RoutedEventArgs e)
    {
        if (SelectedPal is null)
        {
            return;
        }

        try
        {
            if (!TryResolveAlphaVariant(_catalog, SelectedPal.CharacterId, out CatalogItem alphaCharacter))
            {
                throw new InvalidOperationException(
                    "このパルに対応する監査済みアルファ個体IDが見つかりません。特殊ボス・レイド・人型は変換できません。");
            }
            if (!CanConvertSelectedPalToAlpha)
            {
                throw new InvalidOperationException(
                    SelectedPal.IsRarePal && !SelectedPal.CanEditRarePal
                        ? "ラッキー状態を解除できないため、アルファパル化できません。"
                        : "このパルはすでにアルファ個体です。");
            }

            bool wasRare = SelectedPal.IsRarePal;
            string displayName = SelectedPal.DisplayName;
            SelectedPal.ChangeCharacter(alphaCharacter);
            if (wasRare)
            {
                SelectedPal.IsRarePal = false;
            }
            RefreshPalPage();
            Raise(nameof(CanConvertSelectedPalToAlpha));
            StatusText = wasRare
                ? $"{displayName} のラッキー状態を解除し、アルファパル化しました。差分確認して保存してください。"
                : $"{displayName} をアルファパル化しました。差分確認して保存してください。";
            AppendLog(StatusText + $" CharacterID: {alphaCharacter.Id}");
        }
        catch (InvalidOperationException exception)
        {
            MessageBox.Show(
                this,
                exception.Message,
                "アルファパル化できません",
                MessageBoxButton.OK,
                MessageBoxImage.Information);
        }
    }

    private async void ApplyBaseOptimization_Click(object sender, RoutedEventArgs e)
    {
        await ApplyPassiveOptimizationAsync(
            "base",
            "拠点用最適化",
            "拠点用",
            "超絶技巧・希少・職人気質・まじめ",
            "作業+165% / 攻撃+15%",
            BaseOptimizationPassiveIds);
    }

    private async void ApplyFarmOptimization_Click(object sender, RoutedEventArgs e)
    {
        await ApplyPassiveOptimizationAsync(
            "farm",
            "牧場最適化",
            "牧場",
            "ワーカーホリック・ダイエットマスター・ポジティブ思考・小食",
            "SAN減少-25% / 満腹度減少-25%",
            FarmOptimizationPassiveIds);
    }

    private async void ApplyMovementOptimization_Click(object sender, RoutedEventArgs e)
    {
        await ApplyPassiveOptimizationAsync(
            "movement",
            "移動最適化",
            "移動",
            "伝説・神速・走るのが得意・すばしこい",
            "移動+80% / 攻撃+20% / 防御+20%",
            MovementOptimizationPassiveIds);
    }

    private async void ApplyCombatOptimization_Click(object sender, RoutedEventArgs e)
    {
        await ApplyPassiveOptimizationAsync(
            "combat",
            "戦闘最適化",
            "戦闘",
            "鬼神・脳筋・冷静沈着・属性強化",
            "攻撃+70% / 防御+5% / CT-30%（属性強化分を除く）",
            CombatOptimizationCorePassiveIds);
    }

    private async Task ApplyPassiveOptimizationAsync(
        string profile,
        string actionName,
        string profileName,
        string passiveNames,
        string fallbackEffectSummary,
        IReadOnlyList<string> requestedPassiveIds)
    {
        if (SelectedPal is null)
        {
            return;
        }

        try
        {
            if (!TryResolveOptimizationPassives(
                    _catalog,
                    requestedPassiveIds,
                    out IReadOnlyList<string> passiveIds))
            {
                throw new InvalidOperationException(
                    $"{actionName}に必要な監査済みパッシブがカタログにありません。ゲームデータを更新してから再度読み込んでください。");
            }
            if (!SelectedPal.CanEditPassiveSkills)
            {
                throw new InvalidOperationException("このパルのパッシブスキルは変更できません。");
            }
            IReadOnlyList<string> protectedPassiveIds = FindProtectedPassiveSkillIds(
                _catalog,
                SelectedPal.PassiveSkillIds);
            if (protectedPassiveIds.Count > 0)
            {
                MessageBoxResult result = MessageBox.Show(
                    this,
                    "このパルには通常の選択画面に表示されないパッシブがあります。\n\n" +
                    string.Join("\n", protectedPassiveIds) +
                    $"\n\n続行すると、これらも含めて{profileName}の4種へ置き換えます。続行しますか？",
                    "保護対象のパッシブを置き換えます",
                    MessageBoxButton.YesNo,
                    MessageBoxImage.Warning,
                    MessageBoxResult.No);
                if (result != MessageBoxResult.Yes)
                {
                    StatusText = $"{actionName}を取り消しました。パッシブは変更していません。";
                    AppendLog(StatusText);
                    return;
                }
            }

            string instanceId = SelectedPal.InstanceId;
            await RunBusyAsync($"{actionName}を計算し、安全性を事前検証しています…", async () =>
            {
                string? input = null;
                string? output = null;
                try
                {
                    input = await WriteCurrentPayloadAsync($"{profile}-optimize-input");
                    output = PythonCliClient.CreateTemporaryJsonPath($"{profile}-optimize-output");
                    JsonObject response = await _backend.RunJsonAsync(new[]
                    {
                        "optimize-passives-json", "--profile", profile,
                        "--in", input, "--out", output, "--instance-id", instanceId,
                    });
                    JsonObject optimized = JsonNode.Parse(
                            await File.ReadAllTextAsync(output, Encoding.UTF8)) as JsonObject
                        ?? throw new InvalidDataException($"{actionName}の出力JSONが不正です。");
                    JsonObject summary = response["summary"] as JsonObject ?? response;
                    IReadOnlyList<string> optimizedPassiveIds = ValidateOptimizedPassiveResult(
                        optimized,
                        summary,
                        instanceId,
                        profile,
                        passiveIds,
                        actionName);

                    // The backend result is not allowed to replace any view model
                    // until this one Pal passes the same importer used for saving.
                    await ValidateSinglePalPayloadAsync(
                        optimized,
                        instanceId,
                        $"{actionName}の事前検証",
                        $"{profile}-optimize-validation-input");

                    LoadPayload(optimized, instanceId, markAsDiskBaseline: false);
                    JsonObject? derivedStats = summary["derived_stats"] as JsonObject
                        ?? response["derived_stats"] as JsonObject;
                    SelectedPal?.ApplyDerivedStats(derivedStats);
                    SelectedTabIndex = 1;
                    string resultSummary = FormatPassiveOptimizationSummary(
                        profileName,
                        passiveNames,
                        fallbackEffectSummary,
                        optimizedPassiveIds,
                        summary);
                    StatusText = $"{SelectedPal?.DisplayName ?? instanceId} の{resultSummary}。差分確認して保存してください。";
                    AppendLog(StatusText);
                    AppendLog(response.ToJsonString(SerializerOptions));
                }
                finally
                {
                    TryDelete(input);
                    TryDelete(output);
                }
            });
        }
        catch (InvalidOperationException exception)
        {
            MessageBox.Show(
                this,
                exception.Message,
                $"{actionName}できません",
                MessageBoxButton.OK,
                MessageBoxImage.Information);
        }
    }

    internal static bool TryResolveBaseOptimizationPassives(
        UiCatalogResponse? catalog,
        out IReadOnlyList<string> passiveIds)
    {
        return TryResolveOptimizationPassives(catalog, BaseOptimizationPassiveIds, out passiveIds);
    }

    internal static bool TryResolveFarmOptimizationPassives(
        UiCatalogResponse? catalog,
        out IReadOnlyList<string> passiveIds)
    {
        return TryResolveOptimizationPassives(catalog, FarmOptimizationPassiveIds, out passiveIds);
    }

    internal static bool TryResolveMovementOptimizationPassives(
        UiCatalogResponse? catalog,
        out IReadOnlyList<string> passiveIds)
    {
        return TryResolveOptimizationPassives(catalog, MovementOptimizationPassiveIds, out passiveIds);
    }

    internal static bool TryResolveCombatOptimizationCorePassives(
        UiCatalogResponse? catalog,
        out IReadOnlyList<string> passiveIds)
    {
        return TryResolveOptimizationPassives(catalog, CombatOptimizationCorePassiveIds, out passiveIds);
    }

    private static bool TryResolveOptimizationPassives(
        UiCatalogResponse? catalog,
        IReadOnlyList<string> requestedPassiveIds,
        out IReadOnlyList<string> passiveIds)
    {
        passiveIds = Array.Empty<string>();
        if (catalog is null ||
            requestedPassiveIds.Count is < 1 or > 4 ||
            requestedPassiveIds.Any(string.IsNullOrWhiteSpace) ||
            requestedPassiveIds.Distinct(StringComparer.OrdinalIgnoreCase).Count() != requestedPassiveIds.Count)
        {
            return false;
        }

        foreach (string expectedId in requestedPassiveIds)
        {
            bool isAvailable = catalog.Passives.Any(item =>
                string.Equals(item.Id, expectedId, StringComparison.OrdinalIgnoreCase) &&
                item.Selectable is true);
            if (!isAvailable)
            {
                return false;
            }
        }

        passiveIds = requestedPassiveIds;
        return true;
    }

    private static IReadOnlyList<string> ValidateOptimizedPassiveResult(
        JsonObject optimizedPayload,
        JsonObject summary,
        string instanceId,
        string profile,
        IReadOnlyList<string> requiredPassiveIds,
        string actionName)
    {
        string summaryInstanceId = summary["instance_id"]?.GetValue<string>() ?? string.Empty;
        string summaryProfile = summary["profile"]?.GetValue<string>() ?? string.Empty;
        if (!string.Equals(summaryInstanceId, instanceId, StringComparison.OrdinalIgnoreCase) ||
            !string.Equals(summaryProfile, profile, StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidDataException(
                $"{actionName}の応答が対象パルまたはプロファイルと一致しません。");
        }

        JsonObject selectedPayload = CreateSinglePalValidationPayload(optimizedPayload, instanceId);
        JsonObject optimizedPal = selectedPayload["pals"]?[0] as JsonObject
            ?? throw new InvalidDataException($"{actionName}の出力に対象パルがありません。");
        IReadOnlyList<string> outputPassiveIds = ReadStringArray(
            optimizedPal,
            "passive_skills");
        IReadOnlyList<string> summaryPassiveIds = ReadStringArray(summary, "passive_ids");
        bool hasFourDistinctPassives =
            outputPassiveIds.Count == 4 &&
            outputPassiveIds.Distinct(StringComparer.OrdinalIgnoreCase).Count() == 4;
        if (!hasFourDistinctPassives ||
            !outputPassiveIds.SequenceEqual(summaryPassiveIds, StringComparer.OrdinalIgnoreCase))
        {
            throw new InvalidDataException(
                $"{actionName}の出力JSONと要約でパッシブ4枠が一致しません。");
        }

        bool requiredPassivesMatch = requiredPassiveIds.Count == 4
            ? outputPassiveIds.SequenceEqual(requiredPassiveIds, StringComparer.OrdinalIgnoreCase)
            : outputPassiveIds.Take(requiredPassiveIds.Count).SequenceEqual(
                requiredPassiveIds,
                StringComparer.OrdinalIgnoreCase);
        if (!requiredPassivesMatch)
        {
            throw new InvalidDataException(
                $"{actionName}の出力に指定された基本パッシブが指定順で含まれていません。");
        }
        return outputPassiveIds;
    }

    private static string FormatPassiveOptimizationSummary(
        string profileName,
        string fallbackPassiveNames,
        string fallbackEffectSummary,
        IReadOnlyList<string> passiveIds,
        JsonObject summary)
    {
        IReadOnlyList<string> passiveNames = ReadStringArray(summary, "passive_names");
        string selectedPassives = passiveNames.Count == 4
            ? string.Join("・", passiveNames)
            : fallbackPassiveNames;
        string effectSummary = FormatEffectTotals(summary["effect_totals"] as JsonObject);
        if (effectSummary.Length == 0)
        {
            effectSummary = fallbackEffectSummary;
        }

        List<string> details = new()
        {
            $"{profileName}最適化4種（{selectedPassives}）をメモリ上へ反映しました",
            $"効果合計: {effectSummary}",
        };
        if (string.Equals(summary["profile"]?.GetValue<string>(), "combat", StringComparison.OrdinalIgnoreCase))
        {
            string attributeName = passiveNames.Count == 4 ? passiveNames[3] : passiveIds[3];
            IReadOnlyList<string> detectedElements = ReadStringArray(summary, "detected_elements");
            string elementText = detectedElements.Count == 0
                ? "判定属性なし"
                : $"判定属性: {string.Join("・", detectedElements.Select(ElementLabel))}";
            details.Add($"属性強化: {attributeName}（{elementText}）");
        }

        bool hpAdjusted = summary["hp_adjusted"]?.GetValue<bool>() == true;
        string? hpBefore = FormatJsonNumber(summary["hp_before"]);
        string? hpAfter = FormatJsonNumber(summary["hp_after"]);
        string? derivedMaxHp = FormatJsonNumber(summary["derived_max_hp"]);
        if (hpBefore is not null || hpAfter is not null || derivedMaxHp is not null)
        {
            details.Add(
                hpAdjusted
                    ? $"HP調整: {hpBefore ?? "?"} → {hpAfter ?? "?"}（新しい最大HP {derivedMaxHp ?? "?"} へ下方調整）"
                    : $"HP調整なし: {hpBefore ?? "?"} → {hpAfter ?? "?"}（最大HP {derivedMaxHp ?? "?"}）");
        }
        return string.Join(" / ", details);
    }

    private static string ElementLabel(string element)
    {
        return element switch
        {
            "Normal" => "無",
            "Fire" => "炎",
            "Water" => "水",
            "Electricity" => "雷",
            "Leaf" => "草",
            "Ice" => "氷",
            "Earth" => "地",
            "Dark" => "闇",
            "Dragon" => "竜",
            _ => element,
        };
    }

    private static string FormatEffectTotals(JsonObject? effectTotals)
    {
        if (effectTotals is null || effectTotals.Count == 0)
        {
            return string.Empty;
        }
        return string.Join(
            " / ",
            effectTotals.Select(pair =>
            {
                string effectName = pair.Key switch
                {
                    "CraftSpeed" => "作業速度",
                    "ShotAttack" => "攻撃",
                    "Defense" => "防御",
                    "MoveSpeed" => "移動速度",
                    "ActiveSkillCoolTime_Decrease" => "CT短縮",
                    "Sanity_Decrease" => "SAN減少速度",
                    "FullStomatch_Decrease" => "満腹度減少速度",
                    "ElementBoost_Normal" => "無属性攻撃",
                    "ElementBoost_Fire" => "炎属性攻撃",
                    "ElementBoost_Water" => "水属性攻撃",
                    "ElementBoost_Electricity" => "雷属性攻撃",
                    "ElementBoost_Leaf" => "草属性攻撃",
                    "ElementBoost_Ice" => "氷属性攻撃",
                    "ElementBoost_Earth" => "地属性攻撃",
                    "ElementBoost_Dark" => "闇属性攻撃",
                    "ElementBoost_Dragon" => "竜属性攻撃",
                    _ => pair.Key.Replace("ElementBoost_", "属性強化 ", StringComparison.Ordinal),
                };
                string value = FormatJsonNumber(pair.Value) ?? pair.Value?.ToJsonString() ?? "?";
                if (!value.StartsWith("-", StringComparison.Ordinal) && value != "0")
                {
                    value = "+" + value;
                }
                return $"{effectName}{value}%";
            }));
    }

    private static IReadOnlyList<string> ReadStringArray(JsonObject source, string propertyName)
    {
        return source[propertyName] is JsonArray values
            ? values
                .Select(value => value is JsonValue jsonValue &&
                                 jsonValue.TryGetValue(out string? text)
                    ? text
                    : string.Empty)
                .Where(value => !string.IsNullOrWhiteSpace(value))
                .ToArray()
            : Array.Empty<string>();
    }

    private static string? FormatJsonNumber(JsonNode? node)
    {
        if (node is not JsonValue value)
        {
            return null;
        }
        if (value.TryGetValue(out decimal decimalValue))
        {
            return decimalValue.ToString("0.###", CultureInfo.InvariantCulture);
        }
        if (value.TryGetValue(out double doubleValue))
        {
            return doubleValue.ToString("0.###", CultureInfo.InvariantCulture);
        }
        if (value.TryGetValue(out long longValue))
        {
            return longValue.ToString(CultureInfo.InvariantCulture);
        }
        return null;
    }

    internal static IReadOnlyList<string> FindProtectedPassiveSkillIds(
        UiCatalogResponse? catalog,
        IEnumerable<string>? passiveIds)
    {
        if (passiveIds is null)
        {
            return Array.Empty<string>();
        }

        return passiveIds
            .Where(id => !string.IsNullOrWhiteSpace(id))
            .Where(id => catalog is null || !catalog.Passives.Any(item =>
                string.Equals(item.Id, id, StringComparison.OrdinalIgnoreCase) &&
                item.Selectable is true))
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .ToArray();
    }

    internal static bool TryResolveAlphaVariant(
        UiCatalogResponse? catalog,
        string characterId,
        out CatalogItem alphaCharacter)
    {
        alphaCharacter = null!;
        if (catalog is null || string.IsNullOrWhiteSpace(characterId))
        {
            return false;
        }

        string currentId = characterId.Trim();
        bool currentUsesBossPrefix = currentId.StartsWith(
            AlphaCharacterPrefix,
            StringComparison.OrdinalIgnoreCase);
        string normalId = currentUsesBossPrefix
            ? currentId[AlphaCharacterPrefix.Length..]
            : currentId;
        if (normalId.Length == 0)
        {
            return false;
        }

        // The selectable roster is the safety boundary.  `characters` also
        // contains boss/raid/scenario forms required for display, but those
        // must never become generic conversion targets.
        CatalogItem? normalCharacter = catalog.SelectableCharacters.FirstOrDefault(item =>
            string.Equals(item.Id, normalId, StringComparison.OrdinalIgnoreCase));
        if (normalCharacter is null)
        {
            return false;
        }

        CatalogItem? candidate = catalog.Characters.FirstOrDefault(item =>
            string.Equals(
                item.Id,
                AlphaCharacterPrefix + normalCharacter.Id,
                StringComparison.OrdinalIgnoreCase));
        if (candidate is null)
        {
            return false;
        }

        // A pre-existing BOSS_ form must be this normal Pal's paired Alpha
        // form.  This prevents an unrelated special boss from being relabeled.
        if (currentUsesBossPrefix &&
            !string.Equals(currentId, candidate.Id, StringComparison.OrdinalIgnoreCase))
        {
            return false;
        }

        alphaCharacter = candidate;
        return true;
    }

    private void OpenPassiveSkillPicker_Click(object sender, RoutedEventArgs e)
    {
        OpenSkillPicker(SkillFieldKind.Passive);
    }

    private void OpenActiveSkillPicker_Click(object sender, RoutedEventArgs e)
    {
        OpenSkillPicker(SkillFieldKind.Active);
    }

    private void OpenMasteredSkillPicker_Click(object sender, RoutedEventArgs e)
    {
        OpenSkillPicker(SkillFieldKind.Mastered);
    }

    private void OpenSkillPicker(SkillFieldKind field)
    {
        if (SelectedPal is null || _catalog is null)
        {
            return;
        }
        int safeLimit = field switch
        {
            SkillFieldKind.Passive => 4,
            SkillFieldKind.Active => 3,
            SkillFieldKind.Mastered => GetCatalogLimit("mastered_skills", 512),
            _ => throw new ArgumentOutOfRangeException(nameof(field)),
        };
        SkillPickerWindow dialog = new(
            _catalog,
            SelectedPal.CharacterId,
            field,
            SelectedPal.GetSkillIds(field),
            safeLimit)
        {
            Owner = this,
        };
        if (dialog.ShowDialog() != true)
        {
            return;
        }
        SelectedPal.ReplaceSkillIds(field, dialog.SelectedSkillIds, safeLimit);
        string label = field switch
        {
            SkillFieldKind.Passive => "パッシブスキル",
            SkillFieldKind.Active => "装備中の技",
            SkillFieldKind.Mastered => "習得済み技",
            _ => "スキル",
        };
        StatusText = $"{label}の選択内容をメモリ上へ反映しました。保存前に差分と安全性を事前検証します。";
        AppendLog(StatusText);
    }

    private int GetCatalogLimit(string key, int fallback)
    {
        if (_catalog?.Limits.TryGetValue(key, out long raw) == true && raw > 0 && raw <= int.MaxValue)
        {
            return (int)raw;
        }
        return fallback;
    }

    private decimal GetCatalogNumericLimit(string key, decimal fallback)
    {
        if (_catalog?.Limits.TryGetValue(key, out long raw) == true && raw > 0)
        {
            return raw;
        }
        return fallback;
    }

    private async void Maximize_Click(object sender, RoutedEventArgs e)
    {
        if (SelectedPal is null)
        {
            return;
        }
        string instanceId = SelectedPal.InstanceId;
        await RunBusyAsync("安全な全習得（内部技除外）と最大強化を計算しています…", async () =>
        {
            string? input = null;
            string? output = null;
            try
            {
                input = await WriteCurrentPayloadAsync("maximize-input");
                output = PythonCliClient.CreateTemporaryJsonPath("maximize-output");
                JsonObject summary = await _backend.RunJsonAsync(new[]
                {
                    "maximize-json", "--in", input, "--out", output, "--instance-id", instanceId,
                });
                JsonObject maximized = JsonNode.Parse(await File.ReadAllTextAsync(output, Encoding.UTF8)) as JsonObject
                    ?? throw new InvalidDataException("最強化JSONが不正です。");

                await ValidateSinglePalPayloadAsync(
                    maximized,
                    instanceId,
                    "最強化の事前検証",
                    "maximize-validation-input");

                LoadPayload(maximized, instanceId, markAsDiskBaseline: false);
                SelectedPal?.ApplyDerivedStats(summary["derived_stats"] as JsonObject);
                SelectedTabIndex = 1;
                int learned = summary["learned_skill_count"]?.GetValue<int>() ?? 0;
                bool workSuitabilityMaximized =
                    summary["maximized_work_suitability"]?.GetValue<bool>() == true;
                int workSuitabilityCount =
                    summary["work_suitability_count"]?.GetValue<int>() ?? 0;
                if (workSuitabilityMaximized &&
                    (SelectedPal is null ||
                     workSuitabilityCount != WorkSuitabilityCatalog.All.Count ||
                     !SelectedPal.AllWorkSuitabilitiesMaxed))
                {
                    throw new InvalidDataException(
                        "最強化処理は全作業適性13種=10を返しましたが、画面モデルへ正しく反映できませんでした。");
                }
                if (workSuitabilityMaximized)
                {
                    // The completed 13-rank matrix is the most useful immediate
                    // visual confirmation for this operation.
                    SelectedTabIndex = 3;
                }
                string workStatus = workSuitabilityMaximized
                    ? $" / 全作業適性{workSuitabilityCount}種=10"
                    : "";
                StatusText =
                    $"最強化をメモリ上へ反映しました。安全な全習得: {learned}技（内部技除外）{workStatus}。";
                AppendLog(summary.ToJsonString(SerializerOptions));
            }
            finally
            {
                TryDelete(input);
                TryDelete(output);
            }
        });
    }

    private async void Duplicate_Click(object sender, RoutedEventArgs e)
    {
        if (SelectedPal is null)
        {
            return;
        }
        if (!CanDuplicateWithoutLosingEdits())
        {
            return;
        }

        int configuredMaximum = GetCatalogLimit("duplicate_count", 100);
        JsonObject? capacity = _exportPayload?["duplication_capacity"] as JsonObject;
        bool capacityAvailable = capacity?["available"]?.GetValue<bool>() == true;
        int effectiveMaximum = capacity?["effective_maximum"]?.GetValue<int>() ?? 0;
        int availableSlots = capacity?["available_slots"]?.GetValue<int>() ?? 0;
        if (!capacityAvailable || effectiveMaximum < 1)
        {
            string reason = capacity?["reason"]?.GetValue<string>() ??
                (availableSlots < 1
                    ? "対象ユーザーのパルボックスに空きがありません。"
                    : "パルボックスの空き数を安全に確認できませんでした。");
            MessageBox.Show(
                this,
                reason,
                "一括複製できる空きがありません",
                MessageBoxButton.OK,
                MessageBoxImage.Warning);
            return;
        }
        int maximumCount = Math.Min(configuredMaximum, effectiveMaximum);
        IReadOnlyList<string> sourcePassiveIds = SelectedPal.PassiveSkillIds.ToArray();
        string sourcePassiveText = sourcePassiveIds.Count == 0
            ? "なし"
            : string.Join(" / ", sourcePassiveIds);
        string sourceDescription =
            $"{SelectedPal.DisplayName} [{SelectedPal.CharacterId}]\n" +
            $"レベル: {SelectedPal.Level} / パッシブ: {sourcePassiveText}\n" +
            $"InstanceId: {SelectedPal.InstanceId}";
        DuplicateCountWindow countDialog = new(
            sourceDescription,
            maximumCount)
        {
            Owner = this,
        };
        if (countDialog.ShowDialog() != true)
        {
            StatusText = "パルの一括複製をキャンセルしました。";
            return;
        }
        int requestedCount = countDialog.DuplicateCount;
        string sourceId = SelectedPal.InstanceId;
        string sourceCharacterId = SelectedPal.CharacterId;
        string sourceLevel = SelectedPal.Level;
        await RunBusyAsync($"{requestedCount}体の一括複製を事前検証しています…", async () =>
        {
            List<string> dryRunArguments = new()
            {
                "duplicate-pal", "--save", RequireLevelPath(), "--uid", RequireUid(),
                "--instance-id", sourceId,
                "--count", requestedCount.ToString(CultureInfo.InvariantCulture),
                "--dry-run", "--json",
            };
            JsonObject dryRun = await _backend.RunJsonAsync(dryRunArguments);
            DiffText = FormatOperationResult(dryRun, $"パル一括複製（{requestedCount}体）の事前検証");
            SelectedTabIndex = 4;
            string sourceSha = dryRun["source_sha256"]?.GetValue<string>()
                ?? throw new InvalidDataException("事前検証結果にLevel.savのSHA-256がありません。");
            string playerSha = dryRun["player_sha256"]?.GetValue<string>()
                ?? throw new InvalidDataException("事前検証結果にプレイヤーセーブのSHA-256がありません。");
            string planSha = dryRun["duplicate_plan_sha256"]?.GetValue<string>()
                ?? throw new InvalidDataException("事前検証結果に一括複製計画のSHA-256がありません。");
            string sourceSnapshotSha = dryRun["source_snapshot_sha256"]?.GetValue<string>()
                ?? throw new InvalidDataException("事前検証結果に複製元スナップショットのSHA-256がありません。");
            if (dryRun["source_snapshot"] is not JsonObject diskSource)
            {
                throw new InvalidDataException("事前検証結果に複製元スナップショットがありません。");
            }
            string diskSourceId = diskSource["instance_id"]?.GetValue<string>() ?? string.Empty;
            string diskCharacterId = diskSource["character_id"]?.GetValue<string>() ?? string.Empty;
            string diskLevel = diskSource["level"]?.ToJsonString().Trim('"') ?? string.Empty;
            IReadOnlyList<string> diskPassives = diskSource["passive_skills"] is JsonArray diskPassiveArray
                ? diskPassiveArray
                    .Select(item => item?.GetValue<string>() ?? string.Empty)
                    .Where(item => item.Length > 0)
                    .ToArray()
                : Array.Empty<string>();
            if (!UidEquals(diskSourceId, sourceId) ||
                !string.Equals(diskCharacterId, sourceCharacterId, StringComparison.OrdinalIgnoreCase) ||
                !string.Equals(diskLevel, sourceLevel, StringComparison.Ordinal) ||
                !diskPassives.SequenceEqual(sourcePassiveIds, StringComparer.OrdinalIgnoreCase))
            {
                throw new InvalidOperationException(
                    "画面で確認した複製元と、Level.savから事前検証した複製元の" +
                    "パルID・レベル・パッシブが一致しません。所有パルを再読み込みして選び直してください。");
            }
            int plannedCount = dryRun["duplicate_count"]?.GetValue<int>() ?? 0;
            if (dryRun["duplicates"] is not JsonArray plannedArray ||
                plannedCount != requestedCount || plannedArray.Count != requestedCount)
            {
                throw new InvalidDataException(
                    $"事前検証結果の複製数が要求数と一致しません（要求{requestedCount}体 / 結果{plannedCount}体）。");
            }
            List<(string InstanceId, string ContainerId, int SlotIndex)> planned = new();
            foreach (JsonObject item in plannedArray.OfType<JsonObject>())
            {
                planned.Add((
                    item["new_instance_id"]?.GetValue<string>()
                        ?? throw new InvalidDataException("事前検証結果にコピー先インスタンスIDがありません。"),
                    item["target_container_id"]?.GetValue<string>()
                        ?? throw new InvalidDataException("事前検証結果にコピー先コンテナIDがありません。"),
                    item["slot_index"]?.GetValue<int>()
                        ?? throw new InvalidDataException("事前検証結果にコピー先スロットがありません。")));
            }
            if (planned.Count != requestedCount ||
                planned.Select(item => item.InstanceId).Distinct(StringComparer.OrdinalIgnoreCase).Count() != requestedCount)
            {
                throw new InvalidDataException("事前検証結果のコピー先IDが不足または重複しています。");
            }
            string slotSummary = string.Join(
                "、",
                planned.Take(8).Select(item => $"{item.SlotIndex}番"));
            if (planned.Count > 8)
            {
                slotSummary += $" ほか{planned.Count - 8}件";
            }
            MessageBoxResult answer = MessageBox.Show(
                this,
                $"安全性の事前検証に成功しました。\n\n" +
                $"複製元:\n{sourceDescription}\n\n" +
                $"複製数: {requestedCount}体\n配置先スロット: {slotSummary}\n\n" +
                "この内容を1回の処理でパルボックスへ保存しますか？",
                "パル一括複製の確認",
                MessageBoxButton.YesNo,
                MessageBoxImage.Warning,
                MessageBoxResult.No);
            if (answer != MessageBoxResult.Yes)
            {
                StatusText = "パルの一括複製をキャンセルしました。";
                return;
            }
            List<string> commitArguments = new()
            {
                "duplicate-pal", "--save", RequireLevelPath(), "--uid", RequireUid(),
                "--instance-id", sourceId,
                "--count", requestedCount.ToString(CultureInfo.InvariantCulture),
                "--yes", "--json",
                "--expected-source-sha256", sourceSha,
                "--expected-player-sha256", playerSha,
                "--expected-plan-sha256", planSha,
            };
            foreach (var item in planned)
            {
                commitArguments.Add("--new-instance-id");
                commitArguments.Add(item.InstanceId);
            }
            JsonObject committed = await _backend.RunJsonAsync(commitArguments);
            if (committed["applied"]?.GetValue<bool>() != true ||
                committed["status"]?.GetValue<string>() != "saved")
            {
                throw new InvalidOperationException("一括複製処理は保存済み状態を返しませんでした。");
            }
            _diskOperationBlockReason =
                "直前の一括複製結果をまだ再読込確認できていません。" +
                "もう一度複製せず、［所有パルを読込］を実行してください。";
            try
            {
                int committedCount = committed["duplicate_count"]?.GetValue<int>() ?? 0;
                string committedPlanSha = committed["duplicate_plan_sha256"]?.GetValue<string>()
                    ?? string.Empty;
                if (!string.Equals(planSha, committedPlanSha, StringComparison.OrdinalIgnoreCase))
                {
                    throw new InvalidOperationException("保存後の一括複製計画SHA-256が事前検証と一致しません。");
                }
                string committedSourceSnapshotSha =
                    committed["source_snapshot_sha256"]?.GetValue<string>() ?? string.Empty;
                if (!string.Equals(
                        sourceSnapshotSha,
                        committedSourceSnapshotSha,
                        StringComparison.OrdinalIgnoreCase))
                {
                    throw new InvalidOperationException(
                        "保存後の複製元スナップショットが事前検証と一致しません。");
                }
                if (committed["duplicates"] is not JsonArray committedArray ||
                    committedCount != requestedCount || committedArray.Count != requestedCount)
                {
                    throw new InvalidOperationException("保存後の複製数が事前検証結果と一致しません。");
                }
                List<JsonObject> committedItems = committedArray.OfType<JsonObject>().ToList();
                for (int index = 0; index < planned.Count; index++)
                {
                    JsonObject actual = committedItems[index];
                    string actualId = actual["new_instance_id"]?.GetValue<string>() ?? string.Empty;
                    string actualContainer = actual["target_container_id"]?.GetValue<string>() ?? string.Empty;
                    int actualSlot = actual["slot_index"]?.GetValue<int>() ?? -1;
                    if (!UidEquals(planned[index].InstanceId, actualId) ||
                        !UidEquals(planned[index].ContainerId, actualContainer) ||
                        planned[index].SlotIndex != actualSlot)
                    {
                        throw new InvalidOperationException(
                            $"事前検証と保存後の{index + 1}件目の複製計画が一致しません。");
                    }
                }
                AppendLog(FormatOperationResult(committed, $"パル一括複製完了（{requestedCount}体）"));
                await LoadPalsCoreAsync(planned[0].InstanceId);
                List<string> contentMismatches = new();
                foreach (var plannedItem in planned)
                {
                    PalViewModel? copied = _allPals.FirstOrDefault(pal =>
                        UidEquals(pal.InstanceId, plannedItem.InstanceId));
                    if (copied is null ||
                        !string.Equals(copied.CharacterId, sourceCharacterId, StringComparison.OrdinalIgnoreCase) ||
                        !string.Equals(copied.Level, sourceLevel, StringComparison.Ordinal) ||
                        !copied.PassiveSkillIds.SequenceEqual(
                            sourcePassiveIds,
                            StringComparer.OrdinalIgnoreCase))
                    {
                        contentMismatches.Add(plannedItem.InstanceId);
                    }
                }
                if (contentMismatches.Count > 0)
                {
                    throw new InvalidDataException(
                        "複製先のパルID・レベル・パッシブが、確認した複製元と一致しません: " +
                        string.Join(", ", contentMismatches.Take(5)));
                }
            }
            catch (Exception reloadException)
            {
                _diskOperationBlockReason =
                    "直前の一括複製を再読込して内容確認できませんでした。" +
                    "もう一度複製せず、［所有パルを読込］を実行してください。";
                string reloadMessage =
                    $"パル{requestedCount}体の複製とLevel.savへの保存は完了しましたが、" +
                    "画面一覧の再読込または複製内容の照合に失敗しました。二重複製を避けるため、" +
                    "もう一度複製せず「所有パルを読込」を実行してください。\n\n" +
                    reloadException.Message;
                StatusText = reloadMessage;
                AppendLog(reloadException is BackendCommandException backendException
                    ? backendException.Result.CombinedOutput
                    : reloadException.ToString());
                MessageBox.Show(
                    this,
                    reloadMessage,
                    "複製は保存済みです",
                    MessageBoxButton.OK,
                    MessageBoxImage.Warning);
                return;
            }
            _diskOperationBlockReason = null;
            StatusText = $"パルを{requestedCount}体複製し、全件の内容を再確認しました。保存先: {committed["saved_path"]}";
            MessageBox.Show(
                this,
                StatusText,
                "パル一括複製完了",
                MessageBoxButton.OK,
                MessageBoxImage.Information);
        });
    }

    private async void BulkDelete_Click(object sender, RoutedEventArgs e)
    {
        if (_allPals.Count == 0 || !CanDuplicateWithoutLosingEdits())
        {
            return;
        }
        int maximumCount = GetCatalogLimit("delete_count", 100);
        BulkDeleteWindow selectionDialog = new(_allPals, maximumCount)
        {
            Owner = this,
        };
        if (selectionDialog.ShowDialog() != true)
        {
            StatusText = "パルの一括削除をキャンセルしました。";
            return;
        }

        IReadOnlyList<PalViewModel> selectedPals = selectionDialog.SelectedPals;
        string[] selectedIds = selectedPals
            .Select(pal => pal.InstanceId)
            .ToArray();
        HashSet<string> selectedIdSet = selectedIds.ToHashSet(StringComparer.OrdinalIgnoreCase);
        string? preferredRemainingId = _allPals
            .FirstOrDefault(pal => !selectedIdSet.Contains(pal.InstanceId))
            ?.InstanceId;

        await RunBusyAsync($"{selectedIds.Length}体の一括削除を事前検証しています…", async () =>
        {
            List<string> dryRunArguments = new()
            {
                "delete-pals", "--save", RequireLevelPath(), "--uid", RequireUid(),
                "--dry-run", "--json",
            };
            foreach (string instanceId in selectedIds)
            {
                dryRunArguments.Add("--instance-id");
                dryRunArguments.Add(instanceId);
            }
            JsonObject dryRun = await _backend.RunJsonAsync(dryRunArguments);
            DiffText = FormatOperationResult(dryRun, $"パル一括削除（{selectedIds.Length}体）の事前検証");
            SelectedTabIndex = 4;
            AppendLog(DiffText);
            if (dryRun["status"]?.GetValue<string>() != "dry_run")
            {
                throw new InvalidOperationException("バックエンドは一括削除の事前検証完了を返しませんでした。");
            }
            string sourceSha = dryRun["source_sha256"]?.GetValue<string>()
                ?? throw new InvalidDataException("事前検証結果にLevel.savのSHA-256がありません。");
            string playerSha = dryRun["player_sha256"]?.GetValue<string>()
                ?? throw new InvalidDataException("事前検証結果にプレイヤーセーブのSHA-256がありません。");
            string planSha = dryRun["delete_plan_sha256"]?.GetValue<string>()
                ?? throw new InvalidDataException("事前検証結果に一括削除計画のSHA-256がありません。");
            int plannedCount = dryRun["deletion_count"]?.GetValue<int>() ?? 0;
            if (dryRun["deletions"] is not JsonArray plannedArray ||
                plannedCount != selectedIds.Length ||
                plannedArray.Count != selectedIds.Length)
            {
                throw new InvalidDataException("事前検証結果の削除数が選択数と一致しません。");
            }
            HashSet<string> plannedIds = plannedArray
                .OfType<JsonObject>()
                .Select(item =>
                    item["instance_id"]?.GetValue<string>() ??
                    item["pal_instance_id"]?.GetValue<string>() ??
                    string.Empty)
                .Where(item => item.Length > 0)
                .ToHashSet(StringComparer.OrdinalIgnoreCase);
            if (!plannedIds.SetEquals(selectedIdSet))
            {
                throw new InvalidDataException("事前検証された削除対象が画面で選択したInstanceIdと一致しません。");
            }

            int partyCount = selectedPals.Count(pal => pal.Location == "Party");
            int baseCount = selectedPals.Count(pal => pal.Location == "BaseWorker");
            int boxCount = selectedPals.Count(pal => pal.Location == "PalBox");
            string itemSummary = string.Join(
                "\n",
                selectedPals.Take(12).Select(pal =>
                    $"・{pal.DisplayName} / Lv{pal.Level} / {pal.LocationDisplay} / …{Tail(pal.InstanceId, 10)}"));
            if (selectedPals.Count > 12)
            {
                itemSummary += $"\n・ほか{selectedPals.Count - 12}体";
            }
            string highRiskWarning = partyCount + baseCount > 0
                ? "\n\n手持ちまたは拠点配置中のパルが含まれます。配置から外す操作ではなく、データから削除します。"
                : string.Empty;
            MessageBoxResult answer = MessageBox.Show(
                this,
                $"次の{selectedIds.Length}体をLevel.savから削除します。\n" +
                $"パルボックス {boxCount}体 / 手持ち {partyCount}体 / 拠点配置 {baseCount}体\n\n" +
                itemSummary + highRiskWarning +
                "\n\n保存前に完全バックアップを作成します。削除を実行しますか？",
                "パル一括削除の最終確認",
                MessageBoxButton.YesNo,
                MessageBoxImage.Warning,
                MessageBoxResult.No);
            if (answer != MessageBoxResult.Yes)
            {
                StatusText = "パルの一括削除をキャンセルしました。Level.savは変更していません。";
                return;
            }

            _diskOperationBlockReason =
                "直前の一括削除結果をまだ再読込確認できていません。" +
                "もう一度削除せず、［所有パルを読込］を実行してください。";
            List<string> commitArguments = new()
            {
                "delete-pals", "--save", RequireLevelPath(), "--uid", RequireUid(),
                "--yes", "--json",
                "--expected-source-sha256", sourceSha,
                "--expected-player-sha256", playerSha,
                "--expected-plan-sha256", planSha,
            };
            foreach (string instanceId in selectedIds)
            {
                commitArguments.Add("--instance-id");
                commitArguments.Add(instanceId);
            }
            JsonObject committed = await _backend.RunJsonAsync(commitArguments);
            if (committed["applied"]?.GetValue<bool>() != true ||
                committed["status"]?.GetValue<string>() != "saved")
            {
                throw new InvalidOperationException("バックエンドは一括削除の保存完了を返しませんでした。");
            }
            string backupPath = committed["backup_path"]?.GetValue<string>() ?? "不明";
            try
            {
                int committedCount = committed["deletion_count"]?.GetValue<int>() ?? 0;
                string committedPlanSha = committed["delete_plan_sha256"]?.GetValue<string>() ?? string.Empty;
                if (committedCount != selectedIds.Length ||
                    !string.Equals(planSha, committedPlanSha, StringComparison.OrdinalIgnoreCase))
                {
                    throw new InvalidOperationException("保存後の一括削除計画が事前検証と一致しません。");
                }
                AppendLog(FormatOperationResult(committed, $"パル一括削除完了（{selectedIds.Length}体）"));
                await LoadPalsCoreAsync(preferredRemainingId);
                string[] stillPresent = _allPals
                    .Where(pal => selectedIdSet.Contains(pal.InstanceId))
                    .Select(pal => pal.InstanceId)
                    .ToArray();
                if (stillPresent.Length > 0)
                {
                    throw new InvalidDataException(
                        "削除後の再読込で対象InstanceIdが残っています: " +
                        string.Join(", ", stillPresent.Take(5)));
                }
            }
            catch (Exception verificationException)
            {
                _diskOperationBlockReason =
                    "直前の一括削除は保存済みですが、再読込確認に失敗しました。" +
                    "再度削除せず、［所有パルを読込］を実行してください。";
                StatusText =
                    $"{selectedIds.Length}体の削除は保存済みですが、画面の再読込確認に失敗しました。バックアップ: {backupPath}";
                AppendLog(verificationException.ToString());
                MessageBox.Show(
                    this,
                    StatusText + "\n\n" + _diskOperationBlockReason,
                    "削除は保存済みです",
                    MessageBoxButton.OK,
                    MessageBoxImage.Warning);
                return;
            }
            _diskOperationBlockReason = null;
            StatusText = $"パルを{selectedIds.Length}体削除し、再読込確認しました。バックアップ: {backupPath}";
            MessageBox.Show(
                this,
                StatusText,
                "パル一括削除完了",
                MessageBoxButton.OK,
                MessageBoxImage.Information);
        });
    }

    private static string Tail(string value, int length) =>
        value.Length <= length ? value : value[^length..];

    private bool CanDuplicateWithoutLosingEdits()
    {
        if (!string.IsNullOrWhiteSpace(_diskOperationBlockReason))
        {
            MessageBox.Show(
                this,
                _diskOperationBlockReason,
                "一括操作を開始できません",
                MessageBoxButton.OK,
                MessageBoxImage.Warning);
            return false;
        }
        if (_exportPayload is null ||
            _diskPayloadSnapshot is null ||
            _diskEditorState is null)
        {
            MessageBox.Show(
                this,
                "先に所有パルを読み込んでください。",
                "一括操作を開始できません",
                MessageBoxButton.OK,
                MessageBoxImage.Information);
            return false;
        }
        try
        {
            ApplyModelsToPayload();
        }
        catch (Exception exception) when (
            exception is FormatException or InvalidOperationException or OverflowException)
        {
            MessageBox.Show(
                this,
                "編集中の値を確定できません。数値欄などを確認し、先に差分確認と保存を行ってください。\n\n" +
                exception.Message,
                "未確定の編集があります",
                MessageBoxButton.OK,
                MessageBoxImage.Warning);
            return false;
        }
        bool editorStateChanged = !string.Equals(
            CaptureEditorState(),
            _diskEditorState,
            StringComparison.Ordinal);
        if (!JsonNode.DeepEquals(_exportPayload, _diskPayloadSnapshot))
        {
            MessageBox.Show(
                this,
                "画面に未保存の編集があります。一括複製・一括削除はディスク上のパルを元に行うため、先に「差分確認して保存」で変更を保存してください。",
                "先に編集内容を保存してください",
                MessageBoxButton.OK,
                MessageBoxImage.Warning);
            return false;
        }
        if (editorStateChanged)
        {
            // Some controls normalize their display value after a reload.  The
            // serialized payload is the authoritative dirty check; this display-
            // only drift must not block a safe disk-based duplication.
            AppendLog("一括操作前チェック: 表示状態の差異はありましたが、保存対象JSONは未変更です。");
        }
        return true;
    }

    private string CaptureEditorState()
    {
        var state = _allPals.Select(pal => new
        {
            pal.InstanceId,
            pal.Nickname,
            pal.CharacterId,
            pal.Level,
            pal.Exp,
            pal.Hp,
            pal.Gender,
            pal.Awakening,
            pal.FriendshipPoints,
            pal.FavoriteIndex,
            pal.IsRarePal,
            pal.IsImportedCharacter,
            pal.HpIv,
            pal.MeleeIv,
            pal.AttackIv,
            pal.DefenseIv,
            pal.CondensationRank,
            pal.SoulHp,
            pal.SoulAttack,
            pal.SoulDefense,
            pal.SoulWorkSpeed,
            pal.PassiveSkillsText,
            pal.ActiveSkillsText,
            pal.MasteredSkillsText,
            work_suitability = pal.WorkSuitabilities.Select(item => new
            {
                item.Id,
                item.Rank,
            }),
        });
        return JsonSerializer.Serialize(state, SerializerOptions);
    }

    private void MarkCurrentPayloadAsDiskBaseline()
    {
        if (_exportPayload is null)
        {
            return;
        }
        _diskPayloadSnapshot = (JsonObject)_exportPayload.DeepClone();
        _diskEditorState = CaptureEditorState();
    }

    private async void Backup_Click(object sender, RoutedEventArgs e)
    {
        await RunBusyAsync("検証付きバックアップを作成しています…", async () =>
        {
            JsonObject response = await _backend.RunJsonAsync(new[]
            {
                "create-backup", "--save", RequireLevelPath(), "--json",
            });
            string path = response["backup_path"]?.GetValue<string>() ?? "不明";
            StatusText = $"バックアップを作成しました: {path}";
            AppendLog(StatusText);
            MessageBox.Show(this, StatusText, "バックアップ完了", MessageBoxButton.OK, MessageBoxImage.Information);
        });
    }

    private async void ExportJson_Click(object sender, RoutedEventArgs e)
    {
        if (_exportPayload is null)
        {
            MessageBox.Show(this, "先に所有パルを読み込んでください。", "JSON出力", MessageBoxButton.OK, MessageBoxImage.Information);
            return;
        }
        SaveFileDialog dialog = new()
        {
            Title = "所有パルJSONを出力",
            Filter = "JSONファイル (*.json)|*.json",
            FileName = $"pals-{CurrentUid}.json",
            AddExtension = true,
            DefaultExt = ".json",
        };
        if (dialog.ShowDialog(this) != true)
        {
            return;
        }
        await RunBusyAsync("JSONを書き出しています…", async () =>
        {
            ApplyModelsToPayload();
            string temporary = dialog.FileName + ".tmp";
            try
            {
                await File.WriteAllTextAsync(temporary, _exportPayload.ToJsonString(SerializerOptions), new UTF8Encoding(false));
                File.Move(temporary, dialog.FileName, true);
            }
            finally
            {
                TryDelete(temporary);
            }
            StatusText = $"JSONを出力しました: {dialog.FileName}";
            AppendLog(StatusText);
        });
    }

    private async void ImportJson_Click(object sender, RoutedEventArgs e)
    {
        if (SelectedWorld is null || SelectedUser is null)
        {
            MessageBox.Show(this, "先にワールドとユーザーを選択してください。", "JSON読込", MessageBoxButton.OK, MessageBoxImage.Information);
            return;
        }
        OpenFileDialog dialog = new()
        {
            Title = "所有パルJSONを読み込む",
            Filter = "JSONファイル (*.json)|*.json|すべてのファイル (*.*)|*.*",
            CheckFileExists = true,
        };
        if (dialog.ShowDialog(this) != true)
        {
            return;
        }
        await RunBusyAsync("JSONを事前検証しています…", async () =>
        {
            JsonObject imported = JsonNode.Parse(await File.ReadAllTextAsync(dialog.FileName, Encoding.UTF8)) as JsonObject
                ?? throw new InvalidDataException("JSONのルートはオブジェクトである必要があります。");
            string importedUid = imported["target_player_uid"]?.GetValue<string>() ?? string.Empty;
            if (!UidEquals(importedUid, RequireUid()))
            {
                throw new InvalidDataException("JSONの対象UIDが選択中ユーザーと一致しません。");
            }
            JsonObject dryRun = await _backend.RunJsonAsync(new[]
            {
                "import-pals", "--save", RequireLevelPath(), "--uid", RequireUid(),
                "--in", dialog.FileName, "--dry-run", "--json",
            });
            DiffText = FormatOperationResult(dryRun, "JSON読込の事前検証");
            SelectedTabIndex = 4;
            LoadPayload(imported, null, markAsDiskBaseline: false);
            StatusText = "JSONをメモリ上へ読み込みました。［差分確認して保存］で再検証して反映できます。";
            AppendLog(DiffText);
        });
    }

    private async void DryRunSave_Click(object sender, RoutedEventArgs e)
    {
        if (_exportPayload is null)
        {
            return;
        }
        await RunBusyAsync("変更を保存前に事前検証しています…", async () =>
        {
            string input = await WriteCurrentPayloadAsync("save-input");
            JsonObject expectedPayload = (JsonObject)_exportPayload!.DeepClone();
            Dictionary<string, HashSet<string>> intendedChanges =
                CaptureIntendedPersistedChanges(_diskPayloadSnapshot, expectedPayload);
            string? preferredInstanceId = SelectedPal?.InstanceId;
            try
            {
                JsonObject dryRun = await _backend.RunJsonAsync(new[]
                {
                    "import-pals", "--save", RequireLevelPath(), "--uid", RequireUid(),
                    "--in", input, "--dry-run", "--json",
                });
                DiffText = FormatOperationResult(dryRun, "保存前の事前検証");
                SelectedTabIndex = 4;
                AppendLog(DiffText);
                EnsureCompleteImportResult(dryRun, "保存前の事前検証");
                string status = dryRun["status"]?.GetValue<string>() ?? string.Empty;
                if (status == "no_changes")
                {
                    if (intendedChanges.Count > 0)
                    {
                        throw new InvalidOperationException(
                            "画面上では変更がありますが、バックエンドは変更なしと判定しました。" +
                            "Level.savには書き込んでいません。所有パルを再読み込みしてから編集し直してください。");
                    }
                    MarkCurrentPayloadAsDiskBaseline();
                    StatusText = "変更はありません。Level.savには書き込んでいません。";
                    MessageBox.Show(this, StatusText, "事前検証完了", MessageBoxButton.OK, MessageBoxImage.Information);
                    return;
                }
                if (status != "dry_run")
                {
                    throw new InvalidOperationException($"想定外の事前検証状態です: {status}");
                }
                EnsureDryRunCoversIntendedChanges(dryRun, intendedChanges);
                string sourceSha = dryRun["source_sha256"]?.GetValue<string>()
                    ?? throw new InvalidDataException("事前検証結果にLevel.savのSHA-256がありません。");
                string inputSha = dryRun["input_sha256"]?.GetValue<string>()
                    ?? throw new InvalidDataException("事前検証結果に入力JSONのSHA-256がありません。");
                string playerSha = dryRun["player_sha256"]?.GetValue<string>()
                    ?? throw new InvalidDataException("事前検証結果にプレイヤーセーブのSHA-256がありません。");

                JsonArray reviewedChanges = dryRun["changes"] is JsonArray changes
                    ? (JsonArray)changes.DeepClone()
                    : throw new InvalidDataException("事前検証結果に変更一覧がありません。");
                int changeCount = reviewedChanges.Count;
                SaveConfirmationWindow confirmation = new(DiffText, changeCount)
                {
                    Owner = this,
                };
                if (confirmation.ShowDialog() != true)
                {
                    StatusText = "保存をキャンセルしました。Level.savは変更していません。";
                    return;
                }

                _diskOperationBlockReason =
                    "直前の保存結果をまだ再読込検証できていません。" +
                    "一括複製・一括削除の前に［所有パルを読込］を実行してください。";
                JsonObject committed = await _backend.RunJsonAsync(new[]
                {
                    "import-pals", "--save", RequireLevelPath(), "--uid", RequireUid(),
                    "--in", input, "--yes", "--json",
                    "--expected-source-sha256", sourceSha,
                    "--expected-input-sha256", inputSha,
                    "--expected-player-sha256", playerSha,
                });
                if (committed["applied"]?.GetValue<bool>() != true ||
                    committed["status"]?.GetValue<string>() != "saved")
                {
                    throw new InvalidOperationException("バックエンドは保存完了を返しませんでした。");
                }
                string savedPath = committed["saved_path"]?.GetValue<string>() ?? RequireLevelPath();
                string backupPath = committed["backup_path"]?.GetValue<string>() ?? "不明";
                try
                {
                    EnsureCompleteImportResult(committed, "保存結果");
                    if (committed["changes"] is not JsonArray committedChanges ||
                        !JsonNode.DeepEquals(reviewedChanges, committedChanges))
                    {
                        throw new InvalidOperationException(
                            "確認画面で承認した変更一覧と、実際の保存結果が一致しません。");
                    }
                    AppendLog(FormatOperationResult(committed, "保存完了"));
                    await LoadPalsCoreAsync(preferredInstanceId);
                    VerifyIntendedChangesPersisted(expectedPayload, intendedChanges, _exportPayload);
                }
                catch (Exception verificationException)
                {
                    _diskOperationBlockReason =
                        "直前の保存内容をLevel.savから再読込して一致確認できませんでした。" +
                        "一括複製・一括削除は実行せず、［所有パルを読込］を実行してください。\n\n" +
                        verificationException.Message;
                    StatusText =
                        $"Level.savへの保存は完了しましたが、保存後確認に失敗しました。バックアップ: {backupPath}";
                    AppendLog(_diskOperationBlockReason);
                    MessageBox.Show(
                        this,
                        StatusText + "\n\n" + _diskOperationBlockReason,
                        "保存済み・再読込確認が必要です",
                        MessageBoxButton.OK,
                        MessageBoxImage.Warning);
                    return;
                }
                _diskOperationBlockReason = null;
                StatusText = $"保存と再読込確認が完了しました: {savedPath} / バックアップ: {backupPath}";
                MessageBox.Show(this, StatusText, "保存・確認完了", MessageBoxButton.OK, MessageBoxImage.Information);
            }
            finally
            {
                TryDelete(input);
            }
        });
    }

    private async Task<string> WriteCurrentPayloadAsync(string purpose)
    {
        ApplyModelsToPayload();
        return await WriteJsonPayloadAsync(_exportPayload!, purpose);
    }

    private static async Task<string> WriteJsonPayloadAsync(JsonObject payload, string purpose)
    {
        string path = PythonCliClient.CreateTemporaryJsonPath(purpose);
        try
        {
            string compactJson = await Task.Run(() =>
                payload.ToJsonString(CompactSerializerOptions));
            await File.WriteAllTextAsync(
                path,
                compactJson,
                new UTF8Encoding(false));
            return path;
        }
        catch
        {
            TryDelete(path);
            throw;
        }
    }

    private static JsonObject CreateSinglePalValidationPayload(
        JsonObject payload,
        string instanceId)
    {
        if (payload["pals"] is not JsonArray pals)
        {
            throw new InvalidDataException("処理結果JSONにpals配列がありません。");
        }
        List<JsonObject> matches = pals
            .OfType<JsonObject>()
            .Where(pal =>
            {
                string candidate = pal["pal_instance_id"]?.GetValue<string>()
                    ?? pal["instance_id"]?.GetValue<string>()
                    ?? string.Empty;
                return string.Equals(candidate, instanceId, StringComparison.OrdinalIgnoreCase);
            })
            .ToList();
        if (matches.Count != 1)
        {
            throw new InvalidDataException(
                $"処理結果JSONから対象パルを一意に抽出できません: {instanceId}（一致={matches.Count}）");
        }

        JsonObject result = (JsonObject)payload.DeepClone();
        JsonArray selected = new();
        selected.Add(matches[0].DeepClone());
        result["pals"] = selected;
        return result;
    }

    private async Task ValidateSinglePalPayloadAsync(
        JsonObject payload,
        string instanceId,
        string phase,
        string temporaryPurpose)
    {
        string? validationInput = null;
        try
        {
            // Only the selected Pal is checked against the real save. Other
            // unsaved drafts must not block the action, while a generated invalid
            // field must never replace the UI or produce a success message.
            JsonObject selectedPayload = CreateSinglePalValidationPayload(payload, instanceId);
            validationInput = await WriteJsonPayloadAsync(selectedPayload, temporaryPurpose);
            JsonObject validation = await _backend.RunJsonAsync(new[]
            {
                "import-pals", "--save", RequireLevelPath(), "--uid", RequireUid(),
                "--in", validationInput, "--dry-run", "--json", "--skip-opening-backup",
            });
            EnsureCompleteImportResult(validation, phase, expectedPalCount: 1);
            string validationStatus = validation["status"]?.GetValue<string>() ?? string.Empty;
            if (validationStatus is not ("dry_run" or "no_changes"))
            {
                throw new InvalidOperationException(
                    $"{phase}が想定外の状態を返しました: {validationStatus}");
            }
        }
        finally
        {
            TryDelete(validationInput);
        }
    }

    private void EnsureCompleteImportResult(
        JsonObject response,
        string phase,
        int? expectedPalCount = null)
    {
        if (response["result"] is not JsonObject result)
        {
            throw new InvalidDataException($"{phase}にインポート件数の検証結果がありません。");
        }
        int processed = result["processed"]?.GetValue<int>() ?? -1;
        int matched = result["matched"]?.GetValue<int>() ?? -1;
        int applied = result["applied"]?.GetValue<int>() ?? -1;
        int skipped = result["skipped"]?.GetValue<int>() ?? -1;
        List<string> warnings = response["warnings"] is JsonArray warningArray
            ? warningArray
                .Select(item => item?.GetValue<string>() ?? string.Empty)
                .Where(item => !string.IsNullOrWhiteSpace(item))
                .ToList()
            : new List<string>();
        int expected = expectedPalCount ?? _allPals.Count;
        bool complete =
            processed == expected &&
            matched == processed &&
            applied == processed &&
            skipped == 0 &&
            warnings.Count == 0;
        if (complete)
        {
            return;
        }

        string details = warnings.Count == 0
            ? "バックエンドから詳細警告は返されませんでした。"
            : string.Join("\n", warnings.Take(8).Select(item => $"・{item}"));
        if (warnings.Count > 8)
        {
            details += $"\n・ほか{warnings.Count - 8}件";
        }
        throw new InvalidOperationException(
            $"{phase}で一部のパルが検証を通らなかったため、処理を中止しました。\n" +
            $"処理={processed} / 一致={matched} / 適用={applied} / スキップ={skipped}\n\n" +
            details +
            "\n\n対象パルのレベル・経験値・現在HP・パッシブなどを確認してください。" +
            "1体でも未反映のまま保存完了とは表示しません。");
    }

    private static Dictionary<string, HashSet<string>> CaptureIntendedPersistedChanges(
        JsonObject? baselinePayload,
        JsonObject expectedPayload)
    {
        Dictionary<string, JsonObject> baseline = IndexPalNodes(baselinePayload);
        Dictionary<string, JsonObject> expected = IndexPalNodes(expectedPayload);
        Dictionary<string, HashSet<string>> changes =
            new(StringComparer.OrdinalIgnoreCase);

        foreach ((string instanceId, JsonObject expectedPal) in expected)
        {
            if (!baseline.TryGetValue(instanceId, out JsonObject? baselinePal))
            {
                changes[instanceId] = new HashSet<string>(
                    PersistedEditableFields,
                    StringComparer.OrdinalIgnoreCase);
                continue;
            }
            HashSet<string> fields = PersistedEditableFields
                .Where(field => !PersistedValuesEqual(baselinePal[field], expectedPal[field]))
                .ToHashSet(StringComparer.OrdinalIgnoreCase);
            if (fields.Count > 0)
            {
                changes[instanceId] = fields;
            }
        }
        foreach (string missingInstanceId in baseline.Keys.Except(
                     expected.Keys,
                     StringComparer.OrdinalIgnoreCase))
        {
            changes[missingInstanceId] = new HashSet<string>(
                new[] { "__missing_pal__" },
                StringComparer.OrdinalIgnoreCase);
        }
        return changes;
    }

    private static void EnsureDryRunCoversIntendedChanges(
        JsonObject response,
        IReadOnlyDictionary<string, HashSet<string>> intendedChanges)
    {
        if (intendedChanges.Count == 0)
        {
            return;
        }
        Dictionary<string, HashSet<string>> reviewed =
            new(StringComparer.OrdinalIgnoreCase);
        if (response["changes"] is JsonArray changes)
        {
            foreach (JsonObject item in changes.OfType<JsonObject>())
            {
                string instanceId = item["pal_instance_id"]?.GetValue<string>() ?? string.Empty;
                string field = item["field"]?.GetValue<string>() ?? string.Empty;
                if (instanceId.Length == 0 || field.Length == 0)
                {
                    continue;
                }
                if (!reviewed.TryGetValue(instanceId, out HashSet<string>? fields))
                {
                    fields = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    reviewed[instanceId] = fields;
                }
                fields.Add(field);
            }
        }
        List<string> uncovered = new();
        foreach ((string instanceId, HashSet<string> fields) in intendedChanges)
        {
            if (!reviewed.TryGetValue(instanceId, out HashSet<string>? reviewedFields))
            {
                uncovered.Add($"{instanceId}: パル全体");
                continue;
            }
            foreach (string field in fields.Where(item => item != "__missing_pal__"))
            {
                if (!reviewedFields.Contains(field))
                {
                    string label = FieldLabels.TryGetValue(field, out string? value)
                        ? value
                        : field;
                    uncovered.Add($"{instanceId}: {label}");
                }
            }
        }
        if (uncovered.Count > 0)
        {
            throw new InvalidOperationException(
                "画面で変更した項目が保存前の変更一覧にすべて含まれていません。" +
                "Level.savには書き込んでいません。\n\n" +
                string.Join("\n", uncovered.Take(10)));
        }
    }

    private static void VerifyIntendedChangesPersisted(
        JsonObject expectedPayload,
        IReadOnlyDictionary<string, HashSet<string>> intendedChanges,
        JsonObject? actualPayload)
    {
        if (actualPayload is null)
        {
            throw new InvalidDataException("保存後の所有パルJSONを再読み込みできませんでした。");
        }
        Dictionary<string, JsonObject> expected = IndexPalNodes(expectedPayload);
        Dictionary<string, JsonObject> actual = IndexPalNodes(actualPayload);
        List<string> mismatches = new();
        foreach ((string instanceId, HashSet<string> fields) in intendedChanges)
        {
            if (!expected.TryGetValue(instanceId, out JsonObject? expectedPal) ||
                !actual.TryGetValue(instanceId, out JsonObject? actualPal))
            {
                mismatches.Add($"{instanceId}: 保存後に対象パルを確認できません");
                continue;
            }
            foreach (string field in fields.Where(item => item != "__missing_pal__"))
            {
                if (!PersistedValuesEqual(expectedPal[field], actualPal[field]))
                {
                    string label = FieldLabels.TryGetValue(field, out string? value)
                        ? value
                        : field;
                    mismatches.Add($"{instanceId}: {label}が送信値と一致しません");
                }
            }
        }
        if (mismatches.Count > 0)
        {
            throw new InvalidDataException(string.Join("\n", mismatches.Take(10)));
        }
    }

    private static Dictionary<string, JsonObject> IndexPalNodes(JsonObject? payload)
    {
        Dictionary<string, JsonObject> result = new(StringComparer.OrdinalIgnoreCase);
        if (payload?["pals"] is not JsonArray pals)
        {
            return result;
        }
        foreach (JsonObject pal in pals.OfType<JsonObject>())
        {
            string instanceId = pal["instance_id"]?.GetValue<string>()
                ?? pal["pal_instance_id"]?.GetValue<string>()
                ?? string.Empty;
            if (instanceId.Length > 0)
            {
                result[instanceId] = pal;
            }
        }
        return result;
    }

    private static bool PersistedValuesEqual(JsonNode? left, JsonNode? right)
    {
        if (JsonNode.DeepEquals(left, right))
        {
            return true;
        }
        if (left is JsonValue && right is JsonValue &&
            decimal.TryParse(left.ToJsonString(), NumberStyles.Float, CultureInfo.InvariantCulture, out decimal leftNumber) &&
            decimal.TryParse(right.ToJsonString(), NumberStyles.Float, CultureInfo.InvariantCulture, out decimal rightNumber))
        {
            return leftNumber == rightNumber;
        }
        return false;
    }

    private void ApplyModelsToPayload()
    {
        if (_exportPayload is null)
        {
            throw new InvalidOperationException("所有パルJSONが読み込まれていません。");
        }
        foreach (PalViewModel pal in _allPals)
        {
            pal.ApplyToNode();
        }
    }

    private static string FormatOperationResult(JsonObject response, string heading)
    {
        StringBuilder builder = new();
        builder.AppendLine(heading);
        string rawStatus = response["status"]?.GetValue<string>() ?? string.Empty;
        string status = StatusLabels.TryGetValue(rawStatus, out string? statusLabel)
            ? statusLabel
            : "不明";
        builder.AppendLine($"状態: {status}");
        if (response["source_sha256"] is JsonValue source)
        {
            builder.AppendLine($"Level.sav SHA-256: {source.GetValue<string>()}");
        }
        if (response["changes"] is JsonArray changes)
        {
            builder.AppendLine($"検証済み変更: {changes.Count}項目");
            foreach (JsonObject change in changes.OfType<JsonObject>())
            {
                string instance = change["pal_instance_id"]?.GetValue<string>() ?? "?";
                string character = change["character_id"]?.GetValue<string>() ?? string.Empty;
                string rawField = change["field"]?.GetValue<string>() ?? string.Empty;
                string field = FieldLabels.TryGetValue(rawField, out string? fieldLabel)
                    ? fieldLabel
                    : string.IsNullOrWhiteSpace(rawField) ? "不明な項目" : rawField;
                string before = FormatDiffValue(change["before"]);
                string after = FormatDiffValue(change["after"]);
                builder.AppendLine($"・{instance} [{character}] {field}: {before} → {after}");
            }
        }
        if (response["warnings"] is JsonArray warnings && warnings.Count > 0)
        {
            builder.AppendLine("警告:");
            foreach (JsonNode? warning in warnings)
            {
                builder.AppendLine($"・{warning?.GetValue<string>()}");
            }
        }
        if (response["backup_path"] is JsonValue backup && backup.TryGetValue<string>(out string? backupText) && !string.IsNullOrWhiteSpace(backupText))
        {
            builder.AppendLine($"バックアップ: {backupText}");
        }
        return builder.ToString().TrimEnd();
    }

    private static string FormatDiffValue(JsonNode? value)
    {
        if (value is null)
        {
            return "なし";
        }
        if (value is JsonValue scalar)
        {
            if (scalar.TryGetValue<bool>(out bool flag))
            {
                return flag ? "はい" : "いいえ";
            }
            if (scalar.TryGetValue<string>(out string? text))
            {
                return text switch
                {
                    "EPalGenderType::Male" or "Male" => "オス",
                    "EPalGenderType::Female" or "Female" => "メス",
                    _ => text ?? string.Empty,
                };
            }
        }
        return value.ToJsonString();
    }

    private async Task RunBusyAsync(string message, Func<Task> operation)
    {
        if (IsBusy)
        {
            return;
        }
        IsBusy = true;
        BusyText = message;
        StatusText = message;
        _busyStopwatch = Stopwatch.StartNew();
        UpdateBusyElapsedText();
        _busyElapsedTimer.Start();
        try
        {
            // Let WPF paint the overlay before starting process launch or any
            // synchronous preparation performed by the operation.
            await Dispatcher.Yield(DispatcherPriority.Render);
            await operation();
        }
        catch (BackendCommandException exception)
        {
            string messageText = ExtractBackendError(exception.Result) ?? exception.Message;
            StatusText = messageText;
            AppendLog(exception.Result.CombinedOutput);
            MessageBox.Show(this, messageText, "バックエンド処理に失敗しました", MessageBoxButton.OK, MessageBoxImage.Error);
        }
        catch (Exception exception)
        {
            StatusText = exception.Message;
            AppendLog(exception.ToString());
            MessageBox.Show(this, exception.Message, "処理に失敗しました", MessageBoxButton.OK, MessageBoxImage.Error);
        }
        finally
        {
            _busyElapsedTimer.Stop();
            _busyStopwatch?.Stop();
            _busyStopwatch = null;
            BusyElapsedText = string.Empty;
            BusyText = string.Empty;
            IsBusy = false;
        }
    }

    private void UpdateBusyElapsedText()
    {
        if (_busyStopwatch is null)
        {
            BusyElapsedText = string.Empty;
            return;
        }
        BusyElapsedText = $"経過 {_busyStopwatch.Elapsed.TotalSeconds:0.0} 秒";
    }

    private static string? ExtractBackendError(CliResult result)
    {
        try
        {
            JsonObject? payload = JsonNode.Parse(result.StandardOutput) as JsonObject;
            return payload?["error"]?["message"]?.GetValue<string>();
        }
        catch
        {
            return null;
        }
    }

    private string RequireLevelPath()
    {
        if (string.IsNullOrWhiteSpace(CurrentLevelPath) || !File.Exists(CurrentLevelPath))
        {
            throw new InvalidOperationException("有効なワールドを選択してください。");
        }
        return CurrentLevelPath;
    }

    private string RequireUid()
    {
        if (string.IsNullOrWhiteSpace(CurrentUid))
        {
            throw new InvalidOperationException("ユーザーを選択してください。");
        }
        return CurrentUid;
    }

    private void ClearPals()
    {
        _exportPayload = null;
        _diskPayloadSnapshot = null;
        _diskEditorState = null;
        _diskOperationBlockReason = null;
        _allPals.Clear();
        _filteredPals.Clear();
        VisiblePals.Clear();
        SelectedPal = null;
        _pageIndex = 0;
        Raise(nameof(HasLoadedPals));
        Raise(nameof(PalPageText));
        Raise(nameof(PalCountText));
        Raise(nameof(CanGoPrevious));
        Raise(nameof(CanGoNext));
    }

    private void AppendLog(string message)
    {
        if (string.IsNullOrWhiteSpace(message))
        {
            return;
        }
        string entry = $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss}] {message.Trim()}";
        string combined = string.IsNullOrWhiteSpace(LogText) ? entry : LogText + Environment.NewLine + entry;
        LogText = combined.Length <= 16000 ? combined : combined[^16000..];
    }

    private static bool UidEquals(string left, string right)
    {
        static string Normalize(string value) => new(value
            .Where(character => Uri.IsHexDigit(character))
            .Select(char.ToUpperInvariant)
            .ToArray());
        string normalizedLeft = Normalize(left);
        string normalizedRight = Normalize(right);
        return normalizedLeft.Length >= 32 && normalizedRight.Length >= 32 &&
            normalizedLeft[^32..] == normalizedRight[^32..];
    }

    private static void TryDelete(string? path)
    {
        if (string.IsNullOrWhiteSpace(path))
        {
            return;
        }
        try
        {
            File.Delete(path);
        }
        catch
        {
            // Temporary cleanup is best-effort and never hides the real result.
        }
    }

    private bool Set<T>(ref T field, T value, [CallerMemberName] string? propertyName = null)
    {
        if (EqualityComparer<T>.Default.Equals(field, value))
        {
            return false;
        }
        field = value;
        Raise(propertyName);
        return true;
    }

    private void Raise([CallerMemberName] string? propertyName = null)
    {
        PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(propertyName));
    }
}
