using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Globalization;
using System.Runtime.CompilerServices;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;

namespace PalworldUIDPalEditor.Wpf;

public abstract class NotifyModel : INotifyPropertyChanged
{
    public event PropertyChangedEventHandler? PropertyChanged;

    protected bool Set<T>(ref T field, T value, [CallerMemberName] string? name = null)
    {
        if (EqualityComparer<T>.Default.Equals(field, value))
        {
            return false;
        }
        field = value;
        PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(name));
        return true;
    }

    protected void Raise([CallerMemberName] string? name = null)
    {
        PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(name));
    }
}

public sealed class WorldItem
{
    [JsonPropertyName("world_id")]
    public string WorldId { get; set; } = string.Empty;

    [JsonPropertyName("world_name")]
    public string? WorldName { get; set; }

    [JsonPropertyName("display_label")]
    public string DisplayLabel { get; set; } = string.Empty;

    [JsonPropertyName("save_folder")]
    public string SaveFolder { get; set; } = string.Empty;

    [JsonPropertyName("level_path")]
    public string LevelPath { get; set; } = string.Empty;

    [JsonPropertyName("player_file_count")]
    public int PlayerFileCount { get; set; }

    [JsonPropertyName("warnings")]
    public List<string> Warnings { get; set; } = new();

    public override string ToString() => string.IsNullOrWhiteSpace(DisplayLabel) ? WorldId : DisplayLabel;
}

public sealed class UserItem
{
    [JsonPropertyName("uid")]
    public string Uid { get; set; } = string.Empty;

    [JsonPropertyName("name")]
    public string? Name { get; set; }

    [JsonPropertyName("level")]
    public int? Level { get; set; }

    [JsonPropertyName("guild_name")]
    public string? GuildName { get; set; }

    [JsonPropertyName("display_label")]
    public string DisplayLabel { get; set; } = string.Empty;

    [JsonPropertyName("missing_player_save")]
    public bool MissingPlayerSave { get; set; }

    [JsonPropertyName("warnings")]
    public List<string> Warnings { get; set; } = new();

    public override string ToString() => string.IsNullOrWhiteSpace(DisplayLabel)
        ? $"{Name ?? "名称不明"}  [{Uid}]"
        : DisplayLabel;
}

public sealed class CatalogItem : NotifyModel
{
    private bool _isSelected;

    [JsonPropertyName("id")]
    public string Id { get; set; } = string.Empty;

    [JsonPropertyName("name")]
    public string Name { get; set; } = string.Empty;

    [JsonPropertyName("display_label")]
    public string DisplayLabel { get; set; } = string.Empty;

    [JsonPropertyName("description")]
    public string Description { get; set; } = string.Empty;

    [JsonPropertyName("detail")]
    public string Detail { get; set; } = string.Empty;

    [JsonPropertyName("save_id")]
    public string? SaveId { get; set; }

    [JsonPropertyName("element")]
    public string? Element { get; set; }

    [JsonPropertyName("power")]
    public double? Power { get; set; }

    [JsonPropertyName("cooldown")]
    public double? Cooldown { get; set; }

    [JsonPropertyName("classification")]
    public string? Classification { get; set; }

    [JsonPropertyName("rank")]
    public double? Rank { get; set; }

    [JsonPropertyName("selectable")]
    public bool? Selectable { get; set; }

    [JsonPropertyName("universally_usable")]
    public bool UniversallyUsable { get; set; }

    [JsonPropertyName("icon_name")]
    public string? IconName { get; set; }

    [JsonIgnore]
    public string IconPath { get; set; } = string.Empty;

    [JsonIgnore]
    public bool IsSelected
    {
        get => _isSelected;
        set => Set(ref _isSelected, value);
    }

    public override string ToString() => string.IsNullOrWhiteSpace(DisplayLabel)
        ? $"{Name}  [{Id}]"
        : DisplayLabel;
}

public sealed class UiCatalogResponse
{
    [JsonPropertyName("tool_version")]
    public string ToolVersion { get; set; } = string.Empty;

    [JsonPropertyName("catalog_id")]
    public string? CatalogId { get; set; }

    [JsonPropertyName("limits")]
    public Dictionary<string, long> Limits { get; set; } = new(StringComparer.OrdinalIgnoreCase);

    [JsonPropertyName("characters")]
    public List<CatalogItem> Characters { get; set; } = new();

    // `characters` contains all audited Pal forms needed to render an existing
    // save, including boss/raid/scenario variants (human and internal-only rows
    // are excluded). Only this capturable subset may be offered for conversion.
    [JsonPropertyName("selectable_characters")]
    public List<CatalogItem> SelectableCharacters { get; set; } = new();

    [JsonPropertyName("passives")]
    public List<CatalogItem> Passives { get; set; } = new();

    [JsonPropertyName("active_skills")]
    public List<CatalogItem> ActiveSkills { get; set; } = new();

