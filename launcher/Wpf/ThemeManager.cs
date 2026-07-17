using Microsoft.Win32;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Interop;
using System.Windows.Media;

namespace PalworldUIDPalEditor.Wpf;

internal static class ThemeManager
{
    private const string PersonalizeKey = @"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize";
    private const int DwmUseImmersiveDarkMode = 20;

    public static bool IsLightTheme()
    {
        try
        {
            using RegistryKey? key = Registry.CurrentUser.OpenSubKey(PersonalizeKey);
            object? value = key?.GetValue("AppsUseLightTheme");
            return value is null || Convert.ToInt32(value) != 0;
        }
        catch
        {
            return true;
        }
    }

    public static bool IsHighContrast() => SystemParameters.HighContrast;

    public static void Apply(Window window, bool light)
    {
        ResourceDictionary resources = Application.Current.Resources;
        bool highContrast = IsHighContrast();
        if (highContrast)
        {
            Set(resources, "AppBackgroundBrush", SystemColors.WindowBrush);
            Set(resources, "SurfaceBrush", SystemColors.WindowBrush);
            Set(resources, "SurfaceAltBrush", SystemColors.ControlBrush);
            Set(resources, "BorderBrush", SystemColors.WindowTextBrush);
            Set(resources, "ForegroundBrush", SystemColors.WindowTextBrush);
            Set(resources, "MutedBrush", SystemColors.GrayTextBrush);
            Set(resources, "AccentBrush", SystemColors.HighlightBrush);
            Set(resources, "AccentTextBrush", SystemColors.HighlightTextBrush);
            Set(resources, "DangerBrush", SystemColors.HotTrackBrush);
            Set(resources, "SuccessBrush", SystemColors.HighlightBrush);
            Set(resources, "InputBrush", SystemColors.WindowBrush);
            Set(resources, "SelectionBrush", SystemColors.ControlBrush);
            Set(resources, "BusyOverlayBrush", SystemColors.WindowBrush);
        }
        else
        {
            Set(resources, "AppBackgroundBrush", light ? "#FFF3F5F8" : "#FF10141C");
            Set(resources, "SurfaceBrush", light ? "#FFFFFFFF" : "#FF1A202B");
            Set(resources, "SurfaceAltBrush", light ? "#FFF7F8FA" : "#FF232B38");
            Set(resources, "BorderBrush", light ? "#FFD9DEE7" : "#FF344154");
            Set(resources, "ForegroundBrush", light ? "#FF172033" : "#FFF1F5FA");
            Set(resources, "MutedBrush", light ? "#FF5D687B" : "#FFA8B3C4");
            Set(resources, "AccentBrush", light ? "#FF2563EB" : "#FF60A5FA");
            Set(resources, "AccentTextBrush", light ? "#FFFFFFFF" : "#FF08111F");
            Set(resources, "DangerBrush", light ? "#FFB42318" : "#FFF97066");
            Set(resources, "SuccessBrush", light ? "#FF067647" : "#FF32D583");
            Set(resources, "InputBrush", light ? "#FFFFFFFF" : "#FF151B24");
            Set(resources, "SelectionBrush", light ? "#FFDCE8FF" : "#FF263B5D");
            Set(resources, "BusyOverlayBrush", light ? "#FFF3F5F8" : "#FF10141C");
        }

        try
        {
            IntPtr handle = new WindowInteropHelper(window).Handle;
            if (handle != IntPtr.Zero)
            {
                int dark = !highContrast && !light ? 1 : 0;
                _ = DwmSetWindowAttribute(handle, DwmUseImmersiveDarkMode, ref dark, sizeof(int));
            }
        }
        catch
        {
            // The palette remains usable if DWM title-bar theming is unavailable.
        }
    }

    private static void Set(ResourceDictionary resources, string key, string color)
    {
        resources[key] = new SolidColorBrush((Color)ColorConverter.ConvertFromString(color));
    }

    private static void Set(ResourceDictionary resources, string key, Brush brush)
    {
        resources[key] = brush.CloneCurrentValue();
    }

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(
        IntPtr hwnd,
        int attribute,
        ref int value,
        int valueSize);
}
