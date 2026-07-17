using System.IO;
using System.Globalization;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Data;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace PalworldUIDPalEditor.Wpf;

internal static class LayoutSmokeRunner
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true,
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    private sealed class ClosedComboAudit
    {
        public HashSet<string> ValidatedIds { get; } = new(StringComparer.Ordinal);
        public double MinimumContrast { get; set; } = double.PositiveInfinity;
    }

    private sealed class SelectedTabAudit
    {
        public HashSet<string> ValidatedHeaders { get; } = new(StringComparer.Ordinal);
        public double MinimumContrast { get; set; } = double.PositiveInfinity;
    }

    private sealed class NumericInputAudit
    {
        public HashSet<string> ValidatedIds { get; } = new(StringComparer.Ordinal);
        public double MinimumContrast { get; set; } = double.PositiveInfinity;
    }

    public static async Task<int> RunAsync(MainWindow window, string outputDirectory)
    {
        Directory.CreateDirectory(outputDirectory);
        List<string> issues = new();
        int numericGuardFailures = InspectNumericGuardRules(issues);
        (string backendVersion, string backendCatalogId, int backendCharacterCount, string japaneseSample) =
            await ValidateBackendProtocolAsync();
        IReadOnlyList<CatalogItem> catalog = CreateCatalog();
        UiCatalogResponse skillCatalog = CreateSkillCatalog(catalog);
        IReadOnlyDictionary<string, CatalogItem> characters = catalog.ToDictionary(
            item => item.Id,
            StringComparer.OrdinalIgnoreCase);
        List<PalViewModel> pals = Enumerable.Range(0, 12)
            .Select(index => CreatePal(index, characters))
            .ToList();
        PalViewModel alphaConversionPal = CreatePal(0, characters);
        alphaConversionPal.IsRarePal = true;
        if (!MainWindow.TryResolveAlphaVariant(
                skillCatalog,
                alphaConversionPal.CharacterId,
                out CatalogItem alphaCharacter))
        {
            issues.Add("alpha-conversion: 通常パルの対応アルファ個体IDを解決できません");
        }
        else
        {
            alphaConversionPal.ChangeCharacter(alphaCharacter);
            alphaConversionPal.IsRarePal = false;
            alphaConversionPal.ApplyToNode();
            if (!string.Equals(
                    alphaConversionPal.Node["character_id"]?.GetValue<string>(),
                    alphaCharacter.Id,
                    StringComparison.Ordinal) ||
                alphaConversionPal.Node["is_rare_pal"]?.GetValue<bool>() != false)
            {
                issues.Add("alpha-conversion: CharacterIDまたはラッキー解除をJSONへ保存できません");
            }
        }
        if (!MainWindow.TryResolveAlphaVariant(
                skillCatalog,
                "bOsS_sHeEpBaLl",
                out CatalogItem caseInsensitiveAlpha) ||
            !string.Equals(caseInsensitiveAlpha.Id, "Boss_SheepBall", StringComparison.Ordinal))
        {
            issues.Add("alpha-conversion: BOSS_ IDの大小文字を安全に解決できません");
        }
        if (MainWindow.TryResolveAlphaVariant(
                skillCatalog,
                "BOSS_KingWhale_otomo",
                out _))
        {
            issues.Add("alpha-conversion: 特殊BOSSを通常パルとして変換候補にしました");
        }
        if (!MainWindow.TryResolveBaseOptimizationPassives(
                skillCatalog,
                out IReadOnlyList<string> baseOptimizationPassives) ||
            !baseOptimizationPassives.SequenceEqual(
                new[] { "CraftSpeed_up3", "Rare", "CraftSpeed_up2", "CraftSpeed_up1" },
                StringComparer.Ordinal))
        {
            issues.Add("base-optimization: 監査済みの拠点用パッシブ4種を解決できません");
        }
        else
        {
            PalViewModel baseOptimizationPal = CreatePal(0, characters);
            baseOptimizationPal.ReplaceSkillIds(
                SkillFieldKind.Passive,
                baseOptimizationPassives,
                safeLimit: 4);
            baseOptimizationPal.ApplyToNode();
            IReadOnlyList<string> savedPassives =
                (baseOptimizationPal.Node["passive_skills"] as JsonArray)?
                    .Select(item => item?.GetValue<string>() ?? string.Empty)
                    .ToArray()
                ?? Array.Empty<string>();
            if (!savedPassives.SequenceEqual(baseOptimizationPassives, StringComparer.Ordinal))
            {
                issues.Add("base-optimization: パッシブ4種を指定順でJSONへ保存できません");
            }
        }
        if (!MainWindow.TryResolveFarmOptimizationPassives(
                skillCatalog,
                out IReadOnlyList<string> farmOptimizationPassives) ||
            !farmOptimizationPassives.SequenceEqual(
                new[]
                {
                    "PAL_Sanity_Down_2",
                    "PAL_FullStomach_Down_2",
                    "PAL_Sanity_Down_1",
                    "PAL_FullStomach_Down_1",
                },
                StringComparer.Ordinal))
        {
            issues.Add("farm-optimization: 監査済みの牧場用パッシブ4種を解決できません");
        }
        else
        {
            PalViewModel farmOptimizationPal = CreatePal(0, characters);
            farmOptimizationPal.ReplaceSkillIds(
                SkillFieldKind.Passive,
                farmOptimizationPassives,
                safeLimit: 4);
            farmOptimizationPal.ApplyToNode();
            IReadOnlyList<string> savedPassives =
                (farmOptimizationPal.Node["passive_skills"] as JsonArray)?
                    .Select(item => item?.GetValue<string>() ?? string.Empty)
                    .ToArray()
                ?? Array.Empty<string>();
            if (!savedPassives.SequenceEqual(farmOptimizationPassives, StringComparer.Ordinal))
            {
                issues.Add("farm-optimization: パッシブ4種を指定順でJSONへ保存できません");
            }

            // This Pal is outside the first page at every supported window size.
            // Verify that pagination never changes the model-to-JSON path.
            PalViewModel pageOutsideFarmPal = pals[^1];
            pageOutsideFarmPal.ReplaceSkillIds(
                SkillFieldKind.Passive,
                farmOptimizationPassives,
                safeLimit: 4);
            pageOutsideFarmPal.ApplyToNode();
            IReadOnlyList<string> pageOutsideSavedPassives =
                (pageOutsideFarmPal.Node["passive_skills"] as JsonArray)?
                    .Select(item => item?.GetValue<string>() ?? string.Empty)
                    .ToArray()
                ?? Array.Empty<string>();
            if (!pageOutsideSavedPassives.SequenceEqual(farmOptimizationPassives, StringComparer.Ordinal))
            {
                issues.Add("farm-optimization: ページ外のパルのパッシブをJSONへ保存できません");
            }
        }
        if (!MainWindow.TryResolveMovementOptimizationPassives(
                skillCatalog,
                out IReadOnlyList<string> movementOptimizationPassives) ||
            !movementOptimizationPassives.SequenceEqual(
                new[] { "Legend", "MoveSpeed_up_3", "MoveSpeed_up_2", "MoveSpeed_up_1" },
                StringComparer.Ordinal))
        {
            issues.Add("movement-optimization: requested four-passive preset could not be resolved");
        }
        else
        {
            PalViewModel movementOptimizationPal = CreatePal(1, characters);
            movementOptimizationPal.ReplaceSkillIds(
                SkillFieldKind.Passive,
                movementOptimizationPassives,
                safeLimit: 4);
            movementOptimizationPal.ApplyToNode();
            IReadOnlyList<string> savedPassives =
                (movementOptimizationPal.Node["passive_skills"] as JsonArray)?
                    .Select(item => item?.GetValue<string>() ?? string.Empty)
                    .ToArray()
                ?? Array.Empty<string>();
            if (!savedPassives.SequenceEqual(movementOptimizationPassives, StringComparer.Ordinal))
            {
                issues.Add("movement-optimization: requested order was not retained in JSON");
            }
        }
        if (!MainWindow.TryResolveCombatOptimizationCorePassives(
                skillCatalog,
                out IReadOnlyList<string> combatOptimizationCore) ||
            !combatOptimizationCore.SequenceEqual(
                new[] { "PAL_ALLAttack_up3", "Noukin", "CoolTimeReduction_Up_1" },
                StringComparer.Ordinal))
        {
            issues.Add("combat-optimization: sustained-attack core could not be resolved");
        }
        IReadOnlyList<string> protectedPassiveIds = MainWindow.FindProtectedPassiveSkillIds(
            skillCatalog,
            new[] { "CraftSpeed_up2", "FuturePassive" });
        if (!protectedPassiveIds.SequenceEqual(new[] { "FuturePassive" }, StringComparer.Ordinal))
        {
            issues.Add("base-optimization: 未知または保護対象の既存パッシブを検出できません");
        }

        foreach ((string sourceShape, bool preserveNull) in new[]
        {
            ("awakening-missing", false),
            ("awakening-null", true),
        })
        {
            JsonObject optionalAwakeningNode =
                (JsonObject)CreatePal(0, characters).Node.DeepClone();
            if (preserveNull)
            {
                optionalAwakeningNode["awakening"] = null;
            }
            else
            {
                optionalAwakeningNode.Remove("awakening");
            }
            PalViewModel optionalAwakeningPal = PalViewModel.FromJson(
                optionalAwakeningNode,
                characters,
                _ => string.Empty);
            if (optionalAwakeningPal.Awakening)
            {
                issues.Add($"{sourceShape}: 欠損/nullを画面モデルがtrueとして読み込みました");
            }

            optionalAwakeningPal.ApplyToNode();
            bool sourceShapePreserved = preserveNull
                ? optionalAwakeningNode.ContainsKey("awakening") &&
                  optionalAwakeningNode["awakening"] is null
                : !optionalAwakeningNode.ContainsKey("awakening");
            if (!sourceShapePreserved)
            {
                issues.Add($"{sourceShape}: 未変更のfalseで元JSON形状を保持できません");
            }

            optionalAwakeningPal.Awakening = true;
            optionalAwakeningPal.ApplyToNode();
            if (optionalAwakeningNode["awakening"] is not JsonValue enabledAwakening ||
                !enabledAwakening.TryGetValue<bool>(out bool enabledValue) ||
                !enabledValue)
            {
                issues.Add($"{sourceShape}: trueへの変更時に覚醒フィールドを作成できません");
            }

            optionalAwakeningPal.Awakening = false;
            optionalAwakeningPal.ApplyToNode();
            if (optionalAwakeningNode["awakening"] is not JsonValue disabledAwakening ||
                !disabledAwakening.TryGetValue<bool>(out bool disabledValue) ||
                disabledValue)
            {
                issues.Add($"{sourceShape}: 作成後の覚醒フィールドをfalseへ戻せません");
            }
        }

        PalViewModel emptyIntegerPal = CreatePal(0, characters);
        emptyIntegerPal.Level = string.Empty;
        try
        {
            emptyIntegerPal.ApplyToNode();
            issues.Add("bounded-numeric-empty: 既存整数欄の空欄を保存前に拒否しません");
        }
        catch (FormatException)
        {
            // Expected: empty is allowed while typing, never at save time.
        }
        PalViewModel emptyDecimalPal = CreatePal(0, characters);
        emptyDecimalPal.Hp = string.Empty;
        try
        {
            emptyDecimalPal.ApplyToNode();
            issues.Add("bounded-numeric-empty: 既存小数欄の空欄を保存前に拒否しません");
        }
        catch (FormatException)
        {
            // Expected.
        }
        PalViewModel maximizedWorkPal = pals[0];
        if (maximizedWorkPal.WorkSuitabilities.Count != WorkSuitabilityCatalog.All.Count ||
            !maximizedWorkPal.AllWorkSuitabilitiesMaxed)
        {
            issues.Add("work-suitability: 最強化JSONの全13種=10を画面モデルへ反映できません");
        }
        maximizedWorkPal.ApplyToNode();
        if (maximizedWorkPal.Node["work_suitability"] is not JsonObject savedWork ||
            savedWork.Count != WorkSuitabilityCatalog.All.Count ||
            savedWork.Any(pair => pair.Value?.GetValue<int>() != WorkSuitabilityCatalog.MaximumRank))
        {
            issues.Add("work-suitability: 全13種=10をJSONへ保存できません");
        }
        PalViewModel editedWorkPal = pals[1];
        WorkSuitabilityItem watering = editedWorkPal.WorkSuitabilities.Single(item => item.Id == "Watering");
        watering.Rank = 5;
        editedWorkPal.ApplyToNode();
        if (editedWorkPal.Node["work_suitability"] is not JsonObject editedWork ||
            editedWork.Count != WorkSuitabilityCatalog.All.Count ||
            editedWork["Watering"]?.GetValue<int>() != 5)
        {
            issues.Add("work-suitability: 個別の0～10選択値を13種JSONへ反映できません");
        }
        try
        {
            watering.Rank = WorkSuitabilityCatalog.MaximumRank + 1;
            issues.Add("work-suitability: 11以上の不正値を画面モデルが拒否しません");
        }
        catch (ArgumentOutOfRangeException)
        {
            // Expected: the picker contract is strictly 0..10.
        }
        PalViewModel unchangedWorkPal = pals[2];
        JsonNode? unchangedWorkNode = unchangedWorkPal.Node["work_suitability"];
        string unchangedWorkJson = unchangedWorkNode?.ToJsonString() ?? string.Empty;
        unchangedWorkPal.ApplyToNode();
        if (!ReferenceEquals(unchangedWorkNode, unchangedWorkPal.Node["work_suitability"]) ||
            unchangedWorkPal.Node["work_suitability"]?.ToJsonString() != unchangedWorkJson)
        {
            issues.Add("work-suitability: 未変更の元JSON構造を保持できません");
        }
        PalViewModel absentWorkPal = pals[4];
        absentWorkPal.ApplyToNode();
        if (absentWorkPal.Node.ContainsKey("work_suitability"))
        {
            issues.Add("work-suitability: 未変更なのに欠損フィールドを新規作成しました");
        }
        absentWorkPal.WorkSuitabilities.Single(item => item.Id == "OilExtraction").Rank = 6;
        absentWorkPal.ApplyToNode();
        if (absentWorkPal.Node["work_suitability"] is not JsonObject createdWork ||
            createdWork.Count != WorkSuitabilityCatalog.All.Count ||
            createdWork["OilExtraction"]?.GetValue<int>() != 6)
        {
            issues.Add("work-suitability: 初回編集時だけ全13種をstageできません");
        }
        window.LoadLayoutSmokeData(pals, skillCatalog);
        // Compact typed catalog loading makes the smoke runner reach its first
        // bitmap much earlier than before. Give the desktop compositor two
        // explicit render passes before the first popup capture; this delay is
        // test-only and never runs in the normal application.
        await PresentAsync(window);
        await Task.Delay(750);
        await PresentAsync(window);
        WarmUpRenderTargetBitmap(window);
        await PresentAsync(window);
        int iconFilesFound = catalog.Count(item => File.Exists(item.IconPath));
        if (iconFilesFound != catalog.Count)
        {
            issues.Add($"実パルアイコンが不足しています ({iconFilesFound}/{catalog.Count})");
        }

        List<object> cases = new();
        Dictionary<string, ClosedComboAudit> closedComboAudits = new(StringComparer.Ordinal)
        {
            ["light"] = new ClosedComboAudit(),
            ["dark"] = new ClosedComboAudit(),
        };
        Dictionary<string, SelectedTabAudit> selectedTabAudits = new(StringComparer.Ordinal)
        {
            ["light"] = new SelectedTabAudit(),
            ["dark"] = new SelectedTabAudit(),
        };
        Dictionary<string, NumericInputAudit> numericInputAudits = new(StringComparer.Ordinal)
        {
            ["light"] = new NumericInputAudit(),
            ["dark"] = new NumericInputAudit(),
        };
        HashSet<string> palPickerThemesValidated = new(StringComparer.Ordinal);
        HashSet<string> skillPickerFrameThemesValidated = new(StringComparer.Ordinal);
        HashSet<string> toolTipThemesValidated = new(StringComparer.Ordinal);
        HashSet<string> duplicateCountThemesValidated = new(StringComparer.Ordinal);
        HashSet<string> bulkDeleteThemesValidated = new(StringComparer.Ordinal);
        HashSet<string> saveConfirmationThemesValidated = new(StringComparer.Ordinal);
        HashSet<string> busyOverlayThemesValidated = new(StringComparer.Ordinal);
        double palPickerEdgeMinimumMatch = 1.0;
        double duplicateCountEdgeMinimumMatch = 1.0;
        double bulkDeleteEdgeMinimumMatch = 1.0;
        double saveConfirmationEdgeMinimumMatch = 1.0;
        double toolTipMinimumContrast = double.PositiveInfinity;
        double busyOverlayMinimumContrast = double.PositiveInfinity;
        int palPickerVisibleScrollbars = 0;
        int bulkDeleteVisibleScrollbars = 0;
        int skillPickerVisibleHorizontalScrollbars = 0;
        string? captureUnavailableReason = null;
        int renderedImageCount = 0;
        double Capture(
            FrameworkElement target,
            string path,
            double scale,
            double minimumOpaqueCoverage = 0.90)
        {
            if (captureUnavailableReason is not null)
            {
                return double.NaN;
            }
            try
            {
                double edgeMatch = Render(target, path, scale, minimumOpaqueCoverage);
                renderedImageCount++;
                return edgeMatch;
            }
            catch (Exception exception)
            {
                // Layout inspection remains useful in headless/locked desktop
                // sessions where WPF cannot provide raster pixels.  Record this
                // explicitly and never leave transparent PNGs that look valid.
                captureUnavailableReason = exception.Message;
                TryDelete(path);
                return double.NaN;
            }
        }
        foreach ((bool light, string themeName, string themeKey) in new[]
        {
            (true, "Windowsライト", "light"),
            (false, "Windowsダーク", "dark"),
        })
        {
            ThemeManager.Apply(window, light);
            await PresentAsync(window);
            issues.AddRange(InspectAlphaConversionButton(
                window,
                $"{themeKey}-alpha-conversion"));
            issues.AddRange(InspectBaseOptimizationButton(
                window,
                $"{themeKey}-base-optimization"));
            issues.AddRange(InspectFarmOptimizationButton(
                window,
                $"{themeKey}-farm-optimization"));
            issues.AddRange(InspectMovementOptimizationButton(
                window,
                $"{themeKey}-movement-optimization"));
            issues.AddRange(InspectCombatOptimizationButton(
                window,
                $"{themeKey}-combat-optimization"));
            issues.AddRange(InspectOptimizationButtonGrid(
                window,
                $"{themeKey}-optimization-grid"));
            issues.AddRange(await InspectUserSelectorAsync(
                window,
                themeKey,
                popup =>
                {
                    _ = Capture(
                        popup,
                        Path.Combine(outputDirectory, $"combo-users-{themeKey}-100.png"),
                        1.0);
                }));
            window.Width = 1100d;
            window.Height = 700d;
            window.SetLayoutSmokeBusyState(
                "所有パル198体を高速読込しています。長い処理名でもカード内で折り返して表示します…");
            await PresentAsync(window);
            string busyPrefix = $"busy-overlay-{themeKey}";
            List<string> busyIssues = InspectBusyOverlay(
                window,
                busyPrefix,
                out double busyContrast);
            issues.AddRange(busyIssues);
            busyOverlayMinimumContrast = Math.Min(
                busyOverlayMinimumContrast,
                busyContrast);
            FrameworkElement busyCaptureTarget =
                window.FindName("BusyOverlay") as FrameworkElement ?? window;
            _ = Capture(
                busyCaptureTarget,
                Path.Combine(outputDirectory, $"busy-overlay-{themeKey}-minimum-100.png"),
                1.0);
            if (busyIssues.Count == 0 && busyContrast >= 4.5)
            {
                busyOverlayThemesValidated.Add(themeKey);
            }
            window.ClearLayoutSmokeBusyState();
            await PresentAsync(window);
            foreach ((double width, double height, string sizeName) in new[]
            {
                (1100d, 700d, "minimum"),
                (1366d, 768d, "compact"),
                (1500d, 900d, "default"),
            })
            {
                window.Width = width;
                window.Height = height;
                await PresentAsync(window);
                issues.AddRange(InspectPagedPalList(
                    window,
                    $"{themeKey}-{sizeName}-pal-list",
                    minimumVisiblePals: sizeName == "default" ? 8 : 5));
                TabControl? tabs = Descendants<TabControl>(window).FirstOrDefault();
                if (tabs is null)
                {
                    issues.Add($"{themeName}/{sizeName}: 編集タブが見つかりません");
                    continue;
                }

                for (int tabIndex = 0; tabIndex < tabs.Items.Count; tabIndex++)
                {
                    tabs.SelectedIndex = tabIndex;
                    await PresentAsync(window);
                    string prefix = $"{themeKey}-{sizeName}-tab{tabIndex + 1}";
                    List<string> caseIssues = Inspect(
                        window,
                        prefix,
                        closedComboAudits[themeKey],
                        selectedTabAudits[themeKey],
                        numericInputAudits[themeKey]);
                    issues.AddRange(caseIssues);
                    cases.Add(new
                    {
                        theme = themeName,
                        size = sizeName,
                        width = window.ActualWidth,
                        height = window.ActualHeight,
                        tab = tabIndex,
                        issues = caseIssues,
                    });
                    if (sizeName == "minimum" || sizeName == "default")
                    {
                        Capture(window, Path.Combine(outputDirectory, $"{prefix}-100.png"), 1.0);
                        if (tabIndex == 0)
                        {
                            Capture(window, Path.Combine(outputDirectory, $"{prefix}-125.png"), 1.25);
                            Capture(window, Path.Combine(outputDirectory, $"{prefix}-150.png"), 1.5);
                            Capture(window, Path.Combine(outputDirectory, $"{prefix}-200.png"), 2.0);
                        }
                    }
                }
            }
        }

        HashSet<string> expectedClosedComboIds = new(StringComparer.Ordinal)
        {
            "WorldSelector",
            "UserSelector",
            "LocationSelector",
            "GenderSelector",
        };
        expectedClosedComboIds.UnionWith(WorkSuitabilityCatalog.All.Select(
            definition => $"WorkSuitabilityRank:{definition.Id}"));
        foreach ((string themeKey, ClosedComboAudit audit) in closedComboAudits)
        {
            if (!audit.ValidatedIds.SetEquals(expectedClosedComboIds))
            {
                IEnumerable<string> missing = expectedClosedComboIds
                    .Except(audit.ValidatedIds, StringComparer.Ordinal)
                    .OrderBy(value => value, StringComparer.Ordinal);
                issues.Add(
                    $"{themeKey}-closed-combo: 閉じた選択欄の検証が不足しています: " +
                    string.Join(", ", missing));
            }
            if (!double.IsFinite(audit.MinimumContrast) || audit.MinimumContrast < 4.5)
            {
                issues.Add(
                    $"{themeKey}-closed-combo: 最小文字コントラストが不足しています " +
                    $"({audit.MinimumContrast:F2}:1)");
            }
        }

        HashSet<string> expectedSelectedTabHeaders = new(StringComparer.Ordinal)
        {
            "基本",
            "成長・強化",
            "スキル",
            "作業・所有",
            "差分・ログ",
        };
        foreach ((string themeKey, SelectedTabAudit audit) in selectedTabAudits)
        {
            if (!audit.ValidatedHeaders.SetEquals(expectedSelectedTabHeaders))
            {
                IEnumerable<string> missing = expectedSelectedTabHeaders
                    .Except(audit.ValidatedHeaders, StringComparer.Ordinal)
                    .OrderBy(value => value, StringComparer.Ordinal);
                issues.Add(
                    $"{themeKey}-selected-tab: 選択タブ見出しの検証が不足しています: " +
                    string.Join(", ", missing));
            }
            if (!double.IsFinite(audit.MinimumContrast) || audit.MinimumContrast < 4.5)
            {
                issues.Add(
                    $"{themeKey}-selected-tab: 文字コントラストが不足しています " +
                    $"({audit.MinimumContrast:F2}:1)");
            }
        }

        foreach ((bool light, string themeKey) in new[]
        {
            (true, "light"),
            (false, "dark"),
        })
        {
            ThemeManager.Apply(window, light);
            await PresentAsync(window);

            PalPickerWindow picker = new(catalog.Concat(catalog).Take(8), catalog[0].Id)
            {
                ShowActivated = false,
                ShowInTaskbar = false,
                Topmost = true,
                Left = SystemParameters.WorkArea.Left,
                Top = SystemParameters.WorkArea.Top,
            };
            picker.Show();
            ThemeManager.Apply(picker, light);
            await PresentAsync(picker);
            string pickerPrefix = $"pal-picker-{themeKey}";
            List<string> pickerIssues = Inspect(picker, pickerPrefix);
            int visibleScrollbars = Descendants<ScrollBar>(picker)
                .Count(scrollbar =>
                    scrollbar.IsVisible &&
                    scrollbar.ActualWidth > 0 &&
                    scrollbar.ActualHeight > 0);
            palPickerVisibleScrollbars += visibleScrollbars;
            if (visibleScrollbars != 0)
            {
                pickerIssues.Add($"{pickerPrefix}: 予期しないスクロールバーが表示されています ({visibleScrollbars})");
            }
            issues.AddRange(pickerIssues);
            double edgeMatch = Capture(
                picker,
                Path.Combine(outputDirectory, $"pal-picker-{themeKey}-100.png"),
                1.0);
            _ = Capture(
                picker,
                Path.Combine(outputDirectory, $"pal-picker-{themeKey}-200.png"),
                2.0);
            if (double.IsFinite(edgeMatch))
            {
                palPickerEdgeMinimumMatch = Math.Min(palPickerEdgeMinimumMatch, edgeMatch);
            }
            if (pickerIssues.Count == 0 && double.IsFinite(edgeMatch) && edgeMatch >= 0.995)
            {
                palPickerThemesValidated.Add(themeKey);
            }

            ToolTip toolTip = new()
            {
                Content = "長い説明文も暗い配色で読みやすく表示されます。",
                PlacementTarget = picker,
                Placement = PlacementMode.Center,
                HorizontalOffset = 220,
                VerticalOffset = 80,
                IsOpen = true,
            };
            await PresentAsync(picker);
            List<string> toolTipIssues = InspectThemedToolTip(
                toolTip,
                $"pal-picker-tooltip-{themeKey}",
                out double toolTipContrast);
            issues.AddRange(toolTipIssues);
            toolTipMinimumContrast = Math.Min(toolTipMinimumContrast, toolTipContrast);
            Border? toolTipChrome = toolTip.Template.FindName(
                "ToolTipChrome",
                toolTip) as Border;
            double toolTipCapture = toolTipChrome is null
                ? double.NaN
                : Capture(
                    toolTipChrome,
                    Path.Combine(outputDirectory, $"pal-picker-tooltip-{themeKey}-100.png"),
                    1.0,
                    0.80);
            if (toolTipIssues.Count == 0 &&
                toolTipContrast >= 4.5 &&
                double.IsFinite(toolTipCapture))
            {
                toolTipThemesValidated.Add(themeKey);
            }
            toolTip.IsOpen = false;
            picker.Close();

            SkillPickerWindow frameSkillPicker = new(
                skillCatalog,
                catalog[0].Id,
                SkillFieldKind.Active,
                new[] { "EPalWazaID::FireBall" },
                3)
            {
                ShowActivated = false,
                ShowInTaskbar = false,
                Topmost = true,
                Left = SystemParameters.WorkArea.Left,
                Top = SystemParameters.WorkArea.Top,
            };
            frameSkillPicker.Show();
            ThemeManager.Apply(frameSkillPicker, light);
            await PresentAsync(frameSkillPicker);
            string skillFramePrefix = $"skill-picker-frame-{themeKey}";
            List<string> skillFrameIssues = Inspect(frameSkillPicker, skillFramePrefix);
            int visibleHorizontalScrollbars = Descendants<ScrollBar>(frameSkillPicker)
                .Count(scrollbar =>
                    scrollbar.Orientation == Orientation.Horizontal &&
                    scrollbar.IsVisible &&
                    scrollbar.ActualWidth > 0 &&
                    scrollbar.ActualHeight > 0);
            skillPickerVisibleHorizontalScrollbars += visibleHorizontalScrollbars;
            if (visibleHorizontalScrollbars != 0)
            {
                skillFrameIssues.Add(
                    $"{skillFramePrefix}: 横スクロールバーが表示されています " +
                    $"({visibleHorizontalScrollbars})");
            }
            issues.AddRange(skillFrameIssues);
            double skillFrameEdgeMatch = Capture(
                frameSkillPicker,
                Path.Combine(outputDirectory, $"skill-picker-frame-{themeKey}-100.png"),
                1.0);
            if (skillFrameIssues.Count == 0 &&
                double.IsFinite(skillFrameEdgeMatch) &&
                skillFrameEdgeMatch >= 0.995)
            {
                skillPickerFrameThemesValidated.Add(themeKey);
            }
            frameSkillPicker.Close();

            DuplicateCountWindow duplicateCountWindow = new(
                "モコロン [SheepBall]",
                100)
            {
                CountText = "100",
                ShowActivated = false,
                ShowInTaskbar = false,
                Topmost = true,
                Left = SystemParameters.WorkArea.Left,
                Top = SystemParameters.WorkArea.Top,
            };
            duplicateCountWindow.Show();
            ThemeManager.Apply(duplicateCountWindow, light);
            await PresentAsync(duplicateCountWindow);
            string duplicatePrefix = $"duplicate-count-{themeKey}";
            List<string> duplicateIssues = Inspect(
                duplicateCountWindow,
                duplicatePrefix,
                numericInputAudit: numericInputAudits[themeKey]);
            issues.AddRange(duplicateIssues);
            double duplicateEdgeMatch = Capture(
                duplicateCountWindow,
                Path.Combine(outputDirectory, $"duplicate-count-{themeKey}-100.png"),
                1.0);
            if (double.IsFinite(duplicateEdgeMatch))
            {
                duplicateCountEdgeMinimumMatch = Math.Min(
                    duplicateCountEdgeMinimumMatch,
                    duplicateEdgeMatch);
            }
            if (duplicateIssues.Count == 0 &&
                double.IsFinite(duplicateEdgeMatch) &&
                duplicateEdgeMatch >= 0.995)
            {
                duplicateCountThemesValidated.Add(themeKey);
            }
            duplicateCountWindow.Close();

            BulkDeleteWindow bulkDeleteWindow = new(pals, 100)
            {
                ShowActivated = false,
                ShowInTaskbar = false,
                Topmost = true,
                Left = SystemParameters.WorkArea.Left,
                Top = SystemParameters.WorkArea.Top,
            };
            bulkDeleteWindow.Show();
            ThemeManager.Apply(bulkDeleteWindow, light);
            await PresentAsync(bulkDeleteWindow);
            string bulkDeletePrefix = $"bulk-delete-{themeKey}";
            List<string> bulkDeleteIssues = InspectBulkDeleteDialog(
                bulkDeleteWindow,
                bulkDeletePrefix);
            int deleteScrollbars = Descendants<ScrollBar>(bulkDeleteWindow)
                .Count(scrollbar =>
                    scrollbar.IsVisible &&
                    scrollbar.ActualWidth > 0 &&
                    scrollbar.ActualHeight > 0);
            bulkDeleteVisibleScrollbars += deleteScrollbars;
            if (deleteScrollbars != 0)
            {
                bulkDeleteIssues.Add(
                    $"{bulkDeletePrefix}: 予期しないスクロールバーが表示されています ({deleteScrollbars})");
            }
            issues.AddRange(bulkDeleteIssues);
            double bulkDeleteEdgeMatch = Capture(
                bulkDeleteWindow,
                Path.Combine(outputDirectory, $"bulk-delete-{themeKey}-100.png"),
                1.0);
            if (double.IsFinite(bulkDeleteEdgeMatch))
            {
                bulkDeleteEdgeMinimumMatch = Math.Min(
                    bulkDeleteEdgeMinimumMatch,
                    bulkDeleteEdgeMatch);
            }
            if (bulkDeleteIssues.Count == 0 &&
                double.IsFinite(bulkDeleteEdgeMatch) &&
                bulkDeleteEdgeMatch >= 0.995)
            {
                bulkDeleteThemesValidated.Add(themeKey);
            }
            bulkDeleteWindow.Close();

            string confirmationDetails = string.Join(
                Environment.NewLine,
                Enumerable.Range(1, 180).Select(index =>
                    $"・確認用{index:D3} [TestPal{index:D3}] レベル: {index} → {index + 1} / " +
                    "この長い差分は本文だけをスクロールし、下部の保存操作を常に表示します。"));
            SaveConfirmationWindow saveConfirmationWindow = new(
                confirmationDetails,
                180)
            {
                ShowActivated = false,
                ShowInTaskbar = false,
                Topmost = true,
                Left = SystemParameters.WorkArea.Left,
                Top = SystemParameters.WorkArea.Top,
            };
            saveConfirmationWindow.Show();
            ThemeManager.Apply(saveConfirmationWindow, light);
            await PresentAsync(saveConfirmationWindow);
            string saveConfirmationPrefix = $"save-confirmation-{themeKey}";
            List<string> saveConfirmationIssues = InspectSaveConfirmationDialog(
                saveConfirmationWindow,
                saveConfirmationPrefix);
            issues.AddRange(saveConfirmationIssues);
            double saveConfirmationEdgeMatch = Capture(
                saveConfirmationWindow,
                Path.Combine(outputDirectory, $"save-confirmation-{themeKey}-100.png"),
                1.0);
            if (double.IsFinite(saveConfirmationEdgeMatch))
            {
                saveConfirmationEdgeMinimumMatch = Math.Min(
                    saveConfirmationEdgeMinimumMatch,
                    saveConfirmationEdgeMatch);
            }
            if (saveConfirmationIssues.Count == 0 &&
                double.IsFinite(saveConfirmationEdgeMatch) &&
                saveConfirmationEdgeMatch >= 0.995)
            {
                saveConfirmationThemesValidated.Add(themeKey);
            }
            saveConfirmationWindow.Close();
        }

        if (palPickerThemesValidated.Count != 2 || palPickerEdgeMinimumMatch < 0.995)
        {
            issues.Add(
                "pal-picker-frame: ライト/ダーク両方の外周検証に合格していません " +
                $"(themes={palPickerThemesValidated.Count}, edge={palPickerEdgeMinimumMatch:P2})");
        }
        if (palPickerVisibleScrollbars != 0)
        {
            issues.Add($"pal-picker-frame: 予期しないスクロールバー総数={palPickerVisibleScrollbars}");
        }
        if (skillPickerFrameThemesValidated.Count != 2)
        {
            issues.Add(
                "skill-picker-frame: ライト/ダーク両方の外周検証に合格していません " +
                $"({skillPickerFrameThemesValidated.Count}/2)");
        }
        if (skillPickerVisibleHorizontalScrollbars != 0)
        {
            issues.Add(
                "skill-picker-frame: 横スクロールバー総数=" +
                skillPickerVisibleHorizontalScrollbars);
        }
        if (toolTipThemesValidated.Count != 2 || toolTipMinimumContrast < 4.5)
        {
            issues.Add(
                "picker-tooltip: ライト/ダーク両方の表示検証に合格していません " +
                $"(themes={toolTipThemesValidated.Count}, contrast={toolTipMinimumContrast:F2}:1)");
        }
        if (duplicateCountThemesValidated.Count != 2 ||
            duplicateCountEdgeMinimumMatch < 0.995)
        {
            issues.Add(
                "duplicate-count-frame: ライト/ダーク両方の外周検証に合格していません " +
                $"(themes={duplicateCountThemesValidated.Count}, edge={duplicateCountEdgeMinimumMatch:P2})");
        }
        if (bulkDeleteThemesValidated.Count != 2 ||
            bulkDeleteEdgeMinimumMatch < 0.995)
        {
            issues.Add(
                "bulk-delete-frame: ライト/ダーク両方の外周検証に合格していません " +
                $"(themes={bulkDeleteThemesValidated.Count}, edge={bulkDeleteEdgeMinimumMatch:P2})");
        }
        if (bulkDeleteVisibleScrollbars != 0)
        {
            issues.Add(
                $"bulk-delete-frame: 予期しないスクロールバー総数={bulkDeleteVisibleScrollbars}");
        }
        if (saveConfirmationThemesValidated.Count != 2 ||
            saveConfirmationEdgeMinimumMatch < 0.995)
        {
            issues.Add(
                "save-confirmation-frame: ライト/ダーク両方の長文確認画面検証に合格していません " +
                $"(themes={saveConfirmationThemesValidated.Count}, edge={saveConfirmationEdgeMinimumMatch:P2})");
        }
        if (busyOverlayThemesValidated.Count != 2 ||
            !double.IsFinite(busyOverlayMinimumContrast) ||
            busyOverlayMinimumContrast < 4.5)
        {
            issues.Add(
                "busy-overlay: 最小画面のローディング表示検証が不足しています " +
                $"(themes={busyOverlayThemesValidated.Count}, " +
                $"contrast={busyOverlayMinimumContrast:F2}:1)");
        }

        HashSet<string> expectedNumericInputIds = new(StringComparer.Ordinal)
        {
            "Level", "Exp", "Hp", "HpIv", "AttackIv", "DefenseIv", "MeleeIv",
            "CondensationRank", "FriendshipPoints", "SoulHp", "SoulAttack",
            "SoulDefense", "SoulWorkSpeed", "FavoriteIndex", "CountText",
        };
        foreach ((string themeKey, NumericInputAudit audit) in numericInputAudits)
        {
            if (!audit.ValidatedIds.SetEquals(expectedNumericInputIds))
            {
                IEnumerable<string> missing = expectedNumericInputIds
                    .Except(audit.ValidatedIds, StringComparer.Ordinal)
                    .OrderBy(value => value, StringComparer.Ordinal);
                issues.Add(
                    $"{themeKey}-bounded-numeric: 上限付き数値欄の検証が不足しています: " +
                    string.Join(", ", missing));
            }
            if (!double.IsFinite(audit.MinimumContrast) || audit.MinimumContrast < 4.5)
            {
                issues.Add(
                    $"{themeKey}-bounded-numeric: 最小文字コントラストが不足しています " +
                    $"({audit.MinimumContrast:F2}:1)");
            }
        }

        ThemeManager.Apply(window, ThemeManager.IsLightTheme());
        await PresentAsync(window);

        SkillPickerWindow unknownCharacterPicker = new(
            skillCatalog,
            "FutureUnknownCharacter",
            SkillFieldKind.Active,
            new[] { "FutureEnum::KeepExactly" },
            3);
        if (unknownCharacterPicker.VisibleCandidates.Count != 0 ||
            !unknownCharacterPicker.SelectedSkillIds.SequenceEqual(
                new[] { "FutureEnum::KeepExactly" },
                StringComparer.Ordinal))
        {
            issues.Add("skill-picker-fail-closed: set不存在時に既定技を表示したか、既存IDを保持できません");
        }

        skillCatalog.CharacterSkillSets = new Dictionary<string, CharacterSkillSet>(
            skillCatalog.CharacterSkillSets,
            StringComparer.Ordinal);
        skillCatalog.CharacterSkillSets["Boss_TestPal"] = new CharacterSkillSet
        {
            ActiveSkills = new() { "FireBall" },
            MasteredSkills = new() { "FireBall" },
        };
        SkillPickerWindow casingPicker = new(
            skillCatalog,
            "BOSS_TestPal",
            SkillFieldKind.Active,
            Array.Empty<string>(),
            3);
        if (casingPicker.VisibleCandidates.Count != 3)
        {
            issues.Add(
                $"skill-picker-casefold: CharacterID大小文字無視unionが不正です ({casingPicker.VisibleCandidates.Count} != 3)");
        }

        skillCatalog.CharacterSkillSets["EmptyDirectPal"] = new CharacterSkillSet();
        SkillPickerWindow emptyDirectPicker = new(
            skillCatalog,
            "EmptyDirectPal",
            SkillFieldKind.Mastered,
            Array.Empty<string>(),
            512);
        if (emptyDirectPicker.VisibleCandidates.Count != skillCatalog.DefaultActiveSkillIds.Count)
        {
            issues.Add("skill-picker-default-union: direct0件の既知Palへ汎用技を表示できません");
        }

        foreach ((SkillFieldKind field, string[] current, string key) in new[]
        {
            (SkillFieldKind.Passive, new[] { "Legend", "FuturePassive_KeepExactly" }, "passive"),
            (SkillFieldKind.Active, new[] { "EPalWazaID::FireBall" }, "active"),
            (SkillFieldKind.Mastered, new[] { "EPalWazaID::FireBall", "FutureEnum::KeepExactly" }, "mastered"),
        })
        {
            int limit = field == SkillFieldKind.Passive ? 4 : field == SkillFieldKind.Active ? 3 : 512;
            SkillPickerWindow skillPicker = new(
                skillCatalog,
                catalog[0].Id,
                field,
                current,
                limit)
            {
                ShowActivated = false,
                ShowInTaskbar = false,
                Topmost = true,
                Left = SystemParameters.WorkArea.Left,
                Top = SystemParameters.WorkArea.Top,
            };
            if (!skillPicker.SelectedSkillIds.SequenceEqual(current, StringComparer.Ordinal))
            {
                issues.Add($"skill-picker-{key}: 既存スキルIDの完全一致表記を保持できません");
            }
            if (skillPicker.VisibleCandidates.Count == 0)
            {
                issues.Add($"skill-picker-{key}: CharacterID別候補が表示されません");
            }
            if (skillPicker.CurrentItems.Any(item => !item.IsKnown && !item.IsProtectedExisting))
            {
                issues.Add($"skill-picker-{key}: 未知の既存IDが保護されていません");
            }
            if (field == SkillFieldKind.Passive &&
                !skillPicker.VisibleCandidates.Any(item =>
                    CountOccurrences(item.Detail, "付与元区分") == 1 &&
                    CountOccurrences(item.Detail, "ランク") == 1))
            {
                issues.Add("skill-picker-passive: 付与元区分・ランクが欠落または重複しています");
            }
            if (field is SkillFieldKind.Active or SkillFieldKind.Mastered &&
                !skillPicker.VisibleCandidates.Any(item =>
                    CountOccurrences(item.Detail, "属性") == 1 &&
                    CountOccurrences(item.Detail, "威力") == 1 &&
                    CountOccurrences(item.Detail, "CT") == 1 &&
                    item.Detail.Contains("習得元", StringComparison.Ordinal)))
            {
                issues.Add($"skill-picker-{key}: 属性・威力・CT・習得元の詳細が揃っていません");
            }
            skillPicker.Show();
            await PresentAsync(skillPicker);
            List<string> skillPickerIssues = Inspect(skillPicker, $"skill-picker-{key}");
            issues.AddRange(skillPickerIssues);
            Capture(skillPicker, Path.Combine(outputDirectory, $"skill-picker-{key}-100.png"), 1.0);
            if (field == SkillFieldKind.Active)
            {
                Capture(skillPicker, Path.Combine(outputDirectory, "skill-picker-active-200.png"), 2.0);
            }
            skillPicker.Close();
        }

        var report = new
        {
            status = issues.Count == 0 ? "ok" : "failed",
            issue_count = issues.Count,
            issues,
            cases,
            layout_themes_tested = new[] { "Windowsライト", "Windowsダーク" },
            high_contrast = "SystemParameters.HighContrastの実値に追従（静的配色監査済み）",
            render_scales = new[] { 1.0, 1.25, 1.5, 2.0 },
            capture_status = captureUnavailableReason is null ? "ok" : "unavailable",
            capture_error = captureUnavailableReason,
            rendered_image_count = renderedImageCount,
            closed_combo_expected = expectedClosedComboIds.Count,
            closed_combo_validated = closedComboAudits.ToDictionary(
                pair => pair.Key,
                pair => pair.Value.ValidatedIds.Count,
                StringComparer.Ordinal),
            closed_combo_minimum_contrast = closedComboAudits.ToDictionary(
                pair => pair.Key,
                pair => pair.Value.MinimumContrast,
                StringComparer.Ordinal),
            selected_tab_expected = expectedSelectedTabHeaders.Count,
            selected_tab_validated = selectedTabAudits.ToDictionary(
                pair => pair.Key,
                pair => pair.Value.ValidatedHeaders.Count,
                StringComparer.Ordinal),
            selected_tab_minimum_contrast = selectedTabAudits.ToDictionary(
                pair => pair.Key,
                pair => pair.Value.MinimumContrast,
                StringComparer.Ordinal),
            bounded_numeric_expected = expectedNumericInputIds.Count,
            bounded_numeric_validated = numericInputAudits.ToDictionary(
                pair => pair.Key,
                pair => pair.Value.ValidatedIds.Count,
                StringComparer.Ordinal),
            bounded_numeric_minimum_contrast = numericInputAudits.ToDictionary(
                pair => pair.Key,
                pair => pair.Value.MinimumContrast,
                StringComparer.Ordinal),
            bounded_numeric_guard_failures = numericGuardFailures,
            pal_picker_themes_validated = palPickerThemesValidated.Count,
            pal_picker_edge_minimum_match = palPickerEdgeMinimumMatch,
            pal_picker_visible_scrollbars = palPickerVisibleScrollbars,
            skill_picker_frame_themes_validated = skillPickerFrameThemesValidated.Count,
            skill_picker_visible_horizontal_scrollbars = skillPickerVisibleHorizontalScrollbars,
            tooltip_themes_validated = toolTipThemesValidated.Count,
            tooltip_minimum_contrast = double.IsFinite(toolTipMinimumContrast)
                ? toolTipMinimumContrast
                : 0,
            duplicate_count_dialog_themes_validated = duplicateCountThemesValidated.Count,
            duplicate_count_dialog_edge_minimum_match = duplicateCountEdgeMinimumMatch,
            bulk_delete_dialog_themes_validated = bulkDeleteThemesValidated.Count,
            bulk_delete_dialog_edge_minimum_match = bulkDeleteEdgeMinimumMatch,
            bulk_delete_visible_scrollbars = bulkDeleteVisibleScrollbars,
            save_confirmation_dialog_themes_validated = saveConfirmationThemesValidated.Count,
            save_confirmation_dialog_edge_minimum_match = saveConfirmationEdgeMinimumMatch,
            busy_overlay_themes_validated = busyOverlayThemesValidated.Count,
            busy_overlay_minimum_contrast = double.IsFinite(busyOverlayMinimumContrast)
                ? busyOverlayMinimumContrast
                : 0,
            icon_files_found = iconFilesFound,
            icon_files_expected = catalog.Count,
            backend_protocol_status = "ok",
            backend_version = backendVersion,
            backend_catalog_id = backendCatalogId,
            backend_character_count = backendCharacterCount,
            backend_japanese_sample = japaneseSample,
        };
        File.WriteAllText(
            Path.Combine(outputDirectory, "layout-smoke.json"),
            JsonSerializer.Serialize(report, JsonOptions));
        return issues.Count == 0 ? 0 : 2;
    }

    private static async Task<(string Version, string CatalogId, int CharacterCount, string JapaneseSample)>
        ValidateBackendProtocolAsync()
    {
        PythonCliClient backend = new();
        UiCatalogResponse typed = await backend.RunJsonAsync<UiCatalogResponse>(
            new[] { "ui-catalog", "--compact" },
            new JsonSerializerOptions { PropertyNameCaseInsensitive = true });
        string version = string.IsNullOrWhiteSpace(typed.ToolVersion)
            ? throw new InvalidDataException("バックエンド応答にtool_versionがありません。")
            : typed.ToolVersion;
        string catalogId = string.IsNullOrWhiteSpace(typed.CatalogId)
            ? throw new InvalidDataException("バックエンド応答にcatalog_idがありません。")
            : typed.CatalogId;
        if (typed.Characters.Count < 700)
        {
            throw new InvalidDataException($"バックエンドのパルID件数が不足しています: {typed.Characters.Count}");
        }

        string? japaneseSample = typed.Characters
            .Select(item => item.Name)
            .FirstOrDefault(name => name == "メルパカ");
        if (japaneseSample is null ||
            typed.Characters
                .SelectMany(item => new[]
                {
                    item.Name,
                    item.DisplayLabel,
                })
                .Where(value => value is not null)
                .Any(value => value!.Contains('\uFFFD')))
        {
            throw new InvalidDataException(
                "バックエンドのUTF-8日本語カタログが破損しています。CP932/UTF-8境界を確認してください。");
        }

        if (typed.SelectableCharacters.Count < 250 || typed.SelectableCharacters.Count >= typed.Characters.Count)
        {
            throw new InvalidDataException(
                $"捕獲可能形態の監査済み件数が不正です: {typed.SelectableCharacters.Count}");
        }
        if (typed.DefaultPassiveSkillIds.Count == 0 ||
            typed.DefaultActiveSkillIds.Count == 0 ||
            typed.CharacterSkillSets.Count < typed.SelectableCharacters.Count)
        {
            throw new InvalidDataException(
                $"CharacterID別スキル契約が不完全です: sets={typed.CharacterSkillSets.Count}, " +
                $"defaultPassives={typed.DefaultPassiveSkillIds.Count}, defaultActive={typed.DefaultActiveSkillIds.Count}");
        }
        if (!typed.CharacterSkillSets.Keys.Any(key => key.StartsWith("BOSS_", StringComparison.OrdinalIgnoreCase)))
        {
            throw new InvalidDataException("既存BOSS個体用のスキル候補セットがありません。");
        }
        if (!typed.ActiveSkills.Any(item =>
                !string.IsNullOrWhiteSpace(item.Element) &&
                item.Power is not null &&
                item.Cooldown is not null &&
                !string.IsNullOrWhiteSpace(item.Detail)))
        {
            throw new InvalidDataException("アクティブ技の属性・威力・CT表示データがありません。");
        }
        if (!typed.Passives.Any(item =>
                !string.IsNullOrWhiteSpace(item.Classification) &&
                !string.IsNullOrWhiteSpace(item.Detail)))
        {
            throw new InvalidDataException("パッシブスキルの付与元区分表示データがありません。");
        }
        if (!typed.CharacterSkillSets.Values
                .SelectMany(set => set.ActiveSkillDetails.Values)
                .Any(detail => detail.FirstLearnLevel is not null || detail.Universal))
        {
            throw new InvalidDataException("CharacterID別の習得レベル・習得元データがありません。");
        }
        return (version, catalogId, typed.Characters.Count, japaneseSample);
    }

    private static void TryDelete(string path)
    {
        try
        {
            File.Delete(path);
        }
        catch
        {
            // The capture status already contains the actionable failure.
        }
    }

    private static int CountOccurrences(string text, string value)
    {
        int count = 0;
        int start = 0;
        while ((start = text.IndexOf(value, start, StringComparison.Ordinal)) >= 0)
        {
            count++;
            start += value.Length;
        }
        return count;
    }

    private static IReadOnlyList<CatalogItem> CreateCatalog()
    {
        PythonCliClient paths = new();
        return new[]
        {
            new CatalogItem { Id = "SheepBall", Name = "モコロン", DisplayLabel = "モコロン [SheepBall]", IconPath = paths.ResolveIconPath("T_SheepBall_icon_normal.png") },
            new CatalogItem { Id = "Boss_SheepBall", Name = "モコロン（アルファ）", DisplayLabel = "モコロン（アルファ） [Boss_SheepBall]", IconPath = paths.ResolveIconPath("T_SheepBall_icon_normal.png") },
            new CatalogItem { Id = "BOSS_KingWhale_otomo", Name = "超大型テストパル", DisplayLabel = "超大型テストパル [BOSS_KingWhale_otomo]", IconPath = paths.ResolveIconPath("T_KingWhale_icon_normal.png") },
            new CatalogItem { Id = "DarkMechaDragon", Name = "ゼノドラン", DisplayLabel = "ゼノドラン [DarkMechaDragon]", IconPath = paths.ResolveIconPath("T_DarkMechaDragon_icon_normal.png") },
            new CatalogItem { Id = "WorldTreeDragon", Name = "世界樹の竜", DisplayLabel = "世界樹の竜 [WorldTreeDragon]", IconPath = paths.ResolveIconPath("T_WorldTreeDragon_icon_normal.png") },
        };
    }

    private static UiCatalogResponse CreateSkillCatalog(IReadOnlyList<CatalogItem> characters)
    {
        List<CatalogItem> passives = new()
        {
            new CatalogItem { Id = "Legend", Name = "伝説", Description = "攻撃・防御・移動速度が上がる監査済みパッシブ", Classification = "limited", Rank = 4, Selectable = true },
            new CatalogItem { Id = "PAL_ALLAttack_up3", Name = "鬼神", Description = "攻撃と防御が上がる", Classification = "normal", Rank = 4, Selectable = true },
            new CatalogItem { Id = "Noukin", Name = "脳筋", Description = "攻撃が大きく上がる", Classification = "normal", Rank = 3, Selectable = true },
            new CatalogItem { Id = "CoolTimeReduction_Up_1", Name = "冷静沈着", Description = "CTを短縮して攻撃が上がる", Classification = "normal", Rank = 4, Selectable = true },
            new CatalogItem { Id = "Serious", Name = "まじめ", Description = "作業速度が上がる", Classification = "normal", Rank = 2, Selectable = true },
            new CatalogItem { Id = "MoveSpeed_up_3", Name = "神速", Description = "移動速度が大きく上がる", Classification = "normal", Rank = 3, Selectable = true },
            new CatalogItem { Id = "MoveSpeed_up_2", Name = "走るのが得意", Description = "移動速度が上がる", Classification = "normal", Rank = 2, Selectable = true },
            new CatalogItem { Id = "MoveSpeed_up_1", Name = "すばしこい", Description = "移動速度が少し上がる", Classification = "normal", Rank = 1, Selectable = true },
            new CatalogItem { Id = "CraftSpeed_up3", Name = "超絶技巧", Description = "作業速度が75%上がる", Classification = "normal", Rank = 4, Selectable = true },
            new CatalogItem { Id = "Rare", Name = "希少", Description = "作業速度と攻撃が上がる", Classification = "rare", Rank = 4, Selectable = true },
            new CatalogItem { Id = "CraftSpeed_up2", Name = "職人気質", Description = "作業速度が50%上がる", Classification = "normal", Rank = 3, Selectable = true },
            new CatalogItem { Id = "PAL_CorporateSlave", Name = "社畜", Description = "作業速度が30%上がるが、攻撃力が30%下がる", Classification = "normal", Rank = 1, Selectable = true },
            new CatalogItem { Id = "Nocturnal", Name = "不眠", Description = "夜になっても眠らず働き続ける", Classification = "normal", Rank = 1, Selectable = true },
            new CatalogItem { Id = "CraftSpeed_up1", Name = "まじめ", Description = "作業速度が20%上がる", Classification = "normal", Rank = 1, Selectable = true },
            new CatalogItem { Id = "PAL_Sanity_Down_2", Name = "ワーカーホリック", Description = "SAN値が減りにくい", Classification = "normal", Rank = 2, Selectable = true },
            new CatalogItem { Id = "PAL_FullStomach_Down_2", Name = "ダイエットマスター", Description = "満腹度が減りにくい", Classification = "normal", Rank = 2, Selectable = true },
            new CatalogItem { Id = "PAL_Sanity_Down_1", Name = "ポジティブ思考", Description = "SAN値が減りにくい", Classification = "normal", Rank = 1, Selectable = true },
            new CatalogItem { Id = "PAL_FullStomach_Down_1", Name = "小食", Description = "満腹度が減りにくい", Classification = "normal", Rank = 1, Selectable = true },
        };
        List<CatalogItem> active = new()
        {
            new CatalogItem { Id = "FireBall", Name = "ファイアーボール", Description = "巨大な炎球を放つ", Element = "Fire", Power = 150, Cooldown = 55 },
            new CatalogItem { Id = "IceMissile", Name = "アイスミサイル", Description = "氷の弾を放つ", Element = "Ice", Power = 30, Cooldown = 3 },
            new CatalogItem { Id = "PowerShot", Name = "パワーショット", Description = "力を溜めて放つ", Element = "Normal", Power = 35, Cooldown = 4, UniversallyUsable = true },
            new CatalogItem { Id = "AirCanon", Name = "エアーキャノン", Description = "圧縮空気を放つ", Element = "Normal", Power = 25, Cooldown = 2, UniversallyUsable = true },
        };
        return new UiCatalogResponse
        {
            Characters = characters.ToList(),
            SelectableCharacters = characters
                .Where(item => !item.Id.StartsWith("BOSS_", StringComparison.OrdinalIgnoreCase))
                .ToList(),
            Passives = passives,
            ActiveSkills = active,
            DefaultPassiveSkillIds = passives.Select(item => item.Id).ToList(),
            DefaultActiveSkillIds = new() { "PowerShot", "AirCanon" },
            CharacterSkillSets = new Dictionary<string, CharacterSkillSet>(StringComparer.OrdinalIgnoreCase)
            {
                [characters[0].Id] = new CharacterSkillSet
                {
                    ActiveSkills = new() { "FireBall", "IceMissile" },
                    MasteredSkills = new() { "FireBall", "IceMissile" },
                    ActiveSkillDetails = new Dictionary<string, CharacterSkillDetail>(StringComparer.OrdinalIgnoreCase)
                    {
                        ["FireBall"] = new CharacterSkillDetail { FirstLearnLevel = 50, LearnLevels = new() { 50 }, Sources = new() { "levelup" } },
                        ["IceMissile"] = new CharacterSkillDetail { FirstLearnLevel = 7, LearnLevels = new() { 7 }, Sources = new() { "levelup" } },
                    },
                },
            },
        };
    }

    private static PalViewModel CreatePal(
        int index,
        IReadOnlyDictionary<string, CatalogItem> characters)
    {
        string characterId = characters.Keys.ElementAt(index % characters.Count);
        JsonObject node = new()
        {
            ["instance_id"] = $"{index + 1:X32}",
            ["pal_instance_id"] = $"{index + 1:X32}",
            ["owner_uid"] = "01234567000000000000000000000000",
            ["container_id"] = "ABCDEF0123456789ABCDEF0123456789",
            ["slot_index"] = index,
            ["location"] = index == 0 ? "Party" : "PalBox",
            ["readonly"] = false,
            ["readonly_fields"] = new JsonArray(
                "instance_id", "pal_instance_id", "owner_uid", "max_hp", "attack", "defense", "work_speed"),
            ["nickname"] = index == 0 ? "日本語の長いニックネーム表示確認パル" : $"検証パル{index + 1}",
            ["character_id"] = characterId,
            ["level"] = 80,
            ["exp"] = 144_829_235,
            ["hp"] = 18_251,
            ["max_hp"] = 18_251,
            ["attack"] = 2_369,
            ["defense"] = 2_118,
            ["work_speed"] = 235,
            ["gender"] = "EPalGenderType::Female",
            ["awakening"] = true,
            ["friendship_points"] = 219_188,
            ["favorite_index"] = 3,
            ["is_rare_pal"] = index != 0,
            ["is_imported_character"] = false,
            ["hp_iv"] = 100,
            ["melee_iv"] = 100,
            ["attack_iv"] = 100,
            ["defense_iv"] = 100,
            ["condensation_rank"] = 5,
            ["soul_hp"] = 20,
            ["soul_attack"] = 20,
            ["soul_defense"] = 20,
            ["soul_work_speed"] = 20,
            ["passive_skills"] = new JsonArray("Legend", "Noukin", "CraftSpeed_up1", "WorldTree_ATK"),
            ["active_skills"] = new JsonArray("EPalWazaID::FireBall", "EPalWazaID::IceMissile", "EPalWazaID::PowerShot"),
            ["mastered_skills"] = new JsonArray("EPalWazaID::FireBall", "EPalWazaID::IceMissile", "EPalWazaID::PowerShot"),
            ["work_suitability"] = CreateWorkSuitability(index),
            ["readonly_metadata"] = new JsonObject
            {
                ["captured_at"] = "2026-07-15T22:00:00+09:00",
                ["owner_source"] = "OwnerPlayerUId",
            },
        };
        if (index == 4)
        {
            node.Remove("work_suitability");
        }
        return PalViewModel.FromJson(node, characters, _ => string.Empty);
    }

    private static JsonObject CreateWorkSuitability(int index)
    {
        JsonObject result = new();
        if (index == 0)
        {
            foreach (WorkSuitabilityDefinition definition in WorkSuitabilityCatalog.All)
            {
                result[definition.Id] = WorkSuitabilityCatalog.MaximumRank;
            }
            return result;
        }
        result["Handcraft"] = 3;
        result["Mining"] = 2;
        return result;
    }

    private static List<string> InspectPagedPalList(
        MainWindow window,
        string prefix,
        int minimumVisiblePals)
    {
        List<string> issues = new();
        ItemsControl? palList = window.FindName("PalList") as ItemsControl;
        Grid? pager = window.FindName("PalListPager") as Grid;
        if (palList is null || pager is null)
        {
            issues.Add($"{prefix}: パル一覧またはページ送り操作が見つかりません");
            return issues;
        }

        int pageSize = window.CurrentPalPageSize;
        if (pageSize is < 5 or > 8)
        {
            issues.Add($"{prefix}: ページごとの表示数が想定範囲外です ({pageSize})");
        }
        if (window.VisiblePals.Count != pageSize || palList.Items.Count != pageSize)
        {
            issues.Add(
                $"{prefix}: 表示パル数がページサイズと一致しません " +
                $"(page={pageSize}, view={window.VisiblePals.Count}, items={palList.Items.Count})");
        }
        if (palList.Items.Count < minimumVisiblePals)
        {
            issues.Add($"{prefix}: 一度に表示するパル数が不足しています ({palList.Items.Count})");
        }

        int visibleScrollbars = Descendants<ScrollBar>(palList)
            .Count(scrollbar =>
                scrollbar.IsVisible &&
                scrollbar.ActualWidth > 0 &&
                scrollbar.ActualHeight > 0);
        if (visibleScrollbars != 0)
        {
            issues.Add($"{prefix}: パル一覧にスクロールバーが表示されています ({visibleScrollbars})");
        }

        List<Button> rows = Descendants<Button>(palList)
            .Where(button => button.Tag is PalViewModel)
            .ToList();
        if (rows.Count != palList.Items.Count)
        {
            issues.Add($"{prefix}: パル一覧の行描画数が不正です ({rows.Count}/{palList.Items.Count})");
            return issues;
        }

        Rect pagerBounds = pager.TransformToAncestor(window).TransformBounds(
            new Rect(0, 0, pager.ActualWidth, pager.ActualHeight));
        Rect listBounds = palList.TransformToAncestor(window).TransformBounds(
            new Rect(0, 0, palList.ActualWidth, palList.ActualHeight));
        foreach (Button row in rows)
        {
            if (!row.IsVisible || row.ActualWidth <= 0 || row.ActualHeight <= 0)
            {
                issues.Add($"{prefix}: パル一覧の行が表示領域にありません");
                continue;
            }

            Rect rowBounds = row.TransformToAncestor(window).TransformBounds(
                new Rect(0, 0, row.ActualWidth, row.ActualHeight));
            if (rowBounds.Left < listBounds.Left - 0.5 ||
                rowBounds.Right > listBounds.Right + 0.5 ||
                rowBounds.Top < listBounds.Top - 0.5 ||
                rowBounds.Bottom > pagerBounds.Top + 0.5)
            {
                issues.Add($"{prefix}: パル一覧の行が一覧領域またはページ送り操作と重なっています");
                break;
            }
        }

        return issues;
    }

    private static List<string> InspectAlphaConversionButton(
        Window window,
        string prefix)
    {
        List<string> issues = new();
        Button? button = Descendants<Button>(window).FirstOrDefault(item =>
            string.Equals(item.Tag?.ToString(), "AlphaPalConvert", StringComparison.Ordinal));
        if (button is null)
        {
            issues.Add($"{prefix}: アルファパル化ボタンが見つかりません");
            return issues;
        }
        if (!button.IsVisible || button.ActualWidth <= 0 || button.ActualHeight <= 0)
        {
            issues.Add(
                $"{prefix}: アルファパル化ボタンが表示領域にありません " +
                $"({button.ActualWidth:F1}x{button.ActualHeight:F1})");
        }
        if (!button.IsEnabled)
        {
            issues.Add($"{prefix}: 対応する通常パルでアルファパル化ボタンが有効になりません");
        }
        if (!string.Equals(button.Content?.ToString(), "アルファパル化", StringComparison.Ordinal))
        {
            issues.Add($"{prefix}: アルファパル化ボタンの文言が不正です");
        }
        if (button.ToolTip is not string tooltip ||
            !tooltip.Contains("捕獲可能な通常パル", StringComparison.Ordinal))
        {
            issues.Add($"{prefix}: アルファパル化の安全条件がツールチップにありません");
        }
        return issues;
    }

    private static List<string> InspectBaseOptimizationButton(
        Window window,
        string prefix)
    {
        List<string> issues = new();
        Button? button = Descendants<Button>(window).FirstOrDefault(item =>
            string.Equals(item.Tag?.ToString(), "BaseOptimization", StringComparison.Ordinal));
        if (button is null)
        {
            issues.Add($"{prefix}: 拠点用最適化ボタンが見つかりません");
            return issues;
        }
        if (!button.IsVisible || button.ActualWidth <= 0 || button.ActualHeight <= 0)
        {
            issues.Add(
                $"{prefix}: 拠点用最適化ボタンが表示領域にありません " +
                $"({button.ActualWidth:F1}x{button.ActualHeight:F1})");
        }
        if (!button.IsEnabled)
        {
            issues.Add($"{prefix}: 編集可能なパルで拠点用最適化ボタンが有効になりません");
        }
        if (!string.Equals(button.Content?.ToString(), "拠点用最適化", StringComparison.Ordinal))
        {
            issues.Add($"{prefix}: 拠点用最適化ボタンの文言が不正です");
        }
        if (button.ToolTip is not string tooltip ||
            !tooltip.Contains("超絶技巧", StringComparison.Ordinal) ||
            !tooltip.Contains("希少", StringComparison.Ordinal))
        {
            issues.Add($"{prefix}: 拠点用最適化のパッシブ内容がツールチップにありません");
        }
        return issues;
    }

    private static List<string> InspectFarmOptimizationButton(
        Window window,
        string prefix)
    {
        List<string> issues = new();
        Button? button = Descendants<Button>(window).FirstOrDefault(item =>
            string.Equals(item.Tag?.ToString(), "FarmOptimization", StringComparison.Ordinal));
        if (button is null)
        {
            issues.Add($"{prefix}: 牧場最適化ボタンが見つかりません");
            return issues;
        }
        if (!button.IsVisible || button.ActualWidth <= 0 || button.ActualHeight <= 0)
        {
            issues.Add(
                $"{prefix}: 牧場最適化ボタンが表示領域にありません " +
                $"({button.ActualWidth:F1}x{button.ActualHeight:F1})");
        }
        if (!button.IsEnabled)
        {
            issues.Add($"{prefix}: 編集可能なパルで牧場最適化ボタンが有効になりません");
        }
        if (!string.Equals(button.Content?.ToString(), "牧場最適化", StringComparison.Ordinal))
        {
            issues.Add($"{prefix}: 牧場最適化ボタンの文言が不正です");
        }
        if (button.ToolTip is not string tooltip ||
            !tooltip.Contains("ワーカーホリック", StringComparison.Ordinal) ||
            !tooltip.Contains("小食", StringComparison.Ordinal))
        {
            issues.Add($"{prefix}: 牧場最適化のパッシブ内容がツールチップにありません");
        }
        return issues;
    }

    private static List<string> InspectMovementOptimizationButton(
        Window window,
        string prefix)
    {
        return InspectOptimizationButton(
            window,
            prefix,
            "MovementOptimization",
            "移動最適化",
            new[] { "伝説", "神速", "走るのが得意", "すばしこい", "移動+80%" });
    }

    private static List<string> InspectCombatOptimizationButton(
        Window window,
        string prefix)
    {
        return InspectOptimizationButton(
            window,
            prefix,
            "CombatOptimization",
            "戦闘最適化",
            new[] { "鬼神", "脳筋", "冷静沈着", "属性強化", "攻撃+70%" });
    }

    private static List<string> InspectOptimizationButton(
        Window window,
        string prefix,
        string tag,
        string content,
        IReadOnlyList<string> tooltipFragments)
    {
        List<string> issues = new();
        Button? button = Descendants<Button>(window).FirstOrDefault(item =>
            string.Equals(item.Tag?.ToString(), tag, StringComparison.Ordinal));
        if (button is null)
        {
            issues.Add($"{prefix}: button was not found");
            return issues;
        }
        if (!button.IsVisible || button.ActualWidth <= 0 || button.ActualHeight <= 0)
        {
            issues.Add(
                $"{prefix}: button has no visible layout " +
                $"({button.ActualWidth:F1}x{button.ActualHeight:F1})");
        }
        if (!button.IsEnabled)
        {
            issues.Add($"{prefix}: button is disabled for an editable Pal");
        }
        if (!string.Equals(button.Content?.ToString(), content, StringComparison.Ordinal))
        {
            issues.Add($"{prefix}: button label is incorrect");
        }
        if (button.ToolTip is not string tooltip ||
            tooltipFragments.Any(fragment =>
                !tooltip.Contains(fragment, StringComparison.Ordinal)))
        {
            issues.Add($"{prefix}: tooltip does not describe the complete preset");
        }
        return issues;
    }

    private static List<string> InspectOptimizationButtonGrid(
        Window window,
        string prefix)
    {
        List<string> issues = new();
        if (window.FindName("OptimizationButtonGrid") is not UniformGrid grid)
        {
            issues.Add($"{prefix}: 2x2 optimization grid was not found");
            return issues;
        }
        Button[] buttons = grid.Children.OfType<Button>().ToArray();
        if (grid.Columns != 2 || grid.Rows != 2 || buttons.Length != 4)
        {
            issues.Add(
                $"{prefix}: expected 2x2/4 buttons, got " +
                $"{grid.Columns}x{grid.Rows}/{buttons.Length}");
        }
        HashSet<string> tags = buttons
            .Select(button => button.Tag?.ToString() ?? string.Empty)
            .ToHashSet(StringComparer.Ordinal);
        if (!tags.SetEquals(new[]
            {
                "BaseOptimization",
                "FarmOptimization",
                "MovementOptimization",
                "CombatOptimization",
            }))
        {
            issues.Add($"{prefix}: optimization grid contains the wrong buttons");
        }
        foreach (Button button in buttons)
        {
            Rect bounds = button.TransformToAncestor(grid).TransformBounds(
                new Rect(new Size(button.ActualWidth, button.ActualHeight)));
            if (bounds.Left < -0.5 || bounds.Top < -0.5 ||
                bounds.Right > grid.ActualWidth + 0.5 ||
                bounds.Bottom > grid.ActualHeight + 0.5)
            {
                issues.Add(
                    $"{prefix}: {button.Tag} is clipped outside the 2x2 grid " +
                    $"({bounds} vs {grid.ActualWidth:F1}x{grid.ActualHeight:F1})");
            }
        }
        return issues;
    }

    private static async Task<List<string>> InspectUserSelectorAsync(
        Window window,
        string themeKey,
        Action<FrameworkElement> capturePopup)
    {
        string prefix = $"{themeKey}-user-selector";
        List<string> issues = new();
        ComboBox? selector = Descendants<ComboBox>(window)
            .FirstOrDefault(combo => string.Equals(
                combo.Tag?.ToString(),
                "UserSelector",
                StringComparison.Ordinal));
        if (selector is null)
        {
            issues.Add($"{prefix}: ユーザー選択欄が見つかりません");
            return issues;
        }
        if (selector.Items.Count < 3 || selector.SelectedIndex < 0)
        {
            issues.Add($"{prefix}: 日本語ユーザーの描画検証データが不足しています");
            return issues;
        }

        selector.IsDropDownOpen = true;
        await PresentAsync(window);
        try
        {
            Popup? popup = selector.Template.FindName("PART_Popup", selector) as Popup;
            if (popup is null || !popup.IsOpen || popup.Child is not FrameworkElement popupRoot ||
                !popupRoot.IsVisible || popupRoot.ActualWidth <= 0 || popupRoot.ActualHeight <= 0)
            {
                issues.Add($"{prefix}: ユーザー選択の展開リストを描画できません");
            }
            else
            {
                capturePopup(popupRoot);
            }
            Brush? inputBrush = Application.Current.Resources["InputBrush"] as Brush;
            Brush? foregroundBrush = Application.Current.Resources["ForegroundBrush"] as Brush;
            Brush? selectionBrush = Application.Current.Resources["SelectionBrush"] as Brush;
            for (int index = 0; index < selector.Items.Count; index++)
            {
                if (selector.ItemContainerGenerator.ContainerFromIndex(index) is not ComboBoxItem item)
                {
                    issues.Add($"{prefix}: ユーザー項目{index + 1}の表示要素を生成できません");
                    continue;
                }
                bool selected = index == selector.SelectedIndex;
                Brush? expectedBackground = selected ? selectionBrush : inputBrush;
                Brush? expectedForeground = foregroundBrush;
                Border? chrome = item.Template.FindName("ItemChrome", item) as Border;
                if (chrome is null)
                {
                    issues.Add($"{prefix}: ユーザー項目{index + 1}のテーマ描画面がありません");
                    continue;
                }
                if (!BrushColorEquals(chrome.Background, expectedBackground))
                {
                    issues.Add($"{prefix}: ユーザー項目{index + 1}の背景がテーマ色ではありません");
                }
                if (!BrushColorEquals(item.Foreground, expectedForeground))
                {
                    issues.Add($"{prefix}: ユーザー項目{index + 1}の文字色がテーマ色ではありません");
                }
                if (!IsOpaqueSolid(chrome.Background) || !IsOpaqueSolid(item.Foreground))
                {
                    issues.Add($"{prefix}: ユーザー項目{index + 1}の配色が不透明ではありません");
                }
                TextBlock? label = Descendants<TextBlock>(item)
                    .FirstOrDefault(text => text.DataContext is UserItem);
                if (label is null || selector.Items[index] is not UserItem user)
                {
                    issues.Add($"{prefix}: ユーザー項目{index + 1}の日本語ラベルを描画できません");
                    continue;
                }
                if (!string.Equals(label.Text, user.DisplayLabel, StringComparison.Ordinal) ||
                    label.Text.Contains('\uFFFD'))
                {
                    issues.Add($"{prefix}: ユーザー項目{index + 1}の日本語表示が破損しています");
                }
                if (!string.Equals(label.ToolTip?.ToString(), user.DisplayLabel, StringComparison.Ordinal))
                {
                    issues.Add($"{prefix}: ユーザー項目{index + 1}の全文ツールチップがありません");
                }
                double contrast = ContrastRatio(label.Foreground, chrome.Background);
                if (contrast < 4.5)
                {
                    issues.Add(
                        $"{prefix}: ユーザー項目{index + 1}の文字コントラストが不足しています " +
                        $"({contrast:F2}:1)");
                }
                if (!item.IsVisible || item.ActualWidth <= 0 || item.ActualHeight < 29.5)
                {
                    issues.Add(
                        $"{prefix}: ユーザー項目{index + 1}が欠けています " +
                        $"({item.ActualWidth:F1}x{item.ActualHeight:F1})");
                }
                double pixelsPerDip = VisualTreeHelper.GetDpi(label).PixelsPerDip;
                FormattedText nameText = new(
                    user.Name ?? "名称不明",
                    CultureInfo.GetCultureInfo("ja-JP"),
                    label.FlowDirection,
                    new Typeface(
                        label.FontFamily,
                        label.FontStyle,
                        label.FontWeight,
                        label.FontStretch),
                    label.FontSize,
                    label.Foreground,
                    pixelsPerDip);
                if (label.ActualWidth + 0.75 < nameText.WidthIncludingTrailingWhitespace ||
                    label.ActualHeight + 0.75 < nameText.Height)
                {
                    issues.Add($"{prefix}: ユーザー名{user.Name ?? "名称不明"}が表示領域から欠けています");
                }
            }
        }
        finally
        {
            selector.IsDropDownOpen = false;
            await PresentAsync(window);
        }
        return issues.Distinct(StringComparer.Ordinal).ToList();
    }

    private static bool BrushColorEquals(Brush? left, Brush? right) =>
        left is SolidColorBrush leftSolid &&
        right is SolidColorBrush rightSolid &&
        leftSolid.Color == rightSolid.Color;

    private static List<string> InspectThemedToolTip(
        ToolTip toolTip,
        string prefix,
        out double contrast)
    {
        List<string> issues = new();
        toolTip.ApplyTemplate();
        toolTip.UpdateLayout();
        Border? chrome = toolTip.Template.FindName("ToolTipChrome", toolTip) as Border;
        ContentPresenter? content = toolTip.Template.FindName(
            "ToolTipContent",
            toolTip) as ContentPresenter;
        Brush? expectedBackground = Application.Current.Resources["SurfaceAltBrush"] as Brush;
        Brush? expectedForeground = Application.Current.Resources["ForegroundBrush"] as Brush;
        Brush? expectedBorder = Application.Current.Resources["BorderBrush"] as Brush;
        contrast = chrome is null
            ? 0
            : ContrastRatio(toolTip.Foreground, chrome.Background);

        if (chrome is null || content is null)
        {
            issues.Add($"{prefix}: テーマ対応ツールチップの描画部品がありません");
            return issues;
        }
        if (!BrushColorEquals(chrome.Background, expectedBackground) ||
            !IsOpaqueSolid(chrome.Background))
        {
            issues.Add($"{prefix}: ツールチップ背景がテーマ色ではありません");
        }
        if (!BrushColorEquals(toolTip.Foreground, expectedForeground) ||
            !IsOpaqueSolid(toolTip.Foreground))
        {
            issues.Add($"{prefix}: ツールチップ文字色がテーマ色ではありません");
        }
        if (!BrushColorEquals(chrome.BorderBrush, expectedBorder))
        {
            issues.Add($"{prefix}: ツールチップ外枠がテーマ色ではありません");
        }
        if (contrast < 4.5)
        {
            issues.Add($"{prefix}: ツールチップ文字コントラストが不足しています ({contrast:F2}:1)");
        }
        if (!toolTip.IsOpen || !toolTip.IsVisible ||
            toolTip.ActualWidth <= 0 || toolTip.ActualHeight <= 0 ||
            content.ActualWidth <= 0 || content.ActualHeight <= 0)
        {
            issues.Add($"{prefix}: ツールチップが完全に表示されていません");
        }
        return issues;
    }

    private static List<string> InspectPickerClientChrome(
        Window window,
        FrameworkElement root,
        string prefix)
    {
        List<string> issues = new();
        if (window is not PalPickerWindow &&
            window is not SkillPickerWindow &&
            window is not DuplicateCountWindow &&
            window is not BulkDeleteWindow &&
            window is not SaveConfirmationWindow)
        {
            return issues;
        }

        Border? chrome = root as Border;
        string expectedTag = window switch
        {
            DuplicateCountWindow => "DuplicateCountClientChrome",
            BulkDeleteWindow => "BulkDeleteClientChrome",
            SaveConfirmationWindow => "SaveConfirmationClientChrome",
            _ => "PickerClientChrome",
        };
        Brush? expectedBackground = Application.Current.Resources["AppBackgroundBrush"] as Brush;
        if (chrome is null ||
            !string.Equals(chrome.Tag?.ToString(), expectedTag, StringComparison.Ordinal))
        {
            issues.Add($"{prefix}: 選択画面の全面背景がありません");
            return issues;
        }
        if (!BrushColorEquals(window.Background, expectedBackground) ||
            !IsOpaqueSolid(window.Background))
        {
            issues.Add($"{prefix}: Window背景がテーマ色ではありません");
        }
        if (!BrushColorEquals(chrome.Background, expectedBackground) ||
            !IsOpaqueSolid(chrome.Background))
        {
            issues.Add($"{prefix}: クライアント領域の外周背景がテーマ色ではありません");
        }
        if (chrome.Margin != new Thickness(0) ||
            chrome.Padding.Left < 13.5 || chrome.Padding.Top < 13.5 ||
            chrome.Padding.Right < 13.5 || chrome.Padding.Bottom < 13.5)
        {
            issues.Add($"{prefix}: 外周背景の内側余白が不正です");
        }
        if (!ReferenceEquals(window.Content, chrome) ||
            !chrome.IsVisible || chrome.ActualWidth <= 0 || chrome.ActualHeight <= 0)
        {
            issues.Add($"{prefix}: 外周背景がクライアント全面を覆っていません");
        }
        return issues;
    }

    private static List<string> InspectBulkDeleteDialog(
        BulkDeleteWindow window,
        string prefix)
    {
        List<string> issues = new();
        if (window.Content is not Border root ||
            root.ActualWidth <= 0 || root.ActualHeight <= 0)
        {
            issues.Add($"{prefix}: 一括削除選択画面のルート領域を描画できません");
            return issues;
        }

        issues.AddRange(InspectPickerClientChrome(window, root, prefix));
        ItemsControl? list = window.FindName("DeletePalList") as ItemsControl;
        Button? confirmButton = window.FindName("ConfirmButton") as Button;
        Button? cancelButton = window.FindName("CancelButton") as Button;
        if (list is null || confirmButton is null || cancelButton is null)
        {
            issues.Add($"{prefix}: 一括削除選択画面の必須操作部品がありません");
            return issues;
        }
        int visibleRows = list.Items.Count;
        int checkedRows = Descendants<CheckBox>(list).Count(item => item.IsChecked == true);
        if (visibleRows < 1 || visibleRows > 8)
        {
            issues.Add($"{prefix}: 削除候補の1ページ表示数が不正です ({visibleRows})");
        }
        if (checkedRows != 0 || window.SelectedPals.Count != 0)
        {
            issues.Add($"{prefix}: 一括削除画面が初期状態で対象を選択しています");
        }
        foreach (CheckBox checkBox in Descendants<CheckBox>(list).Where(item => item.IsVisible))
        {
            Rect rowBounds = new(
                checkBox.TransformToAncestor(list).Transform(new Point(0, 0)),
                new Size(checkBox.ActualWidth, checkBox.ActualHeight));
            if (rowBounds.Top < -0.5 || rowBounds.Bottom > list.ActualHeight + 0.5)
            {
                issues.Add($"{prefix}: 削除候補行が一覧の表示領域から切れています");
                break;
            }
        }
        if (!cancelButton.IsCancel || !cancelButton.IsDefault || confirmButton.IsDefault)
        {
            issues.Add($"{prefix}: 一括削除画面の既定キーボード操作が安全ではありません");
        }
        foreach ((string name, Button button) in new[]
        {
            ("事前検証", confirmButton),
            ("キャンセル", cancelButton),
        })
        {
            if (!button.IsVisible || button.ActualWidth <= 0 || button.ActualHeight <= 0)
            {
                issues.Add($"{prefix}: {name}ボタンが表示されていません");
                continue;
            }
            Rect bounds = new(
                button.TransformToAncestor(root).Transform(new Point(0, 0)),
                new Size(button.ActualWidth, button.ActualHeight));
            if (bounds.Left < -0.5 || bounds.Top < -0.5 ||
                bounds.Right > root.ActualWidth + 0.5 ||
                bounds.Bottom > root.ActualHeight + 0.5)
            {
                issues.Add($"{prefix}: {name}ボタンが表示領域外です");
            }
        }
        Rect workArea = SystemParameters.WorkArea;
        if (window.ActualWidth > workArea.Width + 0.5 ||
            window.ActualHeight > workArea.Height + 0.5 ||
            window.Left < workArea.Left - 0.5 ||
            window.Top < workArea.Top - 0.5 ||
            window.Left + window.ActualWidth > workArea.Right + 0.5 ||
            window.Top + window.ActualHeight > workArea.Bottom + 0.5)
        {
            issues.Add($"{prefix}: 一括削除選択画面が作業領域内に収まりません");
        }
        return issues;
    }

    private static List<string> InspectSaveConfirmationDialog(
        SaveConfirmationWindow window,
        string prefix)
    {
        List<string> issues = new();
        if (window.Content is not Border root ||
            root.ActualWidth <= 0 || root.ActualHeight <= 0)
        {
            issues.Add($"{prefix}: 保存確認画面のルート領域を描画できません");
            return issues;
        }

        issues.AddRange(InspectPickerClientChrome(window, root, prefix));
        ScrollViewer? scrollViewer = window.FindName("DiffScrollViewer") as ScrollViewer;
        Button? confirmButton = window.FindName("ConfirmButton") as Button;
        Button? cancelButton = window.FindName("CancelButton") as Button;
        if (scrollViewer is null || confirmButton is null || cancelButton is null)
        {
            issues.Add($"{prefix}: 保存確認画面の必須操作部品がありません");
            return issues;
        }
        if (!scrollViewer.IsVisible || scrollViewer.ViewportHeight <= 0 ||
            scrollViewer.ExtentHeight <= scrollViewer.ViewportHeight + 0.5 ||
            scrollViewer.ScrollableHeight <= 0 ||
            scrollViewer.ComputedVerticalScrollBarVisibility != Visibility.Visible)
        {
            issues.Add($"{prefix}: 長い差分を本文スクロールで確認できません");
        }
        if (!cancelButton.IsCancel || !cancelButton.IsDefault || confirmButton.IsDefault)
        {
            issues.Add($"{prefix}: 保存確認の既定キーボード操作が安全ではありません");
        }
        foreach ((string name, Button button) in new[]
        {
            ("保存", confirmButton),
            ("戻る", cancelButton),
        })
        {
            if (!button.IsVisible || button.ActualWidth <= 0 || button.ActualHeight <= 0)
            {
                issues.Add($"{prefix}: {name}ボタンが表示されていません");
                continue;
            }
            Rect bounds = new(
                button.TransformToAncestor(root).Transform(new Point(0, 0)),
                new Size(button.ActualWidth, button.ActualHeight));
            if (bounds.Left < -0.5 || bounds.Top < -0.5 ||
                bounds.Right > root.ActualWidth + 0.5 ||
                bounds.Bottom > root.ActualHeight + 0.5)
            {
                issues.Add($"{prefix}: {name}ボタンが確認画面の表示領域外です");
            }
        }

        Rect workArea = SystemParameters.WorkArea;
        if (window.ActualWidth > workArea.Width + 0.5 ||
            window.ActualHeight > workArea.Height + 0.5 ||
            window.Left < workArea.Left - 0.5 ||
            window.Top < workArea.Top - 0.5 ||
            window.Left + window.ActualWidth > workArea.Right + 0.5 ||
            window.Top + window.ActualHeight > workArea.Bottom + 0.5)
        {
            issues.Add($"{prefix}: 保存確認画面が作業領域内に収まりません");
        }
        return issues;
    }

    private static bool IsOpaqueSolid(Brush? brush) =>
        brush is SolidColorBrush solid && solid.Color.A == byte.MaxValue && solid.Opacity >= 1;

    private static int InspectNumericGuardRules(List<string> issues)
    {
        int failures = 0;
        void Expect(
            string name,
            string candidate,
            decimal minimum,
            decimal maximum,
            int decimals,
            CandidateDecision expected,
            string expectedReplacement = "")
        {
            CandidateDecision actual = BoundedNumericInput.EvaluateCandidate(
                candidate,
                minimum,
                maximum,
                decimals,
                out string replacement);
            if (actual != expected ||
                (expected == CandidateDecision.Replace &&
                 !string.Equals(replacement, expectedReplacement, StringComparison.Ordinal)))
            {
                failures++;
                issues.Add(
                    $"bounded-numeric-rule:{name}: 判定が不正です " +
                    $"({actual}/{replacement}、期待={expected}/{expectedReplacement})");
            }
        }

        Expect("maximum-accepted", "80", 1, 80, 0, CandidateDecision.Accept);
        Expect("above-maximum-clamped", "81", 1, 80, 0, CandidateDecision.Replace, "80");
        Expect("below-minimum-clamped", "0", 1, 80, 0, CandidateDecision.Replace, "1");
        Expect("empty-edit-accepted", "", 1, 80, 0, CandidateDecision.Accept);
        Expect("negative-rejected", "-1", 0, 100, 0, CandidateDecision.Reject);
        Expect("exponent-rejected", "1e2", 0, 100, 0, CandidateDecision.Reject);
        Expect("nan-rejected", "NaN", 0, 100, 3, CandidateDecision.Reject);
        Expect("infinity-rejected", "Infinity", 0, 100, 3, CandidateDecision.Reject);
        Expect("huge-paste-clamped", new string('9', 120), 0, 100, 0, CandidateDecision.Replace, "100");
        // Ctrl+X/context-menu Cut removes the selection through a routed
        // command, not PreviewTextInput.  Removing a decimal point must still
        // be evaluated and clamped before the command mutates the TextBox.
        Expect("cut-decimal-point-clamped", "9999", 0, 10, 3, CandidateDecision.Replace, "10");
        Expect("decimal-accepted", "0.001", 0, 100, 3, CandidateDecision.Accept);
        Expect("decimal-tail-accepted", "1.230", 0, 100, 3, CandidateDecision.Accept);
        Expect("decimal-point-normalized", ".", 0, 100, 3, CandidateDecision.Replace, "0.");
        Expect("fourth-decimal-rejected", "0.0001", 0, 100, 3, CandidateDecision.Reject);
        Expect("multiple-points-rejected", "1.2.3", 0, 100, 3, CandidateDecision.Reject);
        Expect("integer-decimal-rejected", "1.0", 0, 100, 0, CandidateDecision.Reject);

        TextBox cutTextBox = new() { Text = "9.999" };
        BoundedNumericInput.SetMinimum(cutTextBox, 0);
        BoundedNumericInput.SetMaximum(cutTextBox, 10);
        BoundedNumericInput.SetDecimalPlaces(cutTextBox, 3);
        BoundedNumericInput.SetIsEnabled(cutTextBox, true);
        cutTextBox.Select(1, 1);
        ApplicationCommands.Cut.Execute(null, cutTextBox);
        if (!string.Equals(cutTextBox.Text, "10", StringComparison.Ordinal))
        {
            failures++;
            issues.Add(
                "bounded-numeric-cut-route: 小数点のCutを上限値へ補正しません " +
                $"({cutTextBox.Text}、期待=10)");
        }
        BoundedNumericInput.SetIsEnabled(cutTextBox, false);
        return failures;
    }

    private static List<string> InspectBoundedNumericInputs(
        FrameworkElement root,
        string prefix,
        NumericInputAudit audit)
    {
        List<string> issues = new();
        Brush? inputBrush = Application.Current.Resources["InputBrush"] as Brush;
        Brush? foregroundBrush = Application.Current.Resources["ForegroundBrush"] as Brush;
        foreach (TextBox textBox in Descendants<TextBox>(root)
            .Where(BoundedNumericInput.GetIsEnabled))
        {
            BindingExpression? binding = textBox.GetBindingExpression(TextBox.TextProperty);
            string id = binding?.ParentBinding.Path.Path ?? string.Empty;
            (decimal Minimum, decimal Maximum, int Decimals)? expected = id switch
            {
                "Level" => (1, 80, 0),
                "Exp" => (0, 144_829_235, 0),
                "Hp" => (0, 9_223_372_036_854_775, 3),
                "HpIv" or "AttackIv" or "DefenseIv" or "MeleeIv" => (0, 100, 0),
                "CondensationRank" => (1, 5, 0),
                "FriendshipPoints" => (0, 250_000, 0),
                "SoulHp" or "SoulAttack" or "SoulDefense" or "SoulWorkSpeed" => (0, 20, 0),
                "FavoriteIndex" => (0, 3, 0),
                "CountText" => (1, 100, 0),
                _ => null,
            };
            int before = issues.Count;
            if (expected is null)
            {
                issues.Add($"{prefix}: 未監査の上限付き数値欄があります: {id}");
                continue;
            }
            if (BoundedNumericInput.GetMinimum(textBox) != expected.Value.Minimum ||
                BoundedNumericInput.GetMaximum(textBox) != expected.Value.Maximum ||
                BoundedNumericInput.GetDecimalPlaces(textBox) != expected.Value.Decimals)
            {
                issues.Add(
                    $"{prefix}: {id}の数値範囲が不正です " +
                    $"({BoundedNumericInput.GetMinimum(textBox)}～" +
                    $"{BoundedNumericInput.GetMaximum(textBox)} / " +
                    $"小数{BoundedNumericInput.GetDecimalPlaces(textBox)}桁)");
            }
            if (!BrushColorEquals(textBox.Background, inputBrush) ||
                !IsOpaqueSolid(textBox.Background))
            {
                issues.Add($"{prefix}: {id}の数値入力背景がテーマ色ではありません");
            }
            if (!BrushColorEquals(textBox.Foreground, foregroundBrush) ||
                !IsOpaqueSolid(textBox.Foreground))
            {
                issues.Add($"{prefix}: {id}の数値入力文字がテーマ色ではありません");
            }
            double contrast = ContrastRatio(textBox.Foreground, textBox.Background);
            audit.MinimumContrast = Math.Min(audit.MinimumContrast, contrast);
            if (contrast < 4.5)
            {
                issues.Add($"{prefix}: {id}の数値入力コントラストが不足しています ({contrast:F2}:1)");
            }
            if (!textBox.IsVisible || textBox.ActualWidth <= 0 || textBox.ActualHeight <= 0)
            {
                issues.Add($"{prefix}: {id}の数値入力欄が表示されていません");
            }
            if (issues.Count == before)
            {
                audit.ValidatedIds.Add(id);
            }
        }
        return issues;
    }

    private static double ContrastRatio(Brush? foreground, Brush? background)
    {
        if (foreground is not SolidColorBrush foregroundSolid ||
            background is not SolidColorBrush backgroundSolid)
        {
            return 0;
        }
        double foregroundLuminance = RelativeLuminance(foregroundSolid.Color);
        double backgroundLuminance = RelativeLuminance(backgroundSolid.Color);
        return (Math.Max(foregroundLuminance, backgroundLuminance) + 0.05) /
            (Math.Min(foregroundLuminance, backgroundLuminance) + 0.05);
    }

    private static List<string> InspectBusyOverlay(
        MainWindow window,
        string prefix,
        out double minimumContrast)
    {
        List<string> issues = new();
        minimumContrast = double.PositiveInfinity;
        if (window.FindName("BusyOverlay") is not Border overlay ||
            window.FindName("BusyCard") is not Border card ||
            window.FindName("BusySpinner") is not FrameworkElement spinner ||
            window.FindName("BusyMessage") is not TextBlock message ||
            window.FindName("BusyElapsed") is not TextBlock elapsed)
        {
            issues.Add($"{prefix}: ローディング表示の必須要素が見つかりません");
            minimumContrast = 0;
            return issues;
        }

        FrameworkElement root = window.Content as FrameworkElement ?? window;
        if (!overlay.IsVisible || overlay.Visibility != Visibility.Visible ||
            overlay.ActualWidth + 0.75 < root.ActualWidth ||
            overlay.ActualHeight + 0.75 < root.ActualHeight)
        {
            issues.Add(
                $"{prefix}: オーバーレイが画面全体を覆っていません " +
                $"({overlay.ActualWidth:F1}x{overlay.ActualHeight:F1} / " +
                $"{root.ActualWidth:F1}x{root.ActualHeight:F1})");
        }
        foreach ((FrameworkElement element, string name) in new[]
        {
            (card, "カード"),
            (spinner, "スピナー"),
            (message, "処理メッセージ"),
            (elapsed, "経過時間"),
        })
        {
            if (!element.IsVisible || element.ActualWidth <= 0 || element.ActualHeight <= 0)
            {
                issues.Add(
                    $"{prefix}: {name}が表示されていません " +
                    $"({element.ActualWidth:F1}x{element.ActualHeight:F1})");
            }
        }
        try
        {
            Rect cardBounds = card.TransformToAncestor(root).TransformBounds(
                new Rect(0, 0, card.ActualWidth, card.ActualHeight));
            Rect rootBounds = new(0, 0, root.ActualWidth, root.ActualHeight);
            if (!rootBounds.Contains(cardBounds.TopLeft) ||
                !rootBounds.Contains(cardBounds.BottomRight))
            {
                issues.Add($"{prefix}: ローディングカードが画面外へ欠けています");
            }
        }
        catch (InvalidOperationException)
        {
            issues.Add($"{prefix}: ローディングカードの画面位置を検証できません");
        }

        Brush? background = card.Background ??
            Application.Current.Resources["SurfaceBrush"] as Brush;
        foreach (TextBlock text in Descendants<TextBlock>(card))
        {
            double contrast = ContrastRatio(text.Foreground, background);
            minimumContrast = Math.Min(minimumContrast, contrast);
        }
        if (!double.IsFinite(minimumContrast) || minimumContrast < 4.5)
        {
            issues.Add(
                $"{prefix}: ローディング文字のコントラストが不足しています " +
                $"({minimumContrast:F2}:1)");
        }
        return issues;
    }

    private static double RelativeLuminance(Color color)
    {
        static double Linear(byte channel)
        {
            double value = channel / 255d;
            return value <= 0.04045
                ? value / 12.92
                : Math.Pow((value + 0.055) / 1.055, 2.4);
        }
        return 0.2126 * Linear(color.R) +
            0.7152 * Linear(color.G) +
            0.0722 * Linear(color.B);
    }

    private static List<string> InspectClosedComboBoxes(
        FrameworkElement root,
        string prefix,
        ClosedComboAudit audit)
    {
        List<string> issues = new();
        HashSet<string> fixedTags = new(StringComparer.Ordinal)
        {
            "WorldSelector",
            "UserSelector",
            "LocationSelector",
            "GenderSelector",
        };
        Brush? inputBrush = Application.Current.Resources["InputBrush"] as Brush;
        Brush? surfaceAltBrush = Application.Current.Resources["SurfaceAltBrush"] as Brush;
        Brush? foregroundBrush = Application.Current.Resources["ForegroundBrush"] as Brush;
        Brush? mutedBrush = Application.Current.Resources["MutedBrush"] as Brush;

        foreach (ComboBox selector in Descendants<ComboBox>(root))
        {
            string tag = selector.Tag?.ToString() ?? string.Empty;
            string? id = fixedTags.Contains(tag)
                ? tag
                : tag == "WorkSuitabilityRank" &&
                    selector.DataContext is WorkSuitabilityItem workItem
                    ? $"WorkSuitabilityRank:{workItem.Id}"
                    : null;
            if (id is null)
            {
                continue;
            }

            int before = issues.Count;
            selector.IsDropDownOpen = false;
            selector.ApplyTemplate();
            selector.UpdateLayout();
            ToggleButton? toggle = selector.Template.FindName(
                "DropDownToggle",
                selector) as ToggleButton;
            if (toggle is null)
            {
                issues.Add($"{prefix}: {id}の閉じた選択面がありません");
                continue;
            }
            toggle.ApplyTemplate();
            toggle.UpdateLayout();
            Border? chrome = toggle.Template.FindName("ComboChrome", toggle) as Border;
            ContentPresenter? presenter = toggle.Template.FindName(
                "SelectionContent",
                toggle) as ContentPresenter;
            System.Windows.Shapes.Path? arrow = toggle.Template.FindName(
                "DropDownArrow",
                toggle) as System.Windows.Shapes.Path;
            Popup? popup = selector.Template.FindName("PART_Popup", selector) as Popup;
            Border? popupChrome = selector.Template.FindName(
                "PopupChrome",
                selector) as Border;
            if (chrome is null || presenter is null || arrow is null ||
                popup is null || popupChrome is null)
            {
                issues.Add($"{prefix}: {id}のテーマ部品が不足しています");
                continue;
            }

            Brush? expectedBackground = selector.IsEnabled ? inputBrush : surfaceAltBrush;
            Brush? expectedForeground = selector.IsEnabled ? foregroundBrush : mutedBrush;
            if (!BrushColorEquals(chrome.Background, expectedBackground) ||
                !IsOpaqueSolid(chrome.Background))
            {
                issues.Add($"{prefix}: {id}の閉じた背景がテーマ色ではありません");
            }
            Brush renderedForeground = Descendants<TextBlock>(toggle)
                .Where(text => text.IsVisible)
                .Select(text => text.Foreground)
                .FirstOrDefault() ?? TextElement.GetForeground(presenter);
            if (!BrushColorEquals(renderedForeground, expectedForeground) ||
                !IsOpaqueSolid(renderedForeground))
            {
                issues.Add($"{prefix}: {id}の閉じた文字色がテーマ色ではありません");
            }
            if (!BrushColorEquals(arrow.Fill, expectedForeground))
            {
                issues.Add($"{prefix}: {id}の展開矢印がテーマ色ではありません");
            }
            if (!BrushColorEquals(popupChrome.Background, inputBrush) ||
                !IsOpaqueSolid(popupChrome.Background))
            {
                issues.Add($"{prefix}: {id}の展開面背景がテーマ色ではありません");
            }
            double contrast = ContrastRatio(renderedForeground, chrome.Background);
            audit.MinimumContrast = Math.Min(audit.MinimumContrast, contrast);
            if (contrast < 4.5)
            {
                issues.Add($"{prefix}: {id}の閉じた文字コントラストが不足しています ({contrast:F2}:1)");
            }
            if (!selector.IsVisible || chrome.ActualWidth <= 0 || chrome.ActualHeight < 29.5 ||
                presenter.ActualWidth <= 0 || presenter.ActualHeight <= 0 ||
                selector.SelectionBoxItem is null)
            {
                issues.Add(
                    $"{prefix}: {id}の選択値または表示寸法が不正です " +
                    $"({chrome.ActualWidth:F1}x{chrome.ActualHeight:F1})");
            }
            string selectedText = selector.SelectionBoxItem?.ToString() ?? string.Empty;
            if (selectedText.Contains('\uFFFD'))
            {
                issues.Add($"{prefix}: {id}の選択値に文字化けがあります");
            }
            if (issues.Count == before)
            {
                audit.ValidatedIds.Add(id);
            }
        }
        return issues;
    }

    private static List<string> Inspect(
        Window window,
        string prefix,
        ClosedComboAudit? closedComboAudit = null,
        SelectedTabAudit? selectedTabAudit = null,
        NumericInputAudit? numericInputAudit = null)
    {
        List<string> issues = new();
        FrameworkElement? root = window.Content as FrameworkElement;
        if (root is null || root.ActualWidth <= 0 || root.ActualHeight <= 0)
        {
            issues.Add($"{prefix}: ルート領域を描画できません");
            return issues;
        }

        issues.AddRange(InspectPickerClientChrome(window, root, prefix));

        if (IsWorkSuitabilityTabSelected(window))
        {
            issues.AddRange(InspectWorkSuitability(root, prefix));
        }
        if (closedComboAudit is not null)
        {
            issues.AddRange(InspectClosedComboBoxes(root, prefix, closedComboAudit));
        }
        if (selectedTabAudit is not null)
        {
            issues.AddRange(InspectSelectedTabHeader(root, prefix, selectedTabAudit));
        }
        if (numericInputAudit is not null)
        {
            issues.AddRange(InspectBoundedNumericInputs(root, prefix, numericInputAudit));
        }

        foreach (FrameworkElement element in Descendants<FrameworkElement>(root))
        {
            if (element.Visibility != Visibility.Visible)
            {
                continue;
            }
            if (element.ActualWidth <= 0 || element.ActualHeight <= 0)
            {
                if (IsWorkSuitabilityVisual(element))
                {
                    issues.Add(
                        $"{prefix}: 作業適性要素が完全に潰れています " +
                        $"({element.GetType().Name}, {element.ActualWidth:F1}x{element.ActualHeight:F1})");
                }
                continue;
            }
            if (element is Button or TextBox or ComboBox or TabItem)
            {
                double desiredContentHeight = Math.Max(
                    0,
                    element.DesiredSize.Height - element.Margin.Top - element.Margin.Bottom);
                if (element.ActualHeight + 0.5 < Math.Min(desiredContentHeight, root.ActualHeight))
                {
                    issues.Add($"{prefix}: {element.GetType().Name}の高さが欠けています ({element.ActualHeight:F1} < {desiredContentHeight:F1})");
                }
            }
            if (element is TextBox textBox)
            {
                BindingExpression? binding = textBox.GetBindingExpression(TextBox.TextProperty);
                if (binding is not null && binding.HasError)
                {
                    issues.Add($"{prefix}: TextBoxバインドエラー: {binding.ParentBinding.Path.Path}");
                }
            }
        }
        return issues.Distinct(StringComparer.Ordinal).ToList();
    }

    private static List<string> InspectSelectedTabHeader(
        FrameworkElement root,
        string prefix,
        SelectedTabAudit audit)
    {
        List<string> issues = new();
        TabControl? tabControl = Descendants<TabControl>(root).FirstOrDefault();
        TabItem? selected = tabControl?.SelectedItem as TabItem;
        if (tabControl is null || selected is null || !selected.IsSelected)
        {
            issues.Add($"{prefix}: 選択中の編集タブがありません");
            return issues;
        }
        if (tabControl.Items.OfType<TabItem>().Count(item => item.IsSelected) != 1)
        {
            issues.Add($"{prefix}: 選択中の編集タブ数が1ではありません");
        }

        selected.ApplyTemplate();
        selected.UpdateLayout();
        Border? chrome = selected.Template.FindName("TabChrome", selected) as Border;
        ContentPresenter? header = selected.Template.FindName(
            "TabHeaderContent",
            selected) as ContentPresenter;
        if (chrome is null || header is null)
        {
            issues.Add($"{prefix}: テーマ対応タブ見出しの描画部品がありません");
            return issues;
        }

        Brush? expectedBackground = Application.Current.Resources["SelectionBrush"] as Brush;
        Brush? expectedForeground = Application.Current.Resources["ForegroundBrush"] as Brush;
        Brush? expectedBorder = Application.Current.Resources["AccentBrush"] as Brush;
        Brush renderedForeground = TextElement.GetForeground(header);
        if (!BrushColorEquals(chrome.Background, expectedBackground) ||
            !IsOpaqueSolid(chrome.Background))
        {
            issues.Add($"{prefix}: 選択タブの背景がテーマ色ではありません");
        }
        if (!BrushColorEquals(selected.Foreground, expectedForeground) ||
            !BrushColorEquals(renderedForeground, expectedForeground) ||
            !IsOpaqueSolid(renderedForeground))
        {
            issues.Add($"{prefix}: 選択タブの文字色がテーマ色ではありません");
        }
        if (!BrushColorEquals(chrome.BorderBrush, expectedBorder))
        {
            issues.Add($"{prefix}: 選択タブの枠がアクセント色ではありません");
        }
        if (Panel.GetZIndex(selected) < 1)
        {
            issues.Add($"{prefix}: 選択タブが前面に描画されていません");
        }

        double contrast = ContrastRatio(renderedForeground, chrome.Background);
        audit.MinimumContrast = Math.Min(audit.MinimumContrast, contrast);
        if (contrast < 4.5)
        {
            issues.Add($"{prefix}: 選択タブの文字コントラストが不足しています ({contrast:F2}:1)");
        }
        string headerText = selected.Header?.ToString() ?? string.Empty;
        if (header.Content?.ToString() != headerText || headerText.Length == 0 ||
            headerText.Contains('\uFFFD'))
        {
            issues.Add($"{prefix}: 選択タブの見出し文字が不正です");
        }
        if (!selected.IsVisible || !chrome.IsVisible || !header.IsVisible ||
            chrome.ActualWidth <= 0 || chrome.ActualHeight <= 0 ||
            header.ActualWidth <= 0 || header.ActualHeight <= 0)
        {
            issues.Add(
                $"{prefix}: 選択タブの表示寸法が不正です " +
                $"({chrome.ActualWidth:F1}x{chrome.ActualHeight:F1})");
        }
        if (issues.Count == 0)
        {
            audit.ValidatedHeaders.Add(headerText);
        }
        return issues;
    }

    private static bool IsWorkSuitabilityTabSelected(Window window)
    {
        return Descendants<TabControl>(window)
            .Select(control => control.SelectedItem)
            .OfType<TabItem>()
            .Any(tab => string.Equals(
                tab.Header?.ToString(),
                "作業・所有",
                StringComparison.Ordinal));
    }

    private static bool IsWorkSuitabilityVisual(FrameworkElement element)
    {
        return element.Tag is string tag &&
            (string.Equals(tag, "WorkSuitabilityJapaneseName", StringComparison.Ordinal) ||
             string.Equals(tag, "WorkSuitabilityRank", StringComparison.Ordinal));
    }

    private static List<string> InspectWorkSuitability(
        FrameworkElement root,
        string prefix)
    {
        List<string> issues = new();
        List<TextBlock> labels = Descendants<TextBlock>(root)
            .Where(label => string.Equals(
                label.Tag?.ToString(),
                "WorkSuitabilityJapaneseName",
                StringComparison.Ordinal))
            .ToList();
        List<ComboBox> rankSelectors = Descendants<ComboBox>(root)
            .Where(combo => string.Equals(
                combo.Tag?.ToString(),
                "WorkSuitabilityRank",
                StringComparison.Ordinal))
            .ToList();

        int expectedCount = WorkSuitabilityCatalog.All.Count;
        if (labels.Count != expectedCount)
        {
            issues.Add(
                $"{prefix}: 作業適性の日本語ラベル数が不正です " +
                $"({labels.Count}/{expectedCount})");
        }
        if (rankSelectors.Count != expectedCount)
        {
            issues.Add(
                $"{prefix}: 作業適性のランク選択数が不正です " +
                $"({rankSelectors.Count}/{expectedCount})");
        }

        HashSet<string> expectedIds = WorkSuitabilityCatalog.All
            .Select(definition => definition.Id)
            .ToHashSet(StringComparer.Ordinal);
        HashSet<string> expectedNames = WorkSuitabilityCatalog.All
            .Select(definition => definition.JapaneseName)
            .ToHashSet(StringComparer.Ordinal);
        HashSet<string> actualLabelIds = new(StringComparer.Ordinal);
        HashSet<string> actualNames = new(StringComparer.Ordinal);
        foreach (TextBlock label in labels)
        {
            if (label.DataContext is not WorkSuitabilityItem item)
            {
                issues.Add($"{prefix}: 作業適性の日本語ラベルへ項目モデルが割り当てられていません");
                continue;
            }
            actualLabelIds.Add(item.Id);
            actualNames.Add(label.Text ?? string.Empty);
            if (!string.Equals(label.Text, item.JapaneseName, StringComparison.Ordinal))
            {
                issues.Add(
                    $"{prefix}: 作業適性{item.Id}の日本語表示が不一致です " +
                    $"({label.Text ?? "<null>"} != {item.JapaneseName})");
            }
            if (label.Visibility != Visibility.Visible || !label.IsVisible)
            {
                issues.Add($"{prefix}: 作業適性{item.JapaneseName}が表示領域にありません");
                continue;
            }
            if (label.ActualWidth <= 0 || label.ActualHeight <= 0)
            {
                issues.Add(
                    $"{prefix}: 作業適性{item.JapaneseName}の表示寸法が0です " +
                    $"({label.ActualWidth:F1}x{label.ActualHeight:F1})");
                continue;
            }

            double pixelsPerDip = VisualTreeHelper.GetDpi(label).PixelsPerDip;
            FormattedText text = new(
                label.Text ?? string.Empty,
                CultureInfo.GetCultureInfo("ja-JP"),
                label.FlowDirection,
                new Typeface(
                    label.FontFamily,
                    label.FontStyle,
                    label.FontWeight,
                    label.FontStretch),
                label.FontSize,
                label.Foreground,
                pixelsPerDip);
            double availableWidth = Math.Max(
                0,
                label.ActualWidth - label.Padding.Left - label.Padding.Right);
            double availableHeight = Math.Max(
                0,
                label.ActualHeight - label.Padding.Top - label.Padding.Bottom);
            if (availableWidth + 0.75 < text.WidthIncludingTrailingWhitespace)
            {
                issues.Add(
                    $"{prefix}: 作業適性{item.JapaneseName}の文字幅が欠けています " +
                    $"({availableWidth:F1} < {text.WidthIncludingTrailingWhitespace:F1})");
            }
            if (availableHeight + 0.75 < text.Height)
            {
                issues.Add(
                    $"{prefix}: 作業適性{item.JapaneseName}の文字高さが欠けています " +
                    $"({availableHeight:F1} < {text.Height:F1})");
            }

            try
            {
                Rect bounds = label.TransformToAncestor(root).TransformBounds(
                    new Rect(0, 0, label.ActualWidth, label.ActualHeight));
                Rect rootBounds = new(0, 0, root.ActualWidth, root.ActualHeight);
                if (!rootBounds.Contains(bounds.TopLeft) ||
                    !rootBounds.Contains(bounds.BottomRight))
                {
                    issues.Add($"{prefix}: 作業適性{item.JapaneseName}が画面領域外へ欠けています");
                }
            }
            catch (InvalidOperationException)
            {
                issues.Add($"{prefix}: 作業適性{item.JapaneseName}の画面位置を検証できません");
            }
        }

        HashSet<string> actualRankIds = new(StringComparer.Ordinal);
        foreach (ComboBox selector in rankSelectors)
        {
            if (selector.DataContext is not WorkSuitabilityItem item)
            {
                issues.Add($"{prefix}: 作業適性のランク選択へ項目モデルが割り当てられていません");
                continue;
            }
            actualRankIds.Add(item.Id);
            if (selector.Visibility != Visibility.Visible || !selector.IsVisible ||
                selector.ActualWidth <= 0 || selector.ActualHeight <= 0)
            {
                issues.Add(
                    $"{prefix}: 作業適性{item.JapaneseName}のランク選択が欠けています " +
                    $"({selector.ActualWidth:F1}x{selector.ActualHeight:F1})");
            }
            IReadOnlyList<int> options = selector.Items.Cast<object>()
                .Select(value => value is int rank ? rank : int.MinValue)
                .ToArray();
            if (!options.SequenceEqual(WorkSuitabilityCatalog.RankOptions))
            {
                issues.Add($"{prefix}: 作業適性{item.JapaneseName}の候補が0～10ではありません");
            }
        }

        if (!actualLabelIds.SetEquals(expectedIds) ||
            !actualRankIds.SetEquals(expectedIds) ||
            !actualNames.SetEquals(expectedNames))
        {
            issues.Add($"{prefix}: 作業適性13種のIDまたは日本語表示集合が不一致です");
        }
        return issues.Distinct(StringComparer.Ordinal).ToList();
    }

    private static IEnumerable<T> Descendants<T>(DependencyObject root) where T : DependencyObject
    {
        int count = VisualTreeHelper.GetChildrenCount(root);
        for (int index = 0; index < count; index++)
        {
            DependencyObject child = VisualTreeHelper.GetChild(root, index);
            if (child is T match)
            {
                yield return match;
            }
            foreach (T descendant in Descendants<T>(child))
            {
                yield return descendant;
            }
        }
    }

    private static double Render(
        FrameworkElement target,
        string path,
        double scale,
        double minimumOpaqueCoverage)
    {
        FrameworkElement root = target is Window { Content: FrameworkElement content }
            ? content
            : target;
        root.UpdateLayout();
        int width = Math.Max(1, (int)Math.Ceiling(root.ActualWidth * scale));
        int height = Math.Max(1, (int)Math.Ceiling(root.ActualHeight * scale));
        RenderTargetBitmap bitmap = new(
            width,
            height,
            96 * scale,
            96 * scale,
            PixelFormats.Pbgra32);
        // Rendering an attached FrameworkElement directly can preserve stale
        // dirty-region state after a TabControl switches content. That made a
        // partially transparent bitmap look like a successful capture. Paint
        // the complete visual through a fresh DrawingVisual for every image.
        DrawingVisual snapshot = new();
        using (DrawingContext context = snapshot.RenderOpen())
        {
            VisualBrush brush = new(root)
            {
                AlignmentX = AlignmentX.Left,
                AlignmentY = AlignmentY.Top,
                Stretch = Stretch.None,
            };
            context.DrawRectangle(
                brush,
                null,
                new Rect(0, 0, root.ActualWidth, root.ActualHeight));
        }
        bitmap.Render(snapshot);
        bitmap.Freeze();

        // Release evidence must cover the whole client area. Reject both an
        // all-transparent result and a stale partial frame with large holes.
        int stride = checked(width * 4);
        static (byte[] Pixels, double Coverage) ReadCoverage(
            RenderTargetBitmap candidate,
            int candidateWidth,
            int candidateHeight,
            int candidateStride)
        {
            byte[] candidatePixels = new byte[checked(candidateStride * candidateHeight)];
            candidate.CopyPixels(candidatePixels, candidateStride, 0);
            int opaquePixelCount = 0;
            for (int offset = 3; offset < candidatePixels.Length; offset += 4)
            {
                if (candidatePixels[offset] == byte.MaxValue)
                {
                    opaquePixelCount++;
                }
            }
            return (
                candidatePixels,
                opaquePixelCount / (double)(candidateWidth * candidateHeight));
        }

        (byte[] pixels, double opaqueCoverage) = ReadCoverage(
            bitmap,
            width,
            height,
            stride);
        if (opaqueCoverage < minimumOpaqueCoverage)
        {
            // Popup HWNDs can occasionally produce an empty VisualBrush on
            // their first frame. A direct visual render uses an independent
            // WPF path. Keep whichever path has greater opaque coverage, but
            // never lower the release threshold.
            RenderTargetBitmap directBitmap = new(
                width,
                height,
                96 * scale,
                96 * scale,
                PixelFormats.Pbgra32);
            directBitmap.Render(root);
            directBitmap.Freeze();
            (byte[] directPixels, double directCoverage) = ReadCoverage(
                directBitmap,
                width,
                height,
                stride);
            if (directCoverage > opaqueCoverage)
            {
                bitmap = directBitmap;
                pixels = directPixels;
                opaqueCoverage = directCoverage;
            }
        }
        if (opaqueCoverage < minimumOpaqueCoverage)
        {
            throw new InvalidOperationException(
                "描画検証画像の不透明領域が不足しています。" +
                $" OpaqueCoverage={opaqueCoverage:P2}, Required={minimumOpaqueCoverage:P2}," +
                $" IsVisible={root.IsVisible}, IsLoaded={root.IsLoaded}, Visibility={root.Visibility}," +
                $" Actual={root.ActualWidth:F1}x{root.ActualHeight:F1}," +
                $" Source={PresentationSource.FromVisual(root) is not null}," +
                $" Children={VisualTreeHelper.GetChildrenCount(root)}");
        }

        double edgeColorMatch = 1.0;
        if (root is Border
            {
                Tag: string chromeTag,
                Background: SolidColorBrush expectedEdgeBrush,
            } &&
            (string.Equals(chromeTag, "PickerClientChrome", StringComparison.Ordinal) ||
             string.Equals(chromeTag, "DuplicateCountClientChrome", StringComparison.Ordinal) ||
             string.Equals(chromeTag, "BulkDeleteClientChrome", StringComparison.Ordinal) ||
             string.Equals(chromeTag, "SaveConfirmationClientChrome", StringComparison.Ordinal)))
        {
            int edgeDepth = Math.Max(1, (int)Math.Ceiling(4 * scale));
            edgeColorMatch = EdgeColorMatchRatio(
                pixels,
                width,
                height,
                stride,
                expectedEdgeBrush.Color,
                edgeDepth);
            if (edgeColorMatch < 0.995)
            {
                throw new InvalidOperationException(
                    "選択画面の外周にテーマ外の色があります。" +
                    $" EdgeColorMatch={edgeColorMatch:P2}, Path={path}");
            }
        }

        PngBitmapEncoder encoder = new();
        encoder.Frames.Add(BitmapFrame.Create(bitmap));
        using FileStream stream = File.Create(path);
        encoder.Save(stream);
        return edgeColorMatch;
    }

    private static void WarmUpRenderTargetBitmap(FrameworkElement target)
    {
        FrameworkElement root = target is Window { Content: FrameworkElement content }
            ? content
            : target;
        root.UpdateLayout();
        int width = Math.Max(1, (int)Math.Ceiling(root.ActualWidth));
        int height = Math.Max(1, (int)Math.Ceiling(root.ActualHeight));
        RenderTargetBitmap bitmap = new(
            width,
            height,
            96,
            96,
            PixelFormats.Pbgra32);
        bitmap.Render(root);
    }

    private static double EdgeColorMatchRatio(
        byte[] pixels,
        int width,
        int height,
        int stride,
        Color expected,
        int edgeDepth)
    {
        int depth = Math.Clamp(edgeDepth, 1, Math.Max(1, Math.Min(width, height) / 2));
        long matching = 0;
        long total = 0;

        bool Matches(int x, int y)
        {
            int offset = checked(y * stride + x * 4);
            const int tolerance = 2;
            return Math.Abs(pixels[offset] - expected.B) <= tolerance &&
                Math.Abs(pixels[offset + 1] - expected.G) <= tolerance &&
                Math.Abs(pixels[offset + 2] - expected.R) <= tolerance &&
                Math.Abs(pixels[offset + 3] - expected.A) <= tolerance;
        }

        for (int y = 0; y < height; y++)
        {
            for (int x = 0; x < width; x++)
            {
                if (x >= depth && x < width - depth &&
                    y >= depth && y < height - depth)
                {
                    continue;
                }
                total++;
                if (Matches(x, y))
                {
                    matching++;
                }
            }
        }
        return total == 0 ? 0 : matching / (double)total;
    }

    private static async Task PresentAsync(Window window)
    {
        window.UpdateLayout();
        // Yield the UI thread through a real render pass.  A synchronous nested
        // Dispatcher.Invoke does not release WPF's scene while this runner owns
        // the dispatcher callback, which leaves the HWND client area unpainted.
        await window.Dispatcher.InvokeAsync(
            static () => { },
            DispatcherPriority.Render);
        await Task.Delay(100);
        window.UpdateLayout();
    }

}