    [JsonPropertyName("default_passive_skill_ids")]
    public List<string> DefaultPassiveSkillIds { get; set; } = new();

    [JsonPropertyName("default_active_skill_ids")]
    public List<string> DefaultActiveSkillIds { get; set; } = new();

    // This is deliberately fail-closed.  The WPF picker never falls back to the
    // global active-skill list when a character-specific entry is missing.
    [JsonPropertyName("character_skill_sets")]
    public Dictionary<string, CharacterSkillSet> CharacterSkillSets { get; set; } =
        new(StringComparer.OrdinalIgnoreCase);

    public bool TryGetCharacterSkillSet(string characterId, out CharacterSkillSet skillSet)
    {
        if (CharacterSkillSets.TryGetValue(characterId, out skillSet!))
        {
            return true;
        }
        foreach ((string key, CharacterSkillSet value) in CharacterSkillSets)
        {
            if (string.Equals(key, characterId, StringComparison.OrdinalIgnoreCase))
            {
                skillSet = value;
                return true;
            }
        }
        skillSet = null!;
        return false;
    }
}

public sealed class CharacterSkillSet
{
    [JsonPropertyName("passive_skills")]
    public List<string> PassiveSkills { get; set; } = new();

    [JsonPropertyName("active_skills")]
    public List<string> ActiveSkills { get; set; } = new();

    [JsonPropertyName("mastered_skills")]
    public List<string> MasteredSkills { get; set; } = new();

    [JsonPropertyName("active_skill_details")]
    public Dictionary<string, CharacterSkillDetail> ActiveSkillDetails { get; set; } =
        new(StringComparer.OrdinalIgnoreCase);

    public CharacterSkillDetail? DetailFor(string skillId)
    {
        if (ActiveSkillDetails.TryGetValue(skillId, out CharacterSkillDetail? detail))
        {
            return detail;
        }
        string identity = SkillId.Identity(skillId);
        return ActiveSkillDetails.FirstOrDefault(pair => SkillId.Identity(pair.Key) == identity).Value;
    }

    public IReadOnlyList<string> ForField(SkillFieldKind field) => field switch
    {
        SkillFieldKind.Passive => PassiveSkills,
        SkillFieldKind.Active => ActiveSkills,
        SkillFieldKind.Mastered => MasteredSkills,
        _ => Array.Empty<string>(),
    };
}

public sealed class CharacterSkillDetail
{
    [JsonPropertyName("level")]
    public int? Level { get; set; }

    [JsonPropertyName("first_learn_level")]
    public int? FirstLearnLevel { get; set; }

    [JsonPropertyName("learn_levels")]
    public List<int> LearnLevels { get; set; } = new();

    [JsonPropertyName("source")]
    public string? Source { get; set; }

    [JsonPropertyName("sources")]
    public List<string> Sources { get; set; } = new();

    [JsonPropertyName("universally_usable")]
    public bool UniversallyUsable { get; set; }

    [JsonPropertyName("universal")]
    public bool Universal { get; set; }
}

public enum SkillFieldKind
{
    Passive,
    Active,
    Mastered,
}

public static class SkillId
{
    public static string Short(string value)
    {
        int separator = value.LastIndexOf("::", StringComparison.Ordinal);
        return separator >= 0 ? value[(separator + 2)..] : value;
    }

    public static string Identity(string value) => Short(value).Trim().ToUpperInvariant();

    public static string ForSave(SkillFieldKind field, string value)
    {
        string shortId = Short(value).Trim();
        return field is SkillFieldKind.Active or SkillFieldKind.Mastered
            ? $"EPalWazaID::{shortId}"
            : shortId;
    }
}

public sealed record WorkSuitabilityDefinition(string Id, string JapaneseName);

public static class WorkSuitabilityCatalog
{
    public const int MinimumRank = 0;
    public const int MaximumRank = 10;

    public static IReadOnlyList<int> RankOptions { get; } =
        Enumerable.Range(MinimumRank, MaximumRank - MinimumRank + 1).ToArray();

    public static IReadOnlyList<WorkSuitabilityDefinition> All { get; } = new[]
    {
        new WorkSuitabilityDefinition("EmitFlame", "火おこし"),
        new WorkSuitabilityDefinition("Watering", "水やり"),
        new WorkSuitabilityDefinition("Seeding", "種まき"),
        new WorkSuitabilityDefinition("GenerateElectricity", "発電"),
        new WorkSuitabilityDefinition("Handcraft", "手作業"),
        new WorkSuitabilityDefinition("Collection", "採集"),
        new WorkSuitabilityDefinition("Deforest", "伐採"),
        new WorkSuitabilityDefinition("Mining", "採掘"),
        new WorkSuitabilityDefinition("ProductMedicine", "製薬"),
        new WorkSuitabilityDefinition("Cool", "冷却"),
        new WorkSuitabilityDefinition("Transport", "運搬"),
        new WorkSuitabilityDefinition("MonsterFarm", "牧場"),
        new WorkSuitabilityDefinition("OilExtraction", "原油抽出"),
    };
}

