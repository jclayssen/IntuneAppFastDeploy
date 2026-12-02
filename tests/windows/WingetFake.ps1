# A fake winget.exe for the Pester tests: a real console program, so the scripts start it
# exactly as they start winget (no cmd, no PowerShell in between).
#
# Dot-source this file, then:
#   New-WingetFake -Folder <dir>        compiles <dir>\winget.exe (once per folder), returns its path
#   Set-WingetFake -Folder <dir> ...    chooses what it does on its next runs
#
# The program reads its behaviour from files next to it:
#   arguments.txt   written by it: its arguments, one per line (LF between them)
#   env.txt         written by it: its PATH, its current folder, TEMP, TMP, and the access
#                   rules of the TEMP folder in SDDL, '' when it does not exist (LF between)
#   child.txt       seconds: first start a copy of itself that sleeps that long and keeps
#                   the standard output open (a child winget left running); the copy
#                   writes its process id to child.pid
#   sleep.txt       seconds to wait before anything else (a winget that hangs)
#   version.txt     printed for "--version"
#   export.json     copied to the path after -o / --output for "export"
#   output.txt      written to standard output byte for byte for anything else
#   first.txt       present: output.txt is written first, before the child and the wait
#                   (a winget that printed something, then hung)
#   exitcode.txt    its exit code, a decimal int32 (may be negative), default 0

function New-WingetFake {
    param([Parameter(Mandatory = $true)][string]$Folder)
    New-Item -ItemType Directory -Path $Folder -Force | Out-Null
    $exe = Join-Path $Folder 'winget.exe'
    if (Test-Path -LiteralPath $exe -PathType Leaf) { return $exe }
    $source = @'
using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Security.AccessControl;
using System.Threading;

public static class IafdFakeWinget
{
    public static int Main(string[] args)
    {
        string here = AppDomain.CurrentDomain.BaseDirectory;
        if (args.Length == 2 && args[0] == "--iafd-child")
        {
            string id = Process.GetCurrentProcess().Id.ToString(CultureInfo.InvariantCulture);
            File.WriteAllText(Path.Combine(here, "child.pid"), id);
            Thread.Sleep(TimeSpan.FromSeconds(double.Parse(args[1], CultureInfo.InvariantCulture)));
            return 0;
        }
        File.WriteAllText(Path.Combine(here, "arguments.txt"), string.Join("\n", args));
        string temp = Environment.GetEnvironmentVariable("TEMP") ?? "";
        string access = Directory.Exists(temp) ? Directory.GetAccessControl(temp).GetSecurityDescriptorSddlForm(AccessControlSections.Access) : "";
        File.WriteAllText(Path.Combine(here, "env.txt"), Environment.GetEnvironmentVariable("PATH") + "\n" + Environment.CurrentDirectory
            + "\n" + temp + "\n" + (Environment.GetEnvironmentVariable("TMP") ?? "") + "\n" + access);
        bool printed = File.Exists(Path.Combine(here, "first.txt"));
        if (printed) { WriteRaw(Path.Combine(here, "output.txt")); }
        string child = Path.Combine(here, "child.txt");
        if (File.Exists(child))
        {
            // Not redirected: the copy inherits this program's standard output.
            ProcessStartInfo start = new ProcessStartInfo(Path.Combine(here, "winget.exe"), "--iafd-child " + File.ReadAllText(child).Trim());
            start.UseShellExecute = false;
            Process.Start(start).Dispose();
        }
        string sleep = Path.Combine(here, "sleep.txt");
        if (File.Exists(sleep))
        {
            double seconds = double.Parse(File.ReadAllText(sleep).Trim(), CultureInfo.InvariantCulture);
            Thread.Sleep(TimeSpan.FromSeconds(seconds));
        }
        string first = args.Length > 0 ? args[0] : "";
        if (first == "--version")
        {
            WriteRaw(Path.Combine(here, "version.txt"));
        }
        else if (first == "export")
        {
            for (int i = 1; i < args.Length - 1; i++)
            {
                if (args[i] == "-o" || args[i] == "--output")
                {
                    File.Copy(Path.Combine(here, "export.json"), args[i + 1], true);
                    break;
                }
            }
        }
        else if (!printed)
        {
            WriteRaw(Path.Combine(here, "output.txt"));
        }
        string code = Path.Combine(here, "exitcode.txt");
        if (!File.Exists(code)) { return 0; }
        return int.Parse(File.ReadAllText(code).Trim(), NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture);
    }

    private static void WriteRaw(string path)
    {
        if (!File.Exists(path)) { return; }
        byte[] bytes = File.ReadAllBytes(path);
        using (Stream output = Console.OpenStandardOutput())
        {
            output.Write(bytes, 0, bytes.Length);
            output.Flush();
        }
    }
}
'@
    Add-Type -TypeDefinition $source -Language CSharp -OutputAssembly $exe -OutputType ConsoleApplication
    return $exe
}

