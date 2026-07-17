[CmdletBinding()]
param(
    [switch]$InstallDependencies,
    [switch]$Windowed,
    [ValidatePattern('^[A-Za-z0-9._-]+$')]
    [string]$DistDirectoryName = "dist_uid_editor"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Root = [System.IO.Path]::GetFullPath($PSScriptRoot)
Set-Location -LiteralPath $Root

function Invoke-CheckedPython {
    param(
        [Parameter(Mandatory = $true)]
        [string[]]$Arguments
    )

    & $script:PythonExecutable @script:PythonPrefix @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Python command failed with exit code $($LASTEXITCODE): $($Arguments -join ' ')"
    }
}

function Test-StrictChildPath {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,

        [Parameter(Mandatory = $true)]
        [string]$ParentDirectory
    )

    $ResolvedPath = [System.IO.Path]::GetFullPath($Path).TrimEnd(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar
    )
    $ResolvedParent = [System.IO.Path]::GetFullPath($ParentDirectory).TrimEnd(
        [System.IO.Path]::DirectorySeparatorChar,
        [System.IO.Path]::AltDirectorySeparatorChar
    ) + [System.IO.Path]::DirectorySeparatorChar
    return $ResolvedPath.StartsWith(
        $ResolvedParent,
        [System.StringComparison]::OrdinalIgnoreCase
    )
}

function Assert-ExecutableVersion {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,

        [Parameter(Mandatory = $true)]
        [string]$ExpectedVersion
    )

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Cannot inspect the version of a missing executable: $Path"
    }
    $ExpectedNumericVersion = "$ExpectedVersion.0"
    $Info = [System.Diagnostics.FileVersionInfo]::GetVersionInfo(
        [System.IO.Path]::GetFullPath($Path)
    )
    $NumericFileVersion = "{0}.{1}.{2}.{3}" -f @(
        $Info.FileMajorPart,
        $Info.FileMinorPart,
        $Info.FileBuildPart,
        $Info.FilePrivatePart
    )
    $NumericProductVersion = "{0}.{1}.{2}.{3}" -f @(
        $Info.ProductMajorPart,
        $Info.ProductMinorPart,
        $Info.ProductBuildPart,
        $Info.ProductPrivatePart
    )
    $FileVersion = [string]$Info.FileVersion
    $ProductVersion = [string]$Info.ProductVersion
    $ProductVersionMatches = (
        $ProductVersion -eq $ExpectedVersion -or
        $ProductVersion -eq $ExpectedNumericVersion -or
        $ProductVersion.StartsWith(
            "$ExpectedVersion+",
            [System.StringComparison]::Ordinal
        ) -or
        $ProductVersion.StartsWith(
            "$ExpectedNumericVersion+",
            [System.StringComparison]::Ordinal
        )
    )
    if ($NumericFileVersion -ne $ExpectedNumericVersion -or
        $NumericProductVersion -ne $ExpectedNumericVersion -or
        $FileVersion -ne $ExpectedNumericVersion -or
        -not $ProductVersionMatches) {
        throw (
            "Executable version mismatch: $Path; " +
            "expected=$ExpectedNumericVersion; " +
            "numeric-file=$NumericFileVersion; numeric-product=$NumericProductVersion; " +
            "file=$FileVersion; product=$ProductVersion"
        )
    }
    Write-Host (
        "Executable version verified: $Path " +
        "(file=$FileVersion, product=$ProductVersion, numeric=$NumericFileVersion)"
    )
}