public sealed class WorkSuitabilityItem : NotifyModel
{
    private int _rank;

    public WorkSuitabilityItem(
        WorkSuitabilityDefinition definition,
        int rank,
        bool isEditable,
        bool existedInSource,
        string? sourceKey = null)
    {
        Id = definition.Id;
        JapaneseName = definition.JapaneseName;
        _rank = rank;
        OriginalRank = rank;
        IsEditable = isEditable;
        ExistedInSource = existedInSource;
        SourceKey = string.IsNullOrWhiteSpace(sourceKey) ? definition.Id : sourceKey;
    }

    public string Id { get; }
    public string JapaneseName { get; }
    public bool IsEditable { get; }
    public bool ExistedInSource { get; }
    public string SourceKey { get; }
    public int OriginalRank { get; }
    public bool IsDirty => Rank != OriginalRank;
    public IReadOnlyList<int> RankOptions => WorkSuitabilityCatalog.RankOptions;
    public string ToolTipText =>
        $"{JapaneseName} / {Id} / 設定範囲 {WorkSuitabilityCatalog.MinimumRank}～{WorkSuitabilityCatalog.MaximumRank}";

    public int Rank
    {
        get => _rank;
        set
        {
            if (value < WorkSuitabilityCatalog.MinimumRank || value > WorkSuitabilityCatalog.MaximumRank)
            {
                throw new ArgumentOutOfRangeException(
                    nameof(value),
                    $"作業適性{JapaneseName}は0～10で指定してください。");
            }
            Set(ref _rank, value);
        }
    }
}

public sealed class PalViewModel : NotifyModel
{
    private static readonly HashSet<string> CreatableFields = new(StringComparer.OrdinalIgnoreCase)
    {
        "nickname", "passive_skills", "active_skills", "mastered_skills",
        "condensation_rank", "soul_hp", "soul_attack", "soul_defense",
        "soul_work_speed", "awakening", "friendship_points", "work_suitability",
    };

    private readonly IReadOnlyDictionary<string, CatalogItem> _characters;
    private readonly Func<string?, string> _iconResolver;
    private readonly HashSet<string> _readonlyFields;
    private bool _isSelected;
    private string _nickname;
    private string _characterId;
    private string _level;
    private string _exp;
    private string _hp;
    private string _gender;
    private bool _awakening;
    private string _friendshipPoints;
    private string _favoriteIndex;
    private bool _isRarePal;
    private bool _isImportedCharacter;
    private string _hpIv;
    private string _meleeIv;
    private string _attackIv;
    private string _defenseIv;
    private string _condensationRank;
    private string _soulHp;
    private string _soulAttack;
    private string _soulDefense;
    private string _soulWorkSpeed;
    private string _passiveSkillsText;
    private string _activeSkillsText;
    private string _masteredSkillsText;
    private string _workSuitabilityText;
    private readonly Dictionary<string, JsonNode?> _unknownWorkSuitabilities =
        new(StringComparer.OrdinalIgnoreCase);
    private readonly int _initialPassiveSkillCount;
    private readonly int _initialActiveSkillCount;
    private readonly int _initialMasteredSkillCount;