function Get-LongPath {
    # The long form of an existing path. On the CI runners TEMP is an 8.3 short name
    # (C:\Users\RUNNER~1\...) while the scripts list folders in their long form: the tests
    # build their expected paths from the long form too.
    param([Parameter(Mandatory = $true)][string]$Path)
    if (-not ('IafdLongPath' -as [type])) {
        Add-Type -TypeDefinition @'
using System.Runtime.InteropServices;
using System.Text;

public static class IafdLongPath
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern uint GetLongPathName(string shortPath, StringBuilder longPath, uint size);

    public static string Get(string path)
    {
        StringBuilder buffer = new StringBuilder(32768);
        uint length = GetLongPathName(path, buffer, (uint)buffer.Capacity);
        if (length == 0 || length >= buffer.Capacity) { return path; }
        return buffer.ToString();
    }
}
'@
    }
    return [IafdLongPath]::Get($Path)
}

function Set-WingetFake {
    # Each file not asked for is removed, so the fake starts from its defaults: no output,
    # no version, no export, no child, no wait, exit code 0, output last. arguments.txt,
    # env.txt and child.pid are removed too.
    param(
        [Parameter(Mandatory = $true)][string]$Folder,
        [string]$Output,
        [int]$ExitCode,
        [string]$Version,
        [string]$Export,
        [double]$Sleep,
        [double]$Child,
        [switch]$OutputFirst
    )
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    foreach ($name in @('arguments.txt', 'env.txt', 'output.txt', 'exitcode.txt', 'version.txt', 'export.json', 'sleep.txt', 'child.txt', 'child.pid', 'first.txt')) {
        $path = Join-Path $Folder $name
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
    }
    if ($PSBoundParameters.ContainsKey('Output')) {
        Copy-Item -LiteralPath $Output -Destination (Join-Path $Folder 'output.txt') -Force
    }
    if ($PSBoundParameters.ContainsKey('ExitCode')) {
        $text = $ExitCode.ToString([System.Globalization.CultureInfo]::InvariantCulture)
        [System.IO.File]::WriteAllText((Join-Path $Folder 'exitcode.txt'), $text, $utf8)
    }
    if ($PSBoundParameters.ContainsKey('Version')) {
        [System.IO.File]::WriteAllText((Join-Path $Folder 'version.txt'), ($Version + "`r`n"), $utf8)
    }
    if ($PSBoundParameters.ContainsKey('Export')) {
        Copy-Item -LiteralPath $Export -Destination (Join-Path $Folder 'export.json') -Force
    }
    if ($PSBoundParameters.ContainsKey('Sleep') -and $Sleep -gt 0) {
        $text = $Sleep.ToString([System.Globalization.CultureInfo]::InvariantCulture)
        [System.IO.File]::WriteAllText((Join-Path $Folder 'sleep.txt'), $text, $utf8)
    }
    if ($PSBoundParameters.ContainsKey('Child') -and $Child -gt 0) {
        $text = $Child.ToString([System.Globalization.CultureInfo]::InvariantCulture)
        [System.IO.File]::WriteAllText((Join-Path $Folder 'child.txt'), $text, $utf8)
    }
    if ($OutputFirst) {
        [System.IO.File]::WriteAllText((Join-Path $Folder 'first.txt'), '', $utf8)
    }
}
