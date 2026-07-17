@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

set "GUI_EXE=%~dp0dist_uid_editor_2.3.3\PalworldUIDPalEditor\PalworldUIDPalEditorGUI.exe"
set "GUI_EXE_FALLBACK=%~dp0dist_uid_editor\PalworldUIDPalEditor\PalworldUIDPalEditorGUI.exe"
set "WPF_PROJECT=%~dp0launcher\Wpf\PalworldUIDPalEditor.Wpf.csproj"

if exist "%GUI_EXE%" (
    start "" "%GUI_EXE%" %*
    exit /b 0
)

if exist "%GUI_EXE_FALLBACK%" (
    start "" "%GUI_EXE_FALLBACK%" %*
    exit /b 0
)

where py.exe >nul 2>&1
if errorlevel 1 (
    echo [エラー] Pythonランチャー ^(py.exe^) が見つかりません。
    echo 64ビット版Python 3.13をインストールしてから、もう一度実行してください。
    pause
    exit /b 1
)

py -3.13 -c "import struct,sys; raise SystemExit(0 if sys.version_info[:2] == (3,13) and struct.calcsize('P') == 8 else 1)" >nul 2>&1
if errorlevel 1 (
    echo [エラー] 64ビット版Python 3.13が必要です。
    pause
    exit /b 1
)

where dotnet.exe >nul 2>&1
if errorlevel 1 (
    echo [エラー] .NET 8 SDKが見つかりません。
    echo 配布済みEXEを使うか、.NET 8 SDKをインストールしてください。
    pause
    exit /b 1
)

if not exist "%WPF_PROJECT%" (
    echo [エラー] XAML/WPF GUIプロジェクトが見つかりません。
    pause
    exit /b 1
)

set "PAL_UID_EDITOR_ROOT=%~dp0"
dotnet run --project "%WPF_PROJECT%" --configuration Release --no-launch-profile -- %*
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" pause
exit /b %RESULT%