    private PalViewModel(
        JsonObject node,
        IReadOnlyDictionary<string, CatalogItem> characters,
        Func<string?, string> iconResolver)
    {
        Node = node;
        _characters = characters;
        _iconResolver = iconResolver;
        _readonlyFields = node["readonly_fields"] is JsonArray readonlyArray
            ? readonlyArray.Select(value => value?.GetValue<string>() ?? string.Empty)
                .Where(value => value.Length > 0)
                .ToHashSet(StringComparer.OrdinalIgnoreCase)
            : new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        InstanceId = ReadText(node, "instance_id");
        OwnerUid = ReadText(node, "owner_uid");
        ContainerId = ReadText(node, "container_id");
        SlotIndex = ReadText(node, "slot_index");
        Location = ReadText(node, "location");
        IsReadonly = ReadBool(node, "readonly") || _readonlyFields.Contains("*");
        IsEditable = !IsReadonly;

        _nickname = ReadText(node, "nickname");
        _characterId = ReadText(node, "character_id");
        _level = ReadText(node, "level");
        _exp = ReadText(node, "exp");
        _hp = ReadText(node, "hp");
        MaxHp = ReadText(node, "max_hp");
        Attack = ReadText(node, "attack");
        Defense = ReadText(node, "defense");
        WorkSpeed = ReadText(node, "work_speed");
        _gender = ReadText(node, "gender");
        _awakening = ReadBool(node, "awakening");
        _friendshipPoints = ReadText(node, "friendship_points");
        _favoriteIndex = ReadText(node, "favorite_index");
        _isRarePal = ReadBool(node, "is_rare_pal");
        _isImportedCharacter = ReadBool(node, "is_imported_character");
        _hpIv = ReadText(node, "hp_iv");
        _meleeIv = ReadText(node, "melee_iv");
        _attackIv = ReadText(node, "attack_iv");
        _defenseIv = ReadText(node, "defense_iv");
        _condensationRank = ReadText(node, "condensation_rank");
        _soulHp = ReadText(node, "soul_hp");
        _soulAttack = ReadText(node, "soul_attack");
        _soulDefense = ReadText(node, "soul_defense");
        _soulWorkSpeed = ReadText(node, "soul_work_speed");
        _passiveSkillsText = ReadArrayText(node, "passive_skills");
        _activeSkillsText = ReadArrayText(node, "active_skills");
        _masteredSkillsText = ReadArrayText(node, "mastered_skills");
        _initialPassiveSkillCount = ParseSkillText(_passiveSkillsText).Count;
        _initialActiveSkillCount = ParseSkillText(_activeSkillsText).Count;
        _initialMasteredSkillCount = ParseSkillText(_masteredSkillsText).Count;
        _workSuitabilityText = ReadObjectText(node, "work_suitability");
        InitializeWorkSuitabilities(node["work_suitability"] as JsonObject);
        ReadonlyMetadataText = node["readonly_metadata"]?.ToJsonString(
            new JsonSerializerOptions { WriteIndented = true }) ?? "{}";
    }

    public JsonObject Node { get; }
    public string InstanceId { get; }
    public string OwnerUid { get; }
    public string ContainerId { get; }
    public string SlotIndex { get; }
    public string Location { get; }
    public bool IsReadonly { get; }
    public bool IsEditable { get; }
    public string MaxHp { get; private set; }
    public string Attack { get; private set; }
    public string Defense { get; private set; }
    public string WorkSpeed { get; private set; }
    public string ReadonlyMetadataText { get; }
    public ObservableCollection<WorkSuitabilityItem> WorkSuitabilities { get; } = new();

    public bool IsSelected
    {
        get => _isSelected;
        set => Set(ref _isSelected, value);
    }

    public string Nickname
    {
        get => _nickname;
        set
        {
            if (Set(ref _nickname, value))
            {
                Raise(nameof(DisplayName));
                Raise(nameof(Summary));
            }
        }
    }

    public string CharacterId
    {
        get => _characterId;
        private set
        {
            if (Set(ref _characterId, value))
            {
                Raise(nameof(DisplayName));
                Raise(nameof(CatalogName));
                Raise(nameof(IconPath));
                Raise(nameof(Summary));
            }
        }
    }

    public string Level
    {
        get => _level;
        set
        {
            if (Set(ref _level, value))
            {
                Raise(nameof(Summary));
            }
        }
    }

    public string Exp { get => _exp; set => Set(ref _exp, value); }
    public string Hp { get => _hp; set => Set(ref _hp, value); }
    public string Gender
    {
        get => _gender;
        set
        {
            if (Set(ref _gender, value))
            {
                Raise(nameof(GenderDisplay));
            }
        }
    }
    public IReadOnlyList<string> GenderOptions { get; } = new[] { "オス", "メス" };
    public string GenderDisplay
    {
        get
        {
            int separator = Gender.LastIndexOf("::", StringComparison.Ordinal);
            string shortValue = separator >= 0 ? Gender[(separator + 2)..] : Gender;
            return shortValue.Equals("Male", StringComparison.OrdinalIgnoreCase)
                ? "オス"
                : shortValue.Equals("Female", StringComparison.OrdinalIgnoreCase)
                    ? "メス"
                    : Gender;
        }
        set
        {
            string raw = value switch
            {
                "オス" => "EPalGenderType::Male",
                "メス" => "EPalGenderType::Female",
                _ => value,
            };
            if (Set(ref _gender, raw, nameof(Gender)))
            {
                Raise();
            }
        }
    }
    public bool Awakening { get => _awakening; set => Set(ref _awakening, value); }
    public string FriendshipPoints { get => _friendshipPoints; set => Set(ref _friendshipPoints, value); }
    public string FavoriteIndex { get => _favoriteIndex; set => Set(ref _favoriteIndex, value); }
    public bool IsRarePal { get => _isRarePal; set => Set(ref _isRarePal, value); }
    public bool IsImportedCharacter { get => _isImportedCharacter; set => Set(ref _isImportedCharacter, value); }
    public string HpIv { get => _hpIv; set => Set(ref _hpIv, value); }
    public string MeleeIv { get => _meleeIv; set => Set(ref _meleeIv, value); }
    public string AttackIv { get => _attackIv; set => Set(ref _attackIv, value); }
    public string DefenseIv { get => _defenseIv; set => Set(ref _defenseIv, value); }
    public string CondensationRank { get => _condensationRank; set => Set(ref _condensationRank, value); }
    public string SoulHp { get => _soulHp; set => Set(ref _soulHp, value); }
    public string SoulAttack { get => _soulAttack; set => Set(ref _soulAttack, value); }
    public string SoulDefense { get => _soulDefense; set => Set(ref _soulDefense, value); }
    public string SoulWorkSpeed { get => _soulWorkSpeed; set => Set(ref _soulWorkSpeed, value); }
    public string PassiveSkillsText { get => _passiveSkillsText; private set => SetSkillText(ref _passiveSkillsText, value, SkillFieldKind.Passive); }
    public string ActiveSkillsText { get => _activeSkillsText; private set => SetSkillText(ref _activeSkillsText, value, SkillFieldKind.Active); }
    public string MasteredSkillsText { get => _masteredSkillsText; private set => SetSkillText(ref _masteredSkillsText, value, SkillFieldKind.Mastered); }
    public string WorkSuitabilityText { get => _workSuitabilityText; private set => Set(ref _workSuitabilityText, value); }