function Invoke-WpfLayoutSmokeTest {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ExecutablePath,

        [Parameter(Mandatory = $true)]
        [string]$BuildWorkDirectory
    )

    # Use a unique child of the OS temporary directory.  In particular, never
    # place smoke-test output beside a Palworld world or Level.sav.
    $TemporaryRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath())
    $SmokeLeafName = "PalworldUIDPalEditor-layout-smoke-$([Guid]::NewGuid().ToString('N'))"
    $SmokeOutputDirectory = [System.IO.Path]::GetFullPath(
        (Join-Path $TemporaryRoot $SmokeLeafName)
    )
    if (-not (Test-StrictChildPath -Path $SmokeOutputDirectory -ParentDirectory $TemporaryRoot)) {
        throw "Refusing to use a layout-smoke directory outside the OS temporary directory: $SmokeOutputDirectory"
    }
    if ($SmokeOutputDirectory.IndexOf('"') -ge 0) {
        throw "The layout-smoke output path contains an unsupported quote character: $SmokeOutputDirectory"
    }
    if (Test-Path -LiteralPath $SmokeOutputDirectory) {
        throw "The unique layout-smoke output path already exists: $SmokeOutputDirectory"
    }
    New-Item -ItemType Directory -Path $SmokeOutputDirectory | Out-Null

    $Process = $null
    $SmokeSucceeded = $false
    try {
        Write-Host "Running the published XAML/WPF layout smoke test..."
        $StartInfo = New-Object System.Diagnostics.ProcessStartInfo
        $StartInfo.FileName = [System.IO.Path]::GetFullPath($ExecutablePath)
        $StartInfo.Arguments = "--layout-smoke-test --output `"$SmokeOutputDirectory`""
        $StartInfo.UseShellExecute = $false
        $StartInfo.CreateNoWindow = $true

        $Process = New-Object System.Diagnostics.Process
        $Process.StartInfo = $StartInfo
        if (-not $Process.Start()) {
            throw "The published XAML/WPF GUI layout-smoke process could not be started."
        }
        if (-not $Process.WaitForExit(180000)) {
            try {
                $Process.Kill()
                $Process.WaitForExit()
            }
            catch {
                Write-Warning "The timed-out layout-smoke process could not be stopped cleanly: $($_.Exception.Message)"
            }
            throw "The published XAML/WPF GUI layout-smoke test exceeded the 180-second timeout."
        }
        $SmokeExitCode = $Process.ExitCode

        $FatalErrorPath = Join-Path $SmokeOutputDirectory "fatal-error.txt"
        if (Test-Path -LiteralPath $FatalErrorPath -PathType Leaf) {
            $FatalError = (Get-Content -LiteralPath $FatalErrorPath -Raw -Encoding UTF8).Trim()
            throw "The published XAML/WPF GUI reported a fatal layout-smoke error: $FatalError"
        }
        if ($SmokeExitCode -ne 0) {
            throw "The published XAML/WPF GUI layout-smoke test failed with exit code $SmokeExitCode. Artifacts: $SmokeOutputDirectory"
        }

        $ReportPath = Join-Path $SmokeOutputDirectory "layout-smoke.json"
        if (-not (Test-Path -LiteralPath $ReportPath -PathType Leaf)) {
            throw "The published XAML/WPF GUI did not create layout-smoke.json. Artifacts: $SmokeOutputDirectory"
        }
        try {
            $Report = Get-Content -LiteralPath $ReportPath -Raw -Encoding UTF8 | ConvertFrom-Json
        }
        catch {
            throw "layout-smoke.json is not valid JSON: $($_.Exception.Message)"
        }

        foreach ($RequiredProperty in @(
            "status", "issue_count", "issues", "cases", "capture_status",
            "capture_error", "rendered_image_count", "icon_files_found", "icon_files_expected",
            "layout_themes_tested", "render_scales", "backend_protocol_status",
            "backend_version", "backend_catalog_id", "backend_character_count",
            "backend_japanese_sample", "closed_combo_expected",
            "closed_combo_validated", "closed_combo_minimum_contrast",
            "selected_tab_expected", "selected_tab_validated",
            "selected_tab_minimum_contrast", "bounded_numeric_expected",
            "bounded_numeric_validated", "bounded_numeric_minimum_contrast",
            "bounded_numeric_guard_failures", "pal_picker_themes_validated",
            "pal_picker_edge_minimum_match", "pal_picker_visible_scrollbars",
            "skill_picker_frame_themes_validated",
            "skill_picker_visible_horizontal_scrollbars",
            "tooltip_themes_validated", "tooltip_minimum_contrast",
            "duplicate_count_dialog_themes_validated",
            "duplicate_count_dialog_edge_minimum_match",
            "bulk_delete_dialog_themes_validated",
            "bulk_delete_dialog_edge_minimum_match",
            "bulk_delete_visible_scrollbars",
            "save_confirmation_dialog_themes_validated",
            "save_confirmation_dialog_edge_minimum_match",
            "busy_overlay_themes_validated", "busy_overlay_minimum_contrast"
        )) {
            if ($null -eq $Report.PSObject.Properties[$RequiredProperty]) {
                throw "layout-smoke.json is missing required property '$RequiredProperty'."
            }
        }
        if ([string]$Report.status -ne "ok") {
            throw "The layout-smoke report status is '$($Report.status)', expected 'ok'."
        }
        if ([int]$Report.issue_count -ne 0 -or @($Report.issues).Count -ne 0) {
            throw "The layout-smoke report contains $($Report.issue_count) layout issue(s): $(@($Report.issues) -join '; ')"
        }
        # `characters` is intentionally the Pal-form catalog (including save
        # forms such as BOSS_*), not the old mixed character/NPC table. Keep
        # this threshold aligned with LayoutSmokeRunner's Pal-only contract.
        if ([string]$Report.backend_protocol_status -ne "ok" -or
            [int]$Report.backend_character_count -lt 700 -or
            [string]$Report.backend_japanese_sample -ne "メルパカ" -or
            [string]$Report.backend_japanese_sample -match [char]0xFFFD) {
            throw "The WPF/backend UTF-8 JSON protocol audit failed."
        }
        if ([int]$Report.closed_combo_expected -ne 17 -or
            [int]$Report.closed_combo_validated.light -ne 17 -or
            [int]$Report.closed_combo_validated.dark -ne 17 -or
            [double]$Report.closed_combo_minimum_contrast.light -lt 4.5 -or
            [double]$Report.closed_combo_minimum_contrast.dark -lt 4.5) {
            throw "Closed ComboBox theme audit failed: expected=$($Report.closed_combo_expected), light=$($Report.closed_combo_validated.light)/$($Report.closed_combo_minimum_contrast.light), dark=$($Report.closed_combo_validated.dark)/$($Report.closed_combo_minimum_contrast.dark)"
        }
        if ([int]$Report.selected_tab_expected -ne 5 -or
            [int]$Report.selected_tab_validated.light -ne 5 -or
            [int]$Report.selected_tab_validated.dark -ne 5 -or
            [double]$Report.selected_tab_minimum_contrast.light -lt 4.5 -or
            [double]$Report.selected_tab_minimum_contrast.dark -lt 4.5) {
            throw "Selected TabItem theme audit failed: expected=$($Report.selected_tab_expected), light=$($Report.selected_tab_validated.light)/$($Report.selected_tab_minimum_contrast.light), dark=$($Report.selected_tab_validated.dark)/$($Report.selected_tab_minimum_contrast.dark)"
        }
        if ([int]$Report.bounded_numeric_expected -ne 15 -or
            [int]$Report.bounded_numeric_validated.light -ne 15 -or
            [int]$Report.bounded_numeric_validated.dark -ne 15 -or
            [double]$Report.bounded_numeric_minimum_contrast.light -lt 4.5 -or
            [double]$Report.bounded_numeric_minimum_contrast.dark -lt 4.5 -or
            [int]$Report.bounded_numeric_guard_failures -ne 0) {
            throw "Bounded numeric input audit failed: expected=$($Report.bounded_numeric_expected), light=$($Report.bounded_numeric_validated.light)/$($Report.bounded_numeric_minimum_contrast.light), dark=$($Report.bounded_numeric_validated.dark)/$($Report.bounded_numeric_minimum_contrast.dark), guards=$($Report.bounded_numeric_guard_failures)"
        }
        if ([int]$Report.pal_picker_themes_validated -ne 2 -or
            [double]$Report.pal_picker_edge_minimum_match -lt 0.995 -or
            [int]$Report.pal_picker_visible_scrollbars -ne 0) {
            throw "Pal picker frame audit failed: themes=$($Report.pal_picker_themes_validated), edge=$($Report.pal_picker_edge_minimum_match), scrollbars=$($Report.pal_picker_visible_scrollbars)"
        }
        if ([int]$Report.skill_picker_frame_themes_validated -ne 2 -or
            [int]$Report.skill_picker_visible_horizontal_scrollbars -ne 0) {
            throw "Skill picker frame audit failed: themes=$($Report.skill_picker_frame_themes_validated), horizontal-scrollbars=$($Report.skill_picker_visible_horizontal_scrollbars)"
        }
        if ([int]$Report.tooltip_themes_validated -ne 2 -or
            [double]$Report.tooltip_minimum_contrast -lt 4.5) {
            throw "Tooltip theme audit failed: themes=$($Report.tooltip_themes_validated), contrast=$($Report.tooltip_minimum_contrast)"
        }
        if ([int]$Report.duplicate_count_dialog_themes_validated -ne 2 -or
            [double]$Report.duplicate_count_dialog_edge_minimum_match -lt 0.995) {
            throw "Duplicate-count dialog theme audit failed: themes=$($Report.duplicate_count_dialog_themes_validated), edge=$($Report.duplicate_count_dialog_edge_minimum_match)"
        }
        if ([int]$Report.bulk_delete_dialog_themes_validated -ne 2 -or
            [double]$Report.bulk_delete_dialog_edge_minimum_match -lt 0.995 -or
            [int]$Report.bulk_delete_visible_scrollbars -ne 0) {
            throw "Bulk-delete dialog audit failed: themes=$($Report.bulk_delete_dialog_themes_validated), edge=$($Report.bulk_delete_dialog_edge_minimum_match), scrollbars=$($Report.bulk_delete_visible_scrollbars)"
        }
        if ([int]$Report.save_confirmation_dialog_themes_validated -ne 2 -or
            [double]$Report.save_confirmation_dialog_edge_minimum_match -lt 0.995) {
            throw "Save-confirmation dialog layout audit failed: themes=$($Report.save_confirmation_dialog_themes_validated), edge=$($Report.save_confirmation_dialog_edge_minimum_match)"
        }

        $Cases = @($Report.cases)
        if ($Cases.Count -ne 30) {
            throw "The layout-smoke report contains $($Cases.Count) cases; exactly 30 (2 themes x 3 window sizes x 5 tabs) are required."
        }
        $ReportedThemes = @($Report.layout_themes_tested | ForEach-Object { [string]$_ })
        if (($ReportedThemes -join "|") -ne "Windowsライト|Windowsダーク") {
            throw "Unexpected layout theme coverage: $($ReportedThemes -join ', ')"
        }
        $ReportedScales = @($Report.render_scales | ForEach-Object { [double]$_ })
        $ExpectedScales = @(1.0, 1.25, 1.5, 2.0)
        if ($ReportedScales.Count -ne $ExpectedScales.Count) {
            throw "Unexpected layout render-scale count: $($ReportedScales.Count)"
        }
        for ($ScaleIndex = 0; $ScaleIndex -lt $ExpectedScales.Count; $ScaleIndex++) {
            if ([Math]::Abs($ReportedScales[$ScaleIndex] - $ExpectedScales[$ScaleIndex]) -gt 0.0001) {
                throw "Unexpected layout render scale at index $ScaleIndex`: $($ReportedScales[$ScaleIndex])"
            }
        }

        $ExpectedCaseKeys = @{}
        foreach ($ThemeName in @("Windowsライト", "Windowsダーク")) {
            foreach ($SizeName in @("minimum", "compact", "default")) {
                foreach ($TabIndex in 0..4) {
                    $ExpectedCaseKeys["$ThemeName|$SizeName|$TabIndex"] = $false
                }
            }
        }
        foreach ($Case in $Cases) {
            foreach ($CaseProperty in @("theme", "size", "tab", "issues")) {
                if ($null -eq $Case.PSObject.Properties[$CaseProperty]) {
                    throw "A layout-smoke case is missing required property '$CaseProperty'."
                }
            }
            if (@($Case.issues).Count -ne 0) {
                throw "A layout-smoke case is missing its issue list or contains an issue."
            }
            $CaseKey = "$([string]$Case.theme)|$([string]$Case.size)|$([int]$Case.tab)"
            if (-not $ExpectedCaseKeys.ContainsKey($CaseKey)) {
                throw "The layout-smoke report contains an unexpected case: $CaseKey"
            }
            if ($ExpectedCaseKeys[$CaseKey]) {
                throw "The layout-smoke report contains a duplicate case: $CaseKey"
            }
            $ExpectedCaseKeys[$CaseKey] = $true
        }
        $MissingCaseKeys = @(
            $ExpectedCaseKeys.GetEnumerator() |
                Where-Object { -not $_.Value } |
                ForEach-Object { $_.Key }
        )
        if ($MissingCaseKeys.Count -ne 0) {
            throw "The layout-smoke report is missing cases: $($MissingCaseKeys -join ', ')"
        }

        $ExpectedIconCount = [int]$Report.icon_files_expected
        $FoundIconCount = [int]$Report.icon_files_found
        if ($ExpectedIconCount -le 0 -or $FoundIconCount -ne $ExpectedIconCount) {
            throw "Layout-smoke Pal icon coverage mismatch: expected=$ExpectedIconCount, found=$FoundIconCount"
        }

        $CaptureStatus = [string]$Report.capture_status
        $RenderedImageCount = [int]$Report.rendered_image_count
        $RenderedImages = @(Get-ChildItem -LiteralPath $SmokeOutputDirectory -File -Filter "*.png")
        if ($CaptureStatus -eq "ok") {
            $RequiredImages = @(
                "pal-picker-light-100.png",
                "pal-picker-light-200.png",
                "pal-picker-dark-100.png",
                "pal-picker-dark-200.png",
                "pal-picker-tooltip-light-100.png",
                "pal-picker-tooltip-dark-100.png",
                "skill-picker-frame-light-100.png",
                "skill-picker-frame-dark-100.png",
                "duplicate-count-light-100.png",
                "duplicate-count-dark-100.png",
                "bulk-delete-light-100.png",
                "bulk-delete-dark-100.png",
                "save-confirmation-light-100.png",
                "save-confirmation-dark-100.png",
                "combo-users-light-100.png",
                "combo-users-dark-100.png",
                "busy-overlay-light-minimum-100.png",
                "busy-overlay-dark-minimum-100.png"
            )
            foreach ($ThemeKey in @("light", "dark")) {
                foreach ($SizeName in @("minimum", "default")) {
                    foreach ($TabNumber in 1..5) {
                        $RequiredImages += "$ThemeKey-$SizeName-tab$TabNumber-100.png"
                    }
                }
            }
            foreach ($RequiredImage in $RequiredImages) {
                $ImagePath = Join-Path $SmokeOutputDirectory $RequiredImage
                if (-not (Test-Path -LiteralPath $ImagePath -PathType Leaf)) {
                    throw "Layout capture status is ok, but required image is missing: $RequiredImage"
                }
            }
            if ($RenderedImageCount -ne $RenderedImages.Count -or $RenderedImageCount -lt $RequiredImages.Count) {
                throw "Layout image count mismatch: report=$RenderedImageCount, files=$($RenderedImages.Count), minimum=$($RequiredImages.Count)"
            }
            foreach ($RenderedImage in $RenderedImages) {
                if ($RenderedImage.Length -le 8) {
                    throw "A rendered layout image is empty or truncated: $($RenderedImage.Name)"
                }
                $Signature = New-Object byte[] 8
                $Stream = [System.IO.File]::OpenRead($RenderedImage.FullName)
                try {
                    if ($Stream.Read($Signature, 0, $Signature.Length) -ne $Signature.Length) {
                        throw "Could not read the PNG signature: $($RenderedImage.Name)"
                    }
                }
                finally {
                    $Stream.Dispose()
                }
                if ([System.BitConverter]::ToString($Signature) -ne "89-50-4E-47-0D-0A-1A-0A") {
                    throw "A rendered layout artifact is not a PNG file: $($RenderedImage.Name)"
                }
            }
        }
        elseif ($CaptureStatus -eq "unavailable") {
            if ([string]::IsNullOrWhiteSpace([string]$Report.capture_error)) {
                throw "Layout capture is unavailable, but capture_error does not explain why."
            }
            if ($RenderedImageCount -ne 0 -or $RenderedImages.Count -ne 0) {
                throw "Layout capture is unavailable, but partial PNG output was left behind."
            }
            throw "WPF pixel capture is required for a release build but is unavailable: $($Report.capture_error)"
        }
        else {
            throw "Unknown layout capture status: $CaptureStatus"
        }

        $RetainedReportPath = Join-Path $BuildWorkDirectory "wpf-layout-smoke.json"
        Copy-Item -LiteralPath $ReportPath -Destination $RetainedReportPath -Force
        $EvidenceDirectory = Join-Path $BuildWorkDirectory "wpf-layout-evidence"
        New-Item -ItemType Directory -Force -Path $EvidenceDirectory | Out-Null
        foreach ($EvidenceName in @(
            "light-default-tab1-100.png",
            "light-default-tab4-100.png",
            "dark-default-tab1-100.png",
            "dark-default-tab4-100.png",
            "combo-users-light-100.png",
            "combo-users-dark-100.png",
            "pal-picker-light-100.png",
            "pal-picker-dark-100.png",
            "pal-picker-tooltip-light-100.png",
            "pal-picker-tooltip-dark-100.png",
            "skill-picker-frame-light-100.png",
            "skill-picker-frame-dark-100.png",
            "duplicate-count-light-100.png",
            "duplicate-count-dark-100.png",
            "bulk-delete-light-100.png",
            "bulk-delete-dark-100.png",
            "save-confirmation-light-100.png",
            "save-confirmation-dark-100.png"
        )) {
            Copy-Item -LiteralPath (Join-Path $SmokeOutputDirectory $EvidenceName) `
                -Destination (Join-Path $EvidenceDirectory $EvidenceName) -Force
        }
        Write-Host "Published WPF layout smoke test passed: $RetainedReportPath"
        $SmokeSucceeded = $true
    }
    finally {
        if ($null -ne $Process) {
            $Process.Dispose()
        }
        if ($SmokeSucceeded -and (Test-Path -LiteralPath $SmokeOutputDirectory -PathType Container)) {
            $SmokeDirectoryItem = Get-Item -LiteralPath $SmokeOutputDirectory -Force
            $IsReparsePoint = ($SmokeDirectoryItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
            if ($IsReparsePoint -or
                $SmokeDirectoryItem.Name -ne $SmokeLeafName -or
                -not (Test-StrictChildPath -Path $SmokeDirectoryItem.FullName -ParentDirectory $TemporaryRoot)) {
                throw "Refusing to clean an unexpected layout-smoke path: $($SmokeDirectoryItem.FullName)"
            }
            Remove-Item -LiteralPath $SmokeDirectoryItem.FullName -Recurse -Force
        }
        elseif (-not $SmokeSucceeded) {
            Write-Warning "Layout-smoke artifacts were retained for diagnosis: $SmokeOutputDirectory"
        }
    }
}

if ($env:VIRTUAL_ENV) {
    $VenvPython = Join-Path $env:VIRTUAL_ENV "Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $VenvPython -PathType Leaf)) {
        throw "VIRTUAL_ENV is set, but its python.exe was not found: $VenvPython"
    }
    $script:PythonExecutable = $VenvPython
    $script:PythonPrefix = @()
}
else {
    $Launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if (-not $Launcher) {
        throw "Python Launcher (py.exe) was not found. Install 64-bit Python 3.13."
    }
    $script:PythonExecutable = $Launcher.Source
    $script:PythonPrefix = @("-3.13")
}

$RequiredPaths = @(
    "main.py",
    "uid_pal_editor_config.json",
    "requirements-uid-editor.txt",
    "license",
    "licenses\PalEdit-LICENSE.txt",
    "licenses\Palworld-Game-Assets-NOTICE.txt",
    "src\uid_pal_editor\__init__.py",
    "src\palsav\palsav\__init__.py",
    "src\palsav\LICENSE",
    "launcher\PalworldUIDPalEditor.version.txt",
    "launcher\Wpf\PalworldUIDPalEditor.Wpf.csproj",
    "launcher\Wpf\App.xaml",
    "launcher\Wpf\MainWindow.xaml",
    "launcher\Wpf\MainWindow.xaml.cs",
    "launcher\Wpf\BoundedNumericInput.cs",
    "launcher\Wpf\DuplicateCountWindow.xaml",
    "launcher\Wpf\DuplicateCountWindow.xaml.cs",
    "launcher\Wpf\BulkDeleteWindow.xaml",
    "launcher\Wpf\BulkDeleteWindow.xaml.cs",
    "launcher\Wpf\SaveConfirmationWindow.xaml",
    "launcher\Wpf\SaveConfirmationWindow.xaml.cs",
    "launcher\Wpf\Models.cs",
    "launcher\Wpf\PalPickerWindow.xaml",
    "launcher\Wpf\PalPickerWindow.xaml.cs",
    "launcher\Wpf\SkillPickerWindow.xaml",
    "launcher\Wpf\SkillPickerWindow.xaml.cs",
    "runtime\palooz.cp313-win_amd64.pyd",
    "resources\game_data\characters.json",
    "resources\game_data\skills.json",
    "resources\game_data\ja-JP.json",
    "resources\game_data\pals_learnset.json",
    "resources\game_data\pal_exp_table.json",
    "resources\game_data\friendship.json",
    "resources\game_data\catalog_manifest.json",
    "resources\pal_icons"
)

foreach ($RelativePath in $RequiredPaths) {
    $Resolved = Join-Path $Root $RelativePath
    if (-not (Test-Path -LiteralPath $Resolved)) {
        throw "Required build input is missing: $Resolved"
    }
}

$PalIconSourceDirectory = Join-Path $Root "resources\pal_icons"
$PalIconSourceFiles = @(Get-ChildItem -LiteralPath $PalIconSourceDirectory -Recurse -File)
if ($PalIconSourceFiles.Count -eq 0) {
    throw "Pal icon asset directory is empty: $PalIconSourceDirectory"
}

Invoke-CheckedPython -Arguments @(
    "-c",
    "import struct,sys; assert sys.version_info[:2] == (3,13), sys.version; assert struct.calcsize('P') == 8, '64-bit Python is required'; print(sys.version)"
)

if ($InstallDependencies) {
    Invoke-CheckedPython -Arguments @(
        "-m", "pip", "install", "--upgrade", "-r", (Join-Path $Root "requirements-uid-editor.txt")
    )
}

Invoke-CheckedPython -Arguments @(
    "-c",
    "import PyInstaller, orjson, tkinter; print('PyInstaller', PyInstaller.__version__); print('Tk', tkinter.TkVersion); print('orjson', orjson.__version__)"
)

$RuntimeDirectory = Join-Path $Root "runtime"
Invoke-CheckedPython -Arguments @(
    "-c",
    "import sys; sys.path.insert(0, r'$RuntimeDirectory'); import palooz; assert hasattr(palooz, 'compress') and hasattr(palooz, 'decompress'); print('palooz runtime: OK')"
)

if ($Windowed) {
    Write-Warning "-Windowed is no longer needed. The XAML/WPF GUI is always built beside the console backend."
}
$ApplicationName = "PalworldUIDPalEditor"
$ApplicationVersion = "2.3.3"
$ConsoleOption = "--console"
$DistPath = Join-Path $Root $DistDirectoryName
$WorkPath = Join-Path $Root "build_uid_editor"
$SpecPath = Join-Path $WorkPath "spec"

New-Item -ItemType Directory -Force -Path $DistPath, $WorkPath, $SpecPath | Out-Null

$PyInstallerArguments = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onedir",
    $ConsoleOption,
    "--name", $ApplicationName,
    "--version-file", (Join-Path $Root "launcher\PalworldUIDPalEditor.version.txt"),
    "--distpath", $DistPath,
    "--workpath", $WorkPath,
    "--specpath", $SpecPath,
    "--paths", (Join-Path $Root "src"),
    "--paths", (Join-Path $Root "src\palsav"),
    # These packages are shipped as source data on purpose. main.py adds the
    # bundled src directory before importing them, so their path-based runtime,
    # game-data, and config discovery behaves exactly like the source checkout.
    "--exclude-module", "uid_pal_editor",
    "--exclude-module", "palsav",
    "--hidden-import", "ctypes",
    "--hidden-import", "tkinter",
    "--hidden-import", "tkinter.filedialog",
    "--hidden-import", "tkinter.font",
    "--hidden-import", "tkinter.messagebox",
    "--hidden-import", "tkinter.ttk",
    "--hidden-import", "winreg",
    "--hidden-import", "orjson",
    "--add-data", "$(Join-Path $Root 'src\uid_pal_editor');src\uid_pal_editor",
    "--add-data", "$(Join-Path $Root 'src\palsav\palsav');src\palsav\palsav",
    "--add-data", "$(Join-Path $Root 'resources\game_data');resources\game_data",
    "--add-data", "$(Join-Path $Root 'resources\pal_icons');resources\pal_icons",
    "--add-data", "$(Join-Path $Root 'uid_pal_editor_config.json');.",
    "--add-data", "$(Join-Path $Root 'README.md');.",
    "--add-data", "$(Join-Path $Root 'license');licenses",
    "--add-data", "$(Join-Path $Root 'licenses\PalEdit-LICENSE.txt');licenses",
    "--add-data", "$(Join-Path $Root 'licenses\Palworld-Game-Assets-NOTICE.txt');licenses",
    "--add-data", "$(Join-Path $Root 'src\palsav\LICENSE');licenses\palsav",
    "--add-binary", "$(Join-Path $Root 'runtime\palooz.cp313-win_amd64.pyd');runtime",
    (Join-Path $Root "main.py")
)

Write-Host "Building $ApplicationName with PyInstaller..."
Invoke-CheckedPython -Arguments $PyInstallerArguments

$Executable = Join-Path $DistPath "$ApplicationName\$ApplicationName.exe"
if (-not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
    throw "PyInstaller completed, but the expected executable was not found: $Executable"
}

# Keep an editable validation config next to the EXE.  The bundled copy remains
# a fallback, while config.load_config deliberately prefers this external one.
$ExecutableDirectory = Split-Path -Parent $Executable
Copy-Item -LiteralPath (Join-Path $Root "uid_pal_editor_config.json") `
    -Destination (Join-Path $ExecutableDirectory "uid_pal_editor_config.json") -Force
Copy-Item -LiteralPath (Join-Path $Root "README.md") `
    -Destination (Join-Path $ExecutableDirectory "README.md") -Force

# Keep README license links usable outside the source checkout.  PyInstaller's
# bundled copies remain under _internal as a tamper-resistant runtime fallback.
$TopLevelLicenses = Join-Path $ExecutableDirectory "licenses"
New-Item -ItemType Directory -Force -Path $TopLevelLicenses | Out-Null
Copy-Item -LiteralPath (Join-Path $Root "license") `
    -Destination (Join-Path $ExecutableDirectory "license") -Force
Copy-Item -LiteralPath (Join-Path $Root "licenses\PalEdit-LICENSE.txt") `
    -Destination (Join-Path $TopLevelLicenses "PalEdit-LICENSE.txt") -Force
Copy-Item -LiteralPath (Join-Path $Root "licenses\Palworld-Game-Assets-NOTICE.txt") `
    -Destination (Join-Path $TopLevelLicenses "Palworld-Game-Assets-NOTICE.txt") -Force
Copy-Item -LiteralPath (Join-Path $Root "src\palsav\LICENSE") `
    -Destination (Join-Path $TopLevelLicenses "palsav-LICENSE.txt") -Force

# Source modules are bundled as data so the focused CLI/GUI can share one
# path-resolution model.  Do not ship interpreter caches created by local
# tests alongside those canonical .py files.
$BundledSourceDirectory = [System.IO.Path]::GetFullPath(
    (Join-Path $ExecutableDirectory "_internal\src")
)
$ExecutableDirectoryPrefix = [System.IO.Path]::GetFullPath($ExecutableDirectory).TrimEnd(
    [System.IO.Path]::DirectorySeparatorChar
) + [System.IO.Path]::DirectorySeparatorChar
if (-not ($BundledSourceDirectory + [System.IO.Path]::DirectorySeparatorChar).StartsWith(
    $ExecutableDirectoryPrefix,
    [System.StringComparison]::OrdinalIgnoreCase
)) {
    throw "Refusing to clean a bundled source path outside the distribution: $BundledSourceDirectory"
}
if (Test-Path -LiteralPath $BundledSourceDirectory -PathType Container) {
    $BundledCaches = @(
        Get-ChildItem -LiteralPath $BundledSourceDirectory -Recurse -Directory -Force |
            Where-Object { $_.Name -eq "__pycache__" }
    )
    foreach ($CacheDirectory in $BundledCaches) {
        $CachePath = [System.IO.Path]::GetFullPath($CacheDirectory.FullName)
        if (-not ($CachePath + [System.IO.Path]::DirectorySeparatorChar).StartsWith(
            $BundledSourceDirectory + [System.IO.Path]::DirectorySeparatorChar,
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            throw "Refusing to clean a cache path outside bundled source: $CachePath"
        }
        Remove-Item -LiteralPath $CachePath -Recurse -Force
    }
    Get-ChildItem -LiteralPath $BundledSourceDirectory -Recurse -File -Filter "*.pyc" |
        Remove-Item -Force
}

$BundledPalIconDirectory = Join-Path $ExecutableDirectory "_internal\resources\pal_icons"
$BundledPalEditLicense = Join-Path $ExecutableDirectory "_internal\licenses\PalEdit-LICENSE.txt"
$BundledGameAssetsNotice = Join-Path $ExecutableDirectory "_internal\licenses\Palworld-Game-Assets-NOTICE.txt"
if (-not (Test-Path -LiteralPath $BundledPalIconDirectory -PathType Container)) {
    throw "Built Pal icon asset directory was not found: $BundledPalIconDirectory"
}
if (-not (Test-Path -LiteralPath $BundledPalEditLicense -PathType Leaf)) {
    throw "Bundled PalEdit license was not found: $BundledPalEditLicense"
}
if (-not (Test-Path -LiteralPath $BundledGameAssetsNotice -PathType Leaf)) {
    throw "Bundled Palworld game-assets notice was not found: $BundledGameAssetsNotice"
}
foreach ($ReadableLicense in @(
    (Join-Path $ExecutableDirectory "license"),
    (Join-Path $TopLevelLicenses "PalEdit-LICENSE.txt"),
    (Join-Path $TopLevelLicenses "Palworld-Game-Assets-NOTICE.txt"),
    (Join-Path $TopLevelLicenses "palsav-LICENSE.txt")
)) {
    if (-not (Test-Path -LiteralPath $ReadableLicense -PathType Leaf)) {
        throw "Top-level distribution license was not found: $ReadableLicense"
    }
}
$BundledPalIconCount = @(
    Get-ChildItem -LiteralPath $BundledPalIconDirectory -Recurse -File
).Count
if ($BundledPalIconCount -ne $PalIconSourceFiles.Count) {
    throw "Bundled Pal icon count mismatch: source=$($PalIconSourceFiles.Count), bundled=$BundledPalIconCount"
}

$DotNet = Get-Command dotnet.exe -ErrorAction SilentlyContinue
if (-not $DotNet) {
    throw ".NET SDK 8 or newer was not found. It is required to compile the XAML/WPF GUI."
}
$WpfProject = Join-Path $Root "launcher\Wpf\PalworldUIDPalEditor.Wpf.csproj"
$WpfPublishDirectory = Join-Path $WorkPath "wpf-publish"
if (Test-Path -LiteralPath $WpfPublishDirectory) {
    Remove-Item -LiteralPath $WpfPublishDirectory -Recurse -Force
}
Write-Host "Publishing the XAML/WPF GUI as a self-contained Windows x64 executable..."
& $DotNet.Source publish $WpfProject `
    --configuration Release `
    --runtime win-x64 `
    --self-contained true `
    --output $WpfPublishDirectory `
    -p:PublishSingleFile=true `
    -p:IncludeNativeLibrariesForSelfExtract=true `
    -p:DebugType=None `
    -p:DebugSymbols=false
if ($LASTEXITCODE -ne 0) {
    throw "XAML/WPF GUI publish failed with exit code $LASTEXITCODE"
}

$PublishedWpfExecutable = Join-Path $WpfPublishDirectory "PalworldUIDPalEditor.Wpf.exe"
$GuiLauncherExecutable = Join-Path $ExecutableDirectory "PalworldUIDPalEditorGUI.exe"
if (-not (Test-Path -LiteralPath $PublishedWpfExecutable -PathType Leaf)) {
    throw "WPF publish completed, but the GUI executable was not found: $PublishedWpfExecutable"
}
Copy-Item -LiteralPath $PublishedWpfExecutable -Destination $GuiLauncherExecutable -Force
if (-not (Test-Path -LiteralPath $GuiLauncherExecutable -PathType Leaf)) {
    throw "The XAML/WPF GUI was not copied to the distribution: $GuiLauncherExecutable"
}

# Windows exposes both localized string versions and FixedFileInfo's numeric
# versions.  Check both so a stale PyInstaller filevers/prodvers tuple cannot
# hide behind an updated FileVersion/ProductVersion string in Explorer.
Assert-ExecutableVersion -Path $Executable -ExpectedVersion $ApplicationVersion
Assert-ExecutableVersion -Path $GuiLauncherExecutable -ExpectedVersion $ApplicationVersion

& $Executable --help | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "Built executable failed its --help smoke test with exit code $LASTEXITCODE"
}

# Exercise the exact GUI binary that will be handed to users.  The smoke mode
# uses generated in-memory Pal data only; it never searches for or opens a real
# Palworld save.  A successful report is retained under build_uid_editor while
# its unique temporary screenshots are cleaned after validation.
Invoke-WpfLayoutSmokeTest `
    -ExecutablePath $GuiLauncherExecutable `
    -BuildWorkDirectory $WorkPath

Write-Host "Build complete: $Executable"
Write-Host "XAML/WPF GUI: $GuiLauncherExecutable"
Write-Host "WPF layout report: $(Join-Path $WorkPath 'wpf-layout-smoke.json')"
Write-Host "No Palworld save file was read or modified by this build script."
