using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

namespace BandUprisingCounter
{
    internal static class Launcher
    {
        private static string _logPath;

        private static void Log(string message)
        {
            try
            {
                File.AppendAllText(
                    _logPath,
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + message + Environment.NewLine
                );
            }
            catch (Exception)
            {
            }
        }

        private static string Quote(string argument)
        {
            if (argument.Length > 0 && argument.IndexOfAny(new[] { ' ', '\t', '"' }) < 0)
                return argument;
            StringBuilder builder = new StringBuilder();
            builder.Append('"');
            int backslashes = 0;
            foreach (char c in argument)
            {
                if (c == '\\')
                {
                    backslashes++;
                }
                else if (c == '"')
                {
                    builder.Append('\\', backslashes * 2 + 1);
                    backslashes = 0;
                }
                else
                {
                    if (backslashes > 0) builder.Append('\\', backslashes);
                    backslashes = 0;
                }
                if (c != '\\' && c != '"') builder.Append(c);
            }
            if (backslashes > 0) builder.Append('\\', backslashes);
            builder.Append('"');
            return builder.ToString();
        }

        private static string FirstExisting(params string[] paths)
        {
            foreach (string path in paths)
            {
                if (File.Exists(path)) return path;
            }
            return null;
        }

        private static string FindPython(string appDir)
        {
            string profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            string dshHome = Environment.GetEnvironmentVariable("DSH_HOME");
            string runtime = Path.Combine(profile, ".dsh", "dsh-runtimes", "dsh-primary-runtime", "dependencies", "python");
            return FirstExisting(
                Path.Combine(appDir, ".python", "pythonw.exe"),
                Path.Combine(appDir, ".python", "python.exe"),
                dshHome == null ? Path.Combine(appDir, "missing") : Path.Combine(dshHome, "dsh-runtimes", "dsh-primary-runtime", "dependencies", "python", "pythonw.exe"),
                Path.Combine(runtime, "pythonw.exe"),
                Path.Combine(runtime, "python.exe")
            );
        }

        [STAThread]
        private static int Main(string[] args)
        {
            string exeDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            string parentDir = Directory.GetParent(exeDir).FullName;
            string appDir = File.Exists(Path.Combine(exeDir, "autocounter", "__main__.py")) ? exeDir : parentDir;
            string logDir = Path.Combine(appDir, "launcher");
            try { Directory.CreateDirectory(logDir); } catch (Exception) { }
            _logPath = Path.Combine(logDir, "last_launch.log");
            Log("launch args=" + String.Join(" ", args));
            string python = FindPython(appDir);
            Log("python=" + (python ?? "<not found>"));
            if (python == null)
            {
                Log("python runtime missing");
                MessageBox.Show(
                    "找不到运行记牌器所需的 Python 运行时。\n\n请保持整个文件夹完整；如果移动了文件夹，请确认本机的终末地助手运行时仍然存在。",
                    "环带斗牌 · 自动记牌器",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }
            StringBuilder arguments = new StringBuilder("-m autocounter");
            foreach (string arg in args) arguments.Append(' ').Append(Quote(arg));
            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = python;
            info.Arguments = arguments.ToString();
            info.WorkingDirectory = appDir;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            try
            {
                Log("starting: " + info.FileName + " " + info.Arguments);
                Process child = Process.Start(info);
                Log("started pid=" + (child == null ? 0 : child.Id));
                return 0;
            }
            catch (Exception error)
            {
                Log("ERROR " + error.ToString());
                MessageBox.Show(
                    "启动记牌器失败：\n" + error.Message,
                    "环带斗牌 · 自动记牌器",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return 1;
            }
        }
    }
}