    public string PassiveSkillsDisplay => SkillDisplay(PassiveSkillsText, "パッシブスキルなし");
    public string ActiveSkillsDisplay => SkillDisplay(ActiveSkillsText, "装備中の技なし");
    public string MasteredSkillsDisplay => SkillDisplay(MasteredSkillsText, "習得済み技なし");
    public IReadOnlyList<string> PassiveSkillIds => GetSkillIds(SkillFieldKind.Passive);
    public IReadOnlyList<string> ActiveSkillIds => GetSkillIds(SkillFieldKind.Active);
    public IReadOnlyList<string> MasteredSkillIds => GetSkillIds(SkillFieldKind.Mastered);
    public string PassiveSkillCountText => $"{GetSkillIds(SkillFieldKind.Passive).Count} / 4件";
    public string ActiveSkillCountText => $"{GetSkillIds(SkillFieldKind.Active).Count} / 3件";
    public string MasteredSkillCountText => $"{GetSkillIds(SkillFieldKind.Mastered).Count:N0}件";
    public string WorkSuitabilityCountText => $"全{WorkSuitabilities.Count}種 / 設定範囲 0～10";
    public bool AllWorkSuitabilitiesMaxed =>
        WorkSuitabilities.Count == WorkSuitabilityCatalog.All.Count &&
        WorkSuitabilities.All(item => item.Rank == WorkSuitabilityCatalog.MaximumRank);

    public string CatalogName => _characters.TryGetValue(CharacterId, out CatalogItem? item)
        ? item.Name
        : CharacterId;

    public string DisplayName => string.IsNullOrWhiteSpace(Nickname) ? CatalogName : Nickname;

    public string Summary => $"{CatalogName}  /  レベル {Level}  /  {LocationDisplay}";

    public string LocationDisplay => Location switch
    {
        "Party" => "手持ち",
        "PalBox" => "パルボックス",
        "BaseWorker" => "拠点配置",
        "Unslotted" => "未配置",
        _ => string.IsNullOrWhiteSpace(Location) ? "所在不明" : Location,
    };

    public string IconPath => _characters.TryGetValue(CharacterId, out CatalogItem? item)
        ? item.IconPath
        : _iconResolver(null);

    public bool CanChangeCharacter => CanWrite("character_id");
    public bool CanEditNickname => CanWrite("nickname");
    public bool CanEditGender => CanWrite("gender");
    public bool CanEditLevel => CanWrite("level");
    public bool CanEditExp => CanWrite("exp");
    public bool CanEditHp => CanWrite("hp");
    public bool CanEditHpIv => CanWrite("hp_iv");
    public bool CanEditMeleeIv => CanWrite("melee_iv");
    public bool CanEditAttackIv => CanWrite("attack_iv");
    public bool CanEditDefenseIv => CanWrite("defense_iv");
    public bool CanEditCondensationRank => CanWrite("condensation_rank");
    public bool CanEditFriendshipPoints => CanWrite("friendship_points");
    public bool CanEditSoulHp => CanWrite("soul_hp");
    public bool CanEditSoulAttack => CanWrite("soul_attack");
    public bool CanEditSoulDefense => CanWrite("soul_defense");
    public bool CanEditSoulWorkSpeed => CanWrite("soul_work_speed");
    public bool CanEditFavoriteIndex => CanWrite("favorite_index");
    public bool CanEditAwakening => CanWrite("awakening");
    public bool CanEditRarePal => CanWrite("is_rare_pal");
    public bool CanEditImportedCharacter => CanWrite("is_imported_character");
    public bool CanEditPassiveSkills => CanWrite("passive_skills");
    public bool CanEditActiveSkills => CanWrite("active_skills");
    public bool CanEditMasteredSkills => CanWrite("mastered_skills");
    public bool CanEditWorkSuitability => CanWrite("work_suitability");

