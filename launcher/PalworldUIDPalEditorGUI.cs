using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("パルワールド UID パルエディター GUIランチャー")]
[assembly: AssemblyDescription("PalworldUIDPalEditor.exe をコンソール非表示で起動するランチャー")]
[assembly: AssemblyCompany("パルワールド UID パルエディター")]
[assembly: AssemblyProduct("パルワールド UID パルエディター")]
[assembly: AssemblyVersion("2.3.3.0")]
[assembly: AssemblyFileVersion("2.3.3.0")]

namespace PalworldUIDPalEditorLauncher
{
    internal static class Program
    {
        [STAThread]
        private static void Main()
        {
            string applicationDirectory = AppDomain.CurrentDomain.BaseDirectory;
            string editorPath = Path.Combine(
                applicationDirectory,
                "PalworldUIDPalEditor.exe"
            );

            if (!File.Exists(editorPath))
            {
                MessageBox.Show(
                    "このGUIランチャーと同じフォルダーに " +
                    "PalworldUIDPalEditor.exe が見つかりません。\r\n\r\n" +
                    "配布フォルダー全体を展開し、ファイル構成を変えずに使用してください。",
                    "パルワールド UID パルエディター",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return;
            }

            try
            {
                ProcessStartInfo startInfo = new ProcessStartInfo();
                startInfo.FileName = editorPath;
                startInfo.WorkingDirectory = applicationDirectory;
                startInfo.UseShellExecute = false;
                startInfo.CreateNoWindow = true;
                startInfo.WindowStyle = ProcessWindowStyle.Hidden;
                Process.Start(startInfo);
            }
            catch (Exception exception)
            {
                MessageBox.Show(
                    "エディターを起動できませんでした。\r\n\r\n" + exception.Message,
                    "パルワールド UID パルエディター",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
            }
        }
    }
}