    public static PalViewModel FromJson(
        JsonObject node,
        IReadOnlyDictionary<string, CatalogItem> characters,
        Func<string?, string> iconResolver)
    {
        return new PalViewModel(node, characters, iconResolver);
    }

    public void ChangeCharacter(CatalogItem item)
    {
        if (!CanChangeCharacter)
        {
            throw new InvalidOperationException("このパルのキャラクターIDは変更できません。");
        }
        CharacterId = item.Id;
    }

    public IReadOnlyList<string> GetSkillIds(SkillFieldKind field)
    {
        return ParseSkillText(field switch
        {
            SkillFieldKind.Passive => PassiveSkillsText,
            SkillFieldKind.Active => ActiveSkillsText,
            SkillFieldKind.Mastered => MasteredSkillsText,
            _ => string.Empty,
        });
    }

    public void ReplaceSkillIds(SkillFieldKind field, IEnumerable<string> values, int safeLimit)
    {
        if (safeLimit < 1)
        {
            throw new ArgumentOutOfRangeException(nameof(safeLimit));
        }
        if (!CanEditSkillField(field))
        {
            throw new InvalidOperationException("このパルの該当スキル欄は変更できません。");
        }

        IReadOnlyList<string> existingValues = GetSkillIds(field);
        Dictionary<string, int> existingCounts = existingValues
            .GroupBy(SkillId.Identity, StringComparer.OrdinalIgnoreCase)
            .ToDictionary(group => group.Key, group => group.Count(), StringComparer.OrdinalIgnoreCase);
        List<string> normalized = new();
        Dictionary<string, int> proposedCounts = new(StringComparer.OrdinalIgnoreCase);
        foreach (string raw in values)
        {
            string value = raw.Trim();
            if (value.Length == 0)
            {
                continue;
            }
            string identity = SkillId.Identity(value);
            int proposedCount = proposedCounts.TryGetValue(identity, out int seen) ? seen + 1 : 1;
            proposedCounts[identity] = proposedCount;
            int preservedCount = existingCounts.TryGetValue(identity, out int existing) ? existing : 0;
            if (proposedCount > Math.Max(1, preservedCount))
            {
                throw new InvalidOperationException($"同じスキルIDを新しく重複させることはできません: {value}");
            }
            normalized.Add(value);
        }

        int originalCount = field switch
        {
            SkillFieldKind.Passive => _initialPassiveSkillCount,
            SkillFieldKind.Active => _initialActiveSkillCount,
            SkillFieldKind.Mastered => _initialMasteredSkillCount,
            _ => 0,
        };
        if (normalized.Count > safeLimit && normalized.Count > originalCount)
        {
            throw new InvalidOperationException($"安全上限は{safeLimit:N0}件です。既存の上限超過値は保持できますが、新しく増やせません。");
        }

        string text = string.Join(Environment.NewLine, normalized);
        switch (field)
        {
            case SkillFieldKind.Passive:
                PassiveSkillsText = text;
                break;
            case SkillFieldKind.Active:
                ActiveSkillsText = text;
                break;
            case SkillFieldKind.Mastered:
                MasteredSkillsText = text;
                break;
        }
    }

    private bool CanEditSkillField(SkillFieldKind field) => field switch
    {
        SkillFieldKind.Passive => CanEditPassiveSkills,
        SkillFieldKind.Active => CanEditActiveSkills,
        SkillFieldKind.Mastered => CanEditMasteredSkills,
        _ => false,
    };

    private void SetSkillText(ref string storage, string value, SkillFieldKind field)
    {
        if (!Set(ref storage, value, field switch
        {
            SkillFieldKind.Passive => nameof(PassiveSkillsText),
            SkillFieldKind.Active => nameof(ActiveSkillsText),
            SkillFieldKind.Mastered => nameof(MasteredSkillsText),
            _ => null,
        }))
        {
            return;
        }
        Raise(field switch
        {
            SkillFieldKind.Passive => nameof(PassiveSkillsDisplay),
            SkillFieldKind.Active => nameof(ActiveSkillsDisplay),
            SkillFieldKind.Mastered => nameof(MasteredSkillsDisplay),
            _ => null,
        });
        Raise(field switch
        {
            SkillFieldKind.Passive => nameof(PassiveSkillIds),
            SkillFieldKind.Active => nameof(ActiveSkillIds),
            SkillFieldKind.Mastered => nameof(MasteredSkillIds),
            _ => null,
        });
        Raise(field switch
        {
            SkillFieldKind.Passive => nameof(PassiveSkillCountText),
            SkillFieldKind.Active => nameof(ActiveSkillCountText),
            SkillFieldKind.Mastered => nameof(MasteredSkillCountText),
            _ => null,
        });
    }

    private void InitializeWorkSuitabilities(JsonObject? source)
    {
        HashSet<string> knownIds = WorkSuitabilityCatalog.All
            .Select(item => item.Id)
            .ToHashSet(StringComparer.OrdinalIgnoreCase);
        if (source is not null)
        {
            foreach ((string key, JsonNode? value) in source)
            {
                if (!knownIds.Contains(key))
                {
                    _unknownWorkSuitabilities[key] = value?.DeepClone();
                }
            }
        }

        bool editable = CanEditWorkSuitability;
        foreach (WorkSuitabilityDefinition definition in WorkSuitabilityCatalog.All)
        {
            KeyValuePair<string, JsonNode?> existing = source?.FirstOrDefault(pair =>
                string.Equals(pair.Key, definition.Id, StringComparison.OrdinalIgnoreCase)) ?? default;
            bool existed = existing.Key is not null;
            int rank = existed && TryReadWorkSuitabilityRank(existing.Value, out int parsed)
                ? parsed
                : WorkSuitabilityCatalog.MinimumRank;
            WorkSuitabilityItem item = new(
                definition,
                rank,
                editable,
                existed,
                existed ? existing.Key : definition.Id);
            item.PropertyChanged += WorkSuitability_PropertyChanged;
            WorkSuitabilities.Add(item);
        }
        RefreshWorkSuitabilityText();
    }

    private void WorkSuitability_PropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName != nameof(WorkSuitabilityItem.Rank))
        {
            return;
        }
        RefreshWorkSuitabilityText();
        Raise(nameof(AllWorkSuitabilitiesMaxed));
    }

    private void RefreshWorkSuitabilityText()
    {
        WorkSuitabilityText = BuildWorkSuitabilityObject().ToJsonString(
            new JsonSerializerOptions { WriteIndented = true });
    }

    private JsonObject BuildWorkSuitabilityObject()
    {
        JsonObject result = new();
        foreach (WorkSuitabilityItem item in WorkSuitabilities)
        {
            result[item.SourceKey] = item.Rank;
        }
        foreach ((string key, JsonNode? value) in _unknownWorkSuitabilities)
        {
            if (!result.ContainsKey(key))
            {
                result[key] = value?.DeepClone();
            }
        }
        return result;
    }

    private static bool TryReadWorkSuitabilityRank(JsonNode? node, out int rank)
    {
        rank = 0;
        if (node is not JsonValue value)
        {
            return false;
        }
        if (value.TryGetValue<int>(out rank))
        {
            return true;
        }
        if (value.TryGetValue<long>(out long longValue) &&
            longValue >= int.MinValue && longValue <= int.MaxValue)
        {
            rank = (int)longValue;
            return true;
        }
        return false;
    }

    private void WriteWorkSuitability()
    {
        if (!CanWrite("work_suitability") ||
            !WorkSuitabilities.Any(item => item.IsDirty))
        {
            return;
        }
        Node["work_suitability"] = BuildWorkSuitabilityObject();
    }

    public void ApplyDerivedStats(JsonObject? values)
    {
        if (values is null)
        {
            return;
        }
        MaxHp = ReadText(values, "max_hp");
        Attack = ReadText(values, "attack");
        Defense = ReadText(values, "defense");
        WorkSpeed = ReadText(values, "work_speed");
        Raise(nameof(MaxHp));
        Raise(nameof(Attack));
        Raise(nameof(Defense));
        Raise(nameof(WorkSpeed));
    }

    public void ApplyToNode()
    {
        if (!IsEditable)
        {
            return;
        }
        WriteString("nickname", Nickname, allowEmpty: true);
        WriteString("character_id", CharacterId);
        WriteInteger("level", Level);
        WriteInteger("exp", Exp);
        WriteDecimal("hp", Hp);
        WriteString("gender", Gender);
        WriteOptionalBoolean("awakening", Awakening);
        WriteInteger("friendship_points", FriendshipPoints);
        WriteInteger("favorite_index", FavoriteIndex);
        WriteBoolean("is_rare_pal", IsRarePal);
        WriteBoolean("is_imported_character", IsImportedCharacter);
        WriteInteger("hp_iv", HpIv);
        WriteInteger("melee_iv", MeleeIv);
        WriteInteger("attack_iv", AttackIv);
        WriteInteger("defense_iv", DefenseIv);
        WriteInteger("condensation_rank", CondensationRank);
        WriteInteger("soul_hp", SoulHp);
        WriteInteger("soul_attack", SoulAttack);
        WriteInteger("soul_defense", SoulDefense);
        WriteInteger("soul_work_speed", SoulWorkSpeed);
        WriteArray("passive_skills", PassiveSkillsText);
        WriteArray("active_skills", ActiveSkillsText);
        WriteArray("mastered_skills", MasteredSkillsText);
        WriteWorkSuitability();
    }

    private bool CanWrite(string field)
    {
        return IsEditable &&
            !_readonlyFields.Contains(field) &&
            (Node.ContainsKey(field) || CreatableFields.Contains(field));
    }

    private void WriteString(string field, string value, bool allowEmpty = false)
    {
        if (!CanWrite(field) || (!allowEmpty && string.IsNullOrWhiteSpace(value)))
        {
            return;
        }
        Node[field] = value;
    }

    private void WriteInteger(string field, string text)
    {
        if (!CanWrite(field))
        {
            return;
        }
        if (string.IsNullOrWhiteSpace(text))
        {
            if (Node.ContainsKey(field))
            {
                throw new FormatException($"{field}は空欄にできません");
            }
            return;
        }
        if (!long.TryParse(text.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out long value) &&
            !long.TryParse(text.Trim(), NumberStyles.Integer, CultureInfo.CurrentCulture, out value))
        {
            throw new FormatException($"{field}には整数を入力してください: {text}");
        }
        Node[field] = value;
    }

    private void WriteDecimal(string field, string text)
    {
        if (!CanWrite(field))
        {
            return;
        }
        if (string.IsNullOrWhiteSpace(text))
        {
            if (Node.ContainsKey(field))
            {
                throw new FormatException($"{field}は空欄にできません");
            }
            return;
        }
        if (!decimal.TryParse(text.Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out decimal value) &&
            !decimal.TryParse(text.Trim(), NumberStyles.Float, CultureInfo.CurrentCulture, out value))
        {
            throw new FormatException($"{field}には数値を入力してください: {text}");
        }
        Node[field] = value;
    }

    private void WriteBoolean(string field, bool value)
    {
        if (CanWrite(field))
        {
            Node[field] = value;
        }
    }

    private void WriteOptionalBoolean(string field, bool value)
    {
        if (!CanWrite(field))
        {
            return;
        }

        // Optional Palworld fields must retain their source shape on a no-op
        // round trip.  In particular, treating a missing/null Awakening value
        // as false in the checkbox must not invent a new `false` property.
        // Once the field has been materialized as a bool (either by the save or
        // by setting it to true here), writing false remains possible.
        bool hasMaterializedBoolean =
            Node[field] is JsonValue current && current.TryGetValue<bool>(out _);
        if (value || hasMaterializedBoolean)
        {
            Node[field] = value;
        }
    }

    private void WriteArray(string field, string text)
    {
        if (!CanWrite(field))
        {
            return;
        }
        string[] values = text
            .Split(new[] { '\r', '\n', ',' }, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
            .Where(value => value.Length > 0)
            .ToArray();
        JsonArray array = new();
        foreach (string value in values)
        {
            array.Add(value);
        }
        Node[field] = array;
    }

    private void WriteObject(string field, string text)
    {
        if (!CanWrite(field) || string.IsNullOrWhiteSpace(text))
        {
            return;
        }
        JsonNode? parsed = JsonNode.Parse(text);
        if (parsed is not JsonObject)
        {
            throw new FormatException("作業適性はJSONオブジェクト形式で入力してください。");
        }
        Node[field] = parsed;
    }

    private static string ReadText(JsonObject node, string key)
    {
        JsonNode? value = node[key];
        if (value is null)
        {
            return string.Empty;
        }
        if (value is JsonValue jsonValue && jsonValue.TryGetValue<string>(out string? text))
        {
            return text ?? string.Empty;
        }
        return value.ToJsonString().Trim('"');
    }

    private static bool ReadBool(JsonObject node, string key)
    {
        JsonNode? value = node[key];
        return value is JsonValue jsonValue && jsonValue.TryGetValue<bool>(out bool result) && result;
    }

    private static string ReadArrayText(JsonObject node, string key)
    {
        return node[key] is JsonArray array
            ? string.Join(Environment.NewLine, array.Select(value => value?.GetValue<string>()).Where(value => !string.IsNullOrWhiteSpace(value)))
            : string.Empty;
    }

    private static IReadOnlyList<string> ParseSkillText(string text)
    {
        return text
            .Split(new[] { '\r', '\n', ',' }, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
            .Where(value => value.Length > 0)
            .ToArray();
    }

    private static string SkillDisplay(string text, string emptyText)
    {
        IReadOnlyList<string> values = ParseSkillText(text);
        return values.Count == 0
            ? emptyText
            : string.Join(Environment.NewLine, values.Select(value => $"・{value}"));
    }

    private static string ReadObjectText(JsonObject node, string key)
    {
        return node[key] is JsonObject objectValue
            ? objectValue.ToJsonString(new JsonSerializerOptions { WriteIndented = true })
            : string.Empty;
    }
}

public sealed class PalPage : ObservableCollection<PalViewModel>
{
}
