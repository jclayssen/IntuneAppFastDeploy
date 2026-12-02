# Runs the removal script on a real Windows (GitHub Actions, windows-latest).
#
# Most tests use fake software: a registry entry plus a tiny "uninstaller" we
# control, so every branch of the script is exercised without depending on a
# vendor. Two tests install and remove the real 7-Zip (MSI, then EXE).
#
# Needs administrator rights (it writes to HKLM) and Pester 6.2 (the version pinned in CI).

BeforeAll {
    $script:Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
    $script:Python = Join-Path $script:Repo '.venv\Scripts\python.exe'
    $script:Work = Join-Path $env:TEMP ('iafd-tests-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $script:Work -Force | Out-Null
    # The script refuses an uninstaller a standard account could change: give the fake
    # programs the rights of a real one in Program Files (administrators and SYSTEM only).
    & icacls.exe $script:Work /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' /Q | Out-Null
    & icacls.exe $script:Work /setowner '*S-1-5-32-544' /Q | Out-Null
    $script:Counter = 0
    $script:Created = @()
    # The temp folder the removals run with: only administrators and SYSTEM can change it,
    # like the user's own temp folder, so the script accepts to write its log there.
    $script:LogTemp = Join-Path $script:Work 'temp'
    New-Item -ItemType Directory -Path $script:LogTemp -Force | Out-Null

    # A real program standing for a vendor's uninstaller, for the branches that start the
    # uninstaller without cmd (a batch file would bring cmd back). It notes its arguments,
    # then removes the registry entry named in key.txt and the marker next to it.
    $script:FakeExe = Join-Path $script:Work 'fake-uninstaller.exe'
    $source = @'
using System;
using System.IO;
using Microsoft.Win32;

public static class IafdFakeUninstaller
{
    public static int Main(string[] args)
    {
        string here = AppDomain.CurrentDomain.BaseDirectory;
        File.WriteAllText(Path.Combine(here, "arguments.txt"), string.Join(" ", args));
        string key = File.ReadAllText(Path.Combine(here, "key.txt")).Trim();
        using (RegistryKey hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64))
        {
            hklm.DeleteSubKeyTree(key, false);
        }
        string marker = Path.Combine(here, "installed.txt");
        if (File.Exists(marker)) { File.Delete(marker); }
        return 0;
    }
}
'@
    Add-Type -TypeDefinition $source -Language CSharp -OutputAssembly $script:FakeExe -OutputType ConsoleApplication

    $script:Roots = @{
        HKLM64 = @{ Ps = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'; Reg = 'HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall' }
        HKLM32 = @{ Ps = 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'; Reg = 'HKLM\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall' }
        HKCU   = @{ Ps = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall'; Reg = 'HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall' }
    }

    # Renders the script through the real Python renderer and runs it like Intune does.
    function Invoke-Removal {
        param([string]$Mode, [hashtable]$Config, [switch]$From32Bit, [string]$Temp = $script:LogTemp)
        $script:Counter++
        $configPath = Join-Path $script:Work ("config-$($script:Counter).json")
        $scriptPath = Join-Path $script:Work ("script-$($script:Counter).ps1")
        $Config | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $configPath -Encoding UTF8
        & $script:Python -m iafd.removal $Mode $configPath $scriptPath
        if ($LASTEXITCODE -ne 0) { throw "rendering failed with exit code $LASTEXITCODE" }
        # Windows PowerShell turns anything a native program writes to stderr into an
        # error record: keep going so the test can show it.
        $ErrorActionPreference = 'Continue'
        $shell = 'powershell.exe'
        # The Intune agent is a 32-bit process: this is how it would start the script.
        if ($From32Bit) { $shell = Join-Path $env:SystemRoot 'SysWOW64\WindowsPowerShell\v1.0\powershell.exe' }
        $previousTemp = $env:TEMP
        $env:TEMP = $Temp
        try {
            $output = & $shell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $scriptPath 2>&1
            $code = $LASTEXITCODE
        }
        finally { $env:TEMP = $previousTemp }
        return [pscustomobject]@{
            ExitCode = $code
            Output   = (@($output) -join "`n")
            Path     = $scriptPath
        }
    }

    # A fake program: a registry entry and an uninstaller that removes that entry.
    function New-FakeSoftware {
        param(
            [string]$Name,
            [string]$Version = '1.0',
            [ValidateSet('HKLM64', 'HKLM32', 'HKCU')][string]$Where = 'HKLM64',
            # quiet: registers QuietUninstallString. plain: only UninstallString.
            # stubborn: exits 0 but leaves the entry. slow: never ends in time.
            # late: returns at once and removes the entry a few seconds later.
            [ValidateSet('quiet', 'plain', 'stubborn', 'slow', 'late')][string]$Behaviour = 'quiet',
            # When set, the uninstaller is the real program built in BeforeAll, under this
            # name, instead of a batch file. It always removes the entry.
            [string]$Exe = '',
            [string]$FolderName = 'fake program'
        )
        $script:Counter++
        $keyName = 'IAFD-Test-' + $script:Counter
        $root = $script:Roots[$Where]
        $folder = Join-Path $script:Work ("$FolderName $($script:Counter)")   # a space, on purpose
        New-Item -ItemType Directory -Path $folder -Force | Out-Null
        $uninstaller = Join-Path $folder 'uninstall.cmd'
        $marker = Join-Path $folder 'installed.txt'
        $arguments = Join-Path $folder 'arguments.txt'
        Set-Content -LiteralPath $marker -Value 'installed'
        $regKey = $root.Reg + '\' + $keyName
        $delete = "reg delete `"$regKey`" /f /reg:64 >nul 2>&1"
        $lines = @('@echo off', "echo %* > `"$arguments`"")
        switch ($Behaviour) {
            'stubborn' { $lines += 'exit /b 0' }
            'slow' { $lines += 'ping -n 60 127.0.0.1 >nul'; $lines += $delete }
            'late' { $lines += "start `"`" /b cmd /c `"ping -n 5 127.0.0.1 >nul & $delete`""; $lines += 'exit /b 0' }
            default { $lines += $delete; $lines += "del `"$marker`""; $lines += 'exit /b 0' }
        }
        Set-Content -LiteralPath $uninstaller -Value $lines -Encoding ASCII
        if ($Exe) {
            if ($Where -ne 'HKLM64') { throw 'the fake uninstaller program only removes 64-bit HKLM entries' }
            $uninstaller = Join-Path $folder $Exe
            Copy-Item -LiteralPath $script:FakeExe -Destination $uninstaller
            Set-Content -LiteralPath (Join-Path $folder 'key.txt') -Value ('SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\' + $keyName) -Encoding ASCII
        }
        & icacls.exe $folder /setowner '*S-1-5-32-544' /T /Q | Out-Null

        $psKey = Join-Path $root.Ps $keyName
        New-Item -Path $psKey -Force | Out-Null
        Set-ItemProperty -Path $psKey -Name DisplayName -Value $Name
        Set-ItemProperty -Path $psKey -Name DisplayVersion -Value $Version
        Set-ItemProperty -Path $psKey -Name UninstallString -Value ('"' + $uninstaller + '"')
        Set-ItemProperty -Path $psKey -Name InstallLocation -Value $folder
        if ($Behaviour -eq 'quiet') {
            Set-ItemProperty -Path $psKey -Name QuietUninstallString -Value ('"' + $uninstaller + '" /quiet')
        }
        $script:Created += $psKey
        return [pscustomobject]@{ Key = $psKey; Marker = $marker; Arguments = $arguments; Folder = $folder }
    }

    # The log of a removal: in the Intune log folder on a managed device, else in the temp
    # folder the removals run with.
    function Get-RemovalLog {
        param([string]$Slug)
        $name = 'IAFD-Remove-' + $Slug + '.log'
        $paths = @(
            (Join-Path $script:LogTemp $name),
            (Join-Path $env:ProgramData ('Microsoft\IntuneManagementExtension\Logs\' + $name))
        )
        return ($paths | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1)
    }

    function Get-InstalledEntry {
        param([string]$Like)
        foreach ($root in @($script:Roots.HKLM64.Ps, $script:Roots.HKLM32.Ps)) {
            foreach ($key in @(Get-ChildItem -Path $root -ErrorAction SilentlyContinue)) {
                $properties = Get-ItemProperty -Path $key.PSPath
                if ($properties.PSObject.Properties['DisplayName'] -and $properties.DisplayName -like $Like) { return $properties }
            }
        }
        return $null
    }
}

AfterAll {
    foreach ($key in $script:Created) { Remove-Item -Path $key -Recurse -Force -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $script:Work -Recurse -Force -ErrorAction SilentlyContinue
}

Describe 'Detection' {
    It 'finds only the program whose name is exactly the one asked, whatever the case' {
        $wanted = New-FakeSoftware -Name 'IAFD Exact App'
        $other = New-FakeSoftware -Name 'IAFD Exact App Extra'
        $result = Invoke-Removal -Mode Detect -Config @{ names = @('iafd exact app') }
        $result.ExitCode | Should -Be 0
        $result.Output | Should -Be 'Found: IAFD Exact App 1.0'
        Test-Path $wanted.Key | Should -BeTrue
        Test-Path $other.Key | Should -BeTrue
    }

    It 'writes nothing and exits 0 when the program is absent (Intune reads that as "not detected")' {
        $result = Invoke-Removal -Mode Detect -Config @{ names = @('IAFD Nobody Has This') }
        $result.ExitCode | Should -Be 0
        $result.Output | Should -BeNullOrEmpty
    }

    It 'answers present or absent for a requirement rule' {
        New-FakeSoftware -Name 'IAFD Requirement App' | Out-Null
        (Invoke-Removal -Mode Requirement -Config @{ names = @('IAFD Requirement App') }).Output | Should -Be 'present'
        (Invoke-Removal -Mode Requirement -Config @{ names = @('IAFD Nobody Has This') }).Output | Should -Be 'absent'
    }

    It 'sees 32-bit programs and per-user programs' {
        New-FakeSoftware -Name 'IAFD Wow App' -Where HKLM32 | Out-Null
        New-FakeSoftware -Name 'IAFD User App' -Where HKCU | Out-Null
        (Invoke-Removal -Mode Detect -Config @{ names = @('IAFD Wow App') }).Output | Should -Match 'IAFD Wow App'
        (Invoke-Removal -Mode Detect -Config @{ names = @('IAFD User App'); kind = 'user' }).Output | Should -Match 'IAFD User App'
        # A machine-wide rule must not look into the user profile, and the reverse.
        (Invoke-Removal -Mode Detect -Config @{ names = @('IAFD User App') }).Output | Should -BeNullOrEmpty
        (Invoke-Removal -Mode Detect -Config @{ names = @('IAFD Wow App'); kind = 'user' }).Output | Should -BeNullOrEmpty
    }

    It 'applies version rules' {
        New-FakeSoftware -Name 'IAFD Versioned App' -Version '1.4.0' | Out-Null
        New-FakeSoftware -Name 'IAFD Versioned App' -Version '3.0' | Out-Null
        $below = Invoke-Removal -Mode Detect -Config @{ names = @('IAFD Versioned App'); versions = @{ mode = 'below'; value = '2.0' } }
        $below.Output | Should -Be 'Found: IAFD Versioned App 1.4.0'
        $listed = Invoke-Removal -Mode Detect -Config @{ names = @('IAFD Versioned App'); versions = @{ mode = 'list'; values = @('3.0') } }
        $listed.Output | Should -Be 'Found: IAFD Versioned App 3.0'
        $none = Invoke-Removal -Mode Detect -Config @{ names = @('IAFD Versioned App'); versions = @{ mode = 'below'; value = '1.0' } }
        $none.Output | Should -BeNullOrEmpty
    }
}

Describe 'Removal' {
    It 'uses the silent command the program declares, and leaves its neighbour alone' {
        $wanted = New-FakeSoftware -Name 'IAFD Quiet App'
        $other = New-FakeSoftware -Name 'IAFD Quiet App Pro'
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Quiet App'); settle_seconds = 10 }
        $result.ExitCode | Should -Be 0
        $result.Output | Should -Match 'IAFD Quiet App 1.0: removed'
        Test-Path $wanted.Key | Should -BeFalse
        Test-Path $wanted.Marker | Should -BeFalse
        (Get-Content -LiteralPath $wanted.Arguments -Raw).Trim() | Should -Be '/quiet'
        Test-Path $other.Key | Should -BeTrue
        Test-Path $other.Marker | Should -BeTrue
    }

    It 'does not run, as an administrator, an uninstaller that a standard account can change' {
        $program = New-FakeSoftware -Name 'IAFD Writable App'
        # Users may change the folder: they could replace the uninstaller before it runs.
        & icacls.exe $program.Folder /grant '*S-1-5-32-545:(OI)(CI)M' /Q | Out-Null
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Writable App'); settle_seconds = 2 }
        $result.ExitCode | Should -Be 1
        $result.Output | Should -Match 'can be changed by a standard account'
        Test-Path $program.Key | Should -BeTrue
        Test-Path $program.Arguments | Should -BeFalse   # the uninstaller was never started
    }

    It 'refuses to guess: without a silent method nothing is run and the exit code is 1' {
        $program = New-FakeSoftware -Name 'IAFD Plain App' -Behaviour plain
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Plain App'); settle_seconds = 2 }
        $result.ExitCode | Should -Be 1
        $result.Output | Should -Match 'no silent uninstall method'
        Test-Path $program.Key | Should -BeTrue
        Test-Path $program.Arguments | Should -BeFalse   # the uninstaller was never started
    }

    It 'runs the command given in the tool, with the uninstaller path filled in' {
        $program = New-FakeSoftware -Name 'IAFD Command App' -Behaviour plain
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Command App'); command = '{UninstallString} /S /norestart'; settle_seconds = 10 }
        $result.ExitCode | Should -Be 0
        Test-Path $program.Key | Should -BeFalse
        (Get-Content -LiteralPath $program.Arguments -Raw).Trim() | Should -Be '/S /norestart'
    }

    It 'runs an uninstall string that is already silent, as the vendor wrote it' {
        $program = New-FakeSoftware -Name 'IAFD Declared Silent App' -Behaviour plain
        Set-ItemProperty -Path $program.Key -Name UninstallString -Value ('"' + (Join-Path $program.Folder 'uninstall.cmd') + '" "/U:config.xml" /S')
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Declared Silent App'); settle_seconds = 10 }
        $result.ExitCode | Should -Be 0
        Test-Path $program.Key | Should -BeFalse
        (Get-Content -LiteralPath $program.Arguments -Raw).Trim() | Should -Be '"/U:config.xml" /S'
    }

    It 'recognises an NSIS uninstaller by the marker NSIS writes in it, and uses /S' {
        $program = New-FakeSoftware -Name 'IAFD Nsis App' -Behaviour plain
        Add-Content -LiteralPath (Join-Path $program.Folder 'uninstall.cmd') -Value 'rem NullsoftInst' -Encoding ASCII
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Nsis App'); settle_seconds = 10 }
        $result.ExitCode | Should -Be 0
        Test-Path $program.Key | Should -BeFalse
        (Get-Content -LiteralPath $program.Arguments -Raw).Trim() | Should -Be '/S'
    }

    It 'recognises Inno Setup by its registry value, and uses its silent switches' {
        $program = New-FakeSoftware -Name 'IAFD Inno App' -Behaviour plain
        Set-ItemProperty -Path $program.Key -Name 'Inno Setup: Setup Version' -Value '6.2.2'
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Inno App'); settle_seconds = 10 }
        $result.ExitCode | Should -Be 0
        (Get-Content -LiteralPath $program.Arguments -Raw).Trim() | Should -Be '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART'
    }

    It 'recognises a WiX Burn bundle by its cached setup, and uninstalls it quietly' {
        $program = New-FakeSoftware -Name 'IAFD Burn App' -Behaviour plain
        Set-ItemProperty -Path $program.Key -Name BundleCachePath -Value (Join-Path $program.Folder 'uninstall.cmd')
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Burn App'); settle_seconds = 10 }
        $result.ExitCode | Should -Be 0
        (Get-Content -LiteralPath $program.Arguments -Raw).Trim() | Should -Be '/uninstall /quiet /norestart'
    }

    It 'recognises Squirrel by Update.exe --uninstall, and adds -s' {
        $program = New-FakeSoftware -Name 'IAFD Squirrel App' -Behaviour plain -Exe 'Update.exe'
        Set-ItemProperty -Path $program.Key -Name UninstallString -Value ('"' + (Join-Path $program.Folder 'Update.exe') + '" --uninstall')
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Squirrel App'); settle_seconds = 10 }
        $result.ExitCode | Should -Be 0
        Test-Path $program.Key | Should -BeFalse
        (Get-Content -LiteralPath $program.Arguments -Raw).Trim() | Should -Be '--uninstall -s'
    }

    It 'starts a recognised uninstaller itself, not through cmd: %, ^ and & in its path stay plain characters' {
        $program = New-FakeSoftware -Name 'IAFD Odd Path App' -Behaviour plain -Exe 'unins000.exe' -FolderName 'odd %PATH% ^ & path'
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Odd Path App'); settle_seconds = 10 }
        $result.ExitCode | Should -Be 0
        Test-Path $program.Key | Should -BeFalse
        (Get-Content -LiteralPath $program.Arguments -Raw).Trim() | Should -Be '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART'
    }

    It 'reports a failure and goes on with the next program when a recognised uninstaller is missing' {
        $missing = New-FakeSoftware -Name 'IAFD Missing Burn App' -Behaviour plain
        Set-ItemProperty -Path $missing.Key -Name BundleCachePath -Value (Join-Path $missing.Folder 'gone.exe')
        $next = New-FakeSoftware -Name 'IAFD Next App'
        $started = Get-Date
        # A long settle time: a program that never started is not waited for.
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Missing Burn App', 'IAFD Next App'); settle_seconds = 60 }
        ((Get-Date) - $started).TotalSeconds | Should -BeLessThan 45
        $result.ExitCode | Should -Be 1
        $result.Output | Should -Match 'IAFD Missing Burn App 1.0: its uninstaller could not be started'
        $result.Output | Should -Match 'IAFD Next App 1.0: removed'
        Test-Path $missing.Key | Should -BeTrue
        Test-Path $next.Key | Should -BeFalse
        (Get-Content -LiteralPath (Get-RemovalLog -Slug 'iafd-missing-burn-app') -Raw) | Should -Match 'could not start its uninstaller: not found: .*gone\.exe'
    }

    It 'writes no log when the temp folder is open to standard accounts, and still removes the program' {
        $program = New-FakeSoftware -Name 'IAFD Shared Temp App'
        $shared = Join-Path $script:Work 'shared temp'
        New-Item -ItemType Directory -Path $shared -Force | Out-Null
        # What C:\Windows\Temp is for SYSTEM: every user can create files in it.
        & icacls.exe $shared /grant '*S-1-5-32-545:(OI)(CI)(WD,AD)' /Q | Out-Null
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Shared Temp App'); settle_seconds = 10 } -Temp $shared
        $result.ExitCode | Should -Be 0
        $result.Output | Should -Match 'IAFD Shared Temp App 1.0: removed'
        Test-Path $program.Key | Should -BeFalse
        Test-Path -LiteralPath (Join-Path $shared 'IAFD-Remove-iafd-shared-temp-app.log') | Should -BeFalse
    }

    It 'does not write the arguments of the command given in the tool in its log: they may hold a password' {
        $program = New-FakeSoftware -Name 'IAFD Secret App' -Behaviour plain
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Secret App'); command = '{UninstallString} /S /PASSWORD=Hunter2'; settle_seconds = 10 }
        $result.ExitCode | Should -Be 0
        (Get-Content -LiteralPath $program.Arguments -Raw).Trim() | Should -Be '/S /PASSWORD=Hunter2'
        $log = Get-Content -LiteralPath (Get-RemovalLog -Slug 'iafd-secret-app') -Raw
        $log | Should -Match 'command -> .*uninstall\.cmd" \(arguments not logged\)'
        $log | Should -Not -Match 'Hunter2'
    }

    It 'with kind auto, removes what it finds in Programs and features' {
        $program = New-FakeSoftware -Name 'IAFD Auto App'
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Auto App'); kind = 'auto'; settle_seconds = 10 }
        $result.ExitCode | Should -Be 0
        $result.Output | Should -Match 'IAFD Auto App 1.0: removed'
        Test-Path $program.Key | Should -BeFalse
    }

    It 'removes a 32-bit program and a per-user program' {
        $wow = New-FakeSoftware -Name 'IAFD Wow Removal' -Where HKLM32
        $user = New-FakeSoftware -Name 'IAFD User Removal' -Where HKCU
        (Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Wow Removal'); settle_seconds = 10 }).ExitCode | Should -Be 0
        (Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD User Removal'); kind = 'user'; settle_seconds = 10 }).ExitCode | Should -Be 0
        Test-Path $wow.Key | Should -BeFalse
        Test-Path $user.Key | Should -BeFalse
    }

    It 'removes only the versions below the limit' {
        $old = New-FakeSoftware -Name 'IAFD Upgrade App' -Version '19.00'
        $new = New-FakeSoftware -Name 'IAFD Upgrade App' -Version '24.08'
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Upgrade App'); versions = @{ mode = 'below'; value = '23.0' }; settle_seconds = 10 }
        $result.ExitCode | Should -Be 0
        Test-Path $old.Key | Should -BeFalse
        Test-Path $new.Key | Should -BeTrue
    }

    It 'reports a failure when the uninstaller ends but the program is still there' {
        $program = New-FakeSoftware -Name 'IAFD Stubborn App' -Behaviour stubborn
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Stubborn App'); command = '{UninstallString}'; settle_seconds = 3 }
        $result.ExitCode | Should -Be 1
        $result.Output | Should -Match 'still present'
        Test-Path $program.Key | Should -BeTrue
    }

    It 'stops an uninstaller that never ends and reports a failure' {
        $program = New-FakeSoftware -Name 'IAFD Slow App' -Behaviour slow
        $started = Get-Date
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Slow App'); command = '{UninstallString}'; timeout_seconds = 5; settle_seconds = 2 }
        $result.ExitCode | Should -Be 1
        ((Get-Date) - $started).TotalSeconds | Should -BeLessThan 45
        Test-Path $program.Key | Should -BeTrue
    }

    It 'waits for an uninstaller that returns before it has finished' {
        $program = New-FakeSoftware -Name 'IAFD Late App' -Behaviour late
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Late App'); command = '{UninstallString}'; settle_seconds = 40 }
        $result.ExitCode | Should -Be 0
        Test-Path $program.Key | Should -BeFalse
    }

    It 'restarts itself in 64-bit when started from a 32-bit process, as the Intune agent does' {
        $program = New-FakeSoftware -Name 'IAFD Bitness App'
        $intuneLog = Join-Path $env:ProgramData 'Microsoft\IntuneManagementExtension\Logs\IAFD-Remove-iafd-bitness-app.log'
        Remove-Item -LiteralPath $intuneLog -Force -ErrorAction SilentlyContinue
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Bitness App'); settle_seconds = 10 } -From32Bit
        $result.ExitCode | Should -Be 0
        $result.Output | Should -Match 'IAFD Bitness App 1.0: removed'
        Test-Path $program.Key | Should -BeFalse
        $written = Get-RemovalLog -Slug 'iafd-bitness-app'
        $written | Should -Not -BeNullOrEmpty
        $lines = Get-Content -LiteralPath $written
        ($lines -join "`n") | Should -Match '64-bit\]'
        ($lines -join "`n") | Should -Not -Match '32-bit\]'
    }

    It 'does nothing and succeeds when the program is not installed' {
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @('IAFD Nobody Has This') }
        $result.ExitCode | Should -Be 0
        $result.Output | Should -Be 'Nothing to remove'
    }

    It 'treats a hostile name as plain text' {
        $marker = Join-Path $script:Work 'hostile.txt'
        $name = "x'; Set-Content -LiteralPath '$marker' -Value pwned; '"
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @($name) }
        $result.ExitCode | Should -Be 0
        Test-Path $marker | Should -BeFalse
    }
}

Describe 'Real software' {
    # Neither program is part of the GitHub runner image. If one is found before the
    # test installs it, the test is skipped rather than removing something it did not install.

    It 'removes a program installed from an MSI, using its product code' {
        if (Get-InstalledEntry -Like 'Everything*') { Set-ItResult -Skipped -Because 'Everything is already installed'; return }
        $msi = Join-Path $script:Work 'everything.msi'
        Invoke-WebRequest -Uri 'https://www.voidtools.com/Everything-1.4.1.1026.x64.msi' -OutFile $msi -UseBasicParsing
        $install = Start-Process -FilePath msiexec.exe -ArgumentList ('/i "' + $msi + '" /qn /norestart') -Wait -PassThru
        $install.ExitCode | Should -Be 0
        $entry = Get-InstalledEntry -Like 'Everything*'
        $entry | Should -Not -BeNullOrEmpty
        $entry.PSChildName | Should -Match '^\{[0-9A-Fa-f-]{36}\}$'   # a real MSI product code

        (Invoke-Removal -Mode Detect -Config @{ names = @($entry.DisplayName) }).Output | Should -Match '^Found: Everything'
        $result = Invoke-Removal -Mode Uninstall -Config @{ names = @($entry.DisplayName) }
        $result.ExitCode | Should -BeIn @(0, 3010)
        Get-InstalledEntry -Like 'Everything*' | Should -BeNullOrEmpty
        (Invoke-Removal -Mode Detect -Config @{ names = @($entry.DisplayName) }).Output | Should -BeNullOrEmpty
    }

    It 'removes a program installed from an EXE' {
        if (Get-InstalledEntry -Like 'Notepad++*') { Set-ItResult -Skipped -Because 'Notepad++ is already installed'; return }
        $exe = Join-Path $script:Work 'npp.exe'
        Invoke-WebRequest -Uri 'https://github.com/notepad-plus-plus/notepad-plus-plus/releases/download/v8.6.9/npp.8.6.9.Installer.x64.exe' -OutFile $exe -UseBasicParsing
        $install = Start-Process -FilePath $exe -ArgumentList '/S' -Wait -PassThru
        $install.ExitCode | Should -Be 0
        $entry = Get-InstalledEntry -Like 'Notepad++*'
        $entry | Should -Not -BeNullOrEmpty
        # This installer does not record where it installed: use the folder of its uninstaller.
        $program = Join-Path (Split-Path -Parent $entry.UninstallString.Trim('"')) 'notepad++.exe'
        Test-Path $program | Should -BeTrue

        # A single run, as on a device. This installer declares a silent uninstall command,
        # which the script uses on its own; should a future version stop declaring one,
        # the command an administrator would type in the tool is given instead.
        $config = @{ names = @($entry.DisplayName) }
        if (-not $entry.PSObject.Properties['QuietUninstallString']) { $config.command = '{UninstallString} /S' }
        $result = Invoke-Removal -Mode Uninstall -Config $config
        $result.ExitCode | Should -Be 0 -Because $result.Output
        $result.Output | Should -Match 'removed'
        # Its uninstaller returns before it has finished: the script waited for it.
        Get-InstalledEntry -Like 'Notepad++*' | Should -BeNullOrEmpty
        Test-Path $program | Should -BeFalse
    }
}

Describe 'Replacing an older version' {
    BeforeAll {
        # Builds a package folder like the one Intune unpacks on the device: the two
        # scripts from the real renderer, and a stand-in for the new installer.
        function Invoke-Replace {
            param([hashtable]$Removal, [string]$InstallCommand)
            $script:Counter++
            $folder = Join-Path $script:Work ("package $($script:Counter)")
            New-Item -ItemType Directory -Path $folder -Force | Out-Null
            $configPath = Join-Path $script:Work ("replace-$($script:Counter).json")
            @{ removal = $Removal; install_command = $InstallCommand } |
                ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $configPath -Encoding UTF8
            $wrapper = & $script:Python -m iafd.removal Package $configPath $folder
            if ($LASTEXITCODE -ne 0) { throw "rendering failed with exit code $LASTEXITCODE" }
            Set-Content -LiteralPath (Join-Path $folder 'install.cmd') -Encoding ASCII -Value @(
                '@echo off',
                'echo installed> "%~dp0installed.txt"',
                'exit /b %1'
            )
            $ErrorActionPreference = 'Continue'
            # Started from another folder on purpose: the wrapper must find its own files.
            $output = & powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (Join-Path $folder ([string]$wrapper).Trim()) 2>&1
            return [pscustomobject]@{
                ExitCode  = $LASTEXITCODE
                Output    = (@($output) -join "`n")
                Installed = (Test-Path (Join-Path $folder 'installed.txt'))
            }
        }
    }

    It 'removes the old version, then runs the install command' {
        $old = New-FakeSoftware -Name 'IAFD Replace App' -Version '1.0'
        $result = Invoke-Replace -Removal @{ names = @('IAFD Replace App'); versions = @{ mode = 'below'; value = '2.0' }; settle_seconds = 10 } -InstallCommand 'install.cmd 0'
        $result.ExitCode | Should -Be 0
        $result.Installed | Should -BeTrue
        Test-Path $old.Key | Should -BeFalse
    }

    It 'returns the exit code of the installer' {
        New-FakeSoftware -Name 'IAFD Replace Code' -Version '1.0' | Out-Null
        $result = Invoke-Replace -Removal @{ names = @('IAFD Replace Code'); versions = @{ mode = 'below'; value = '2.0' }; settle_seconds = 10 } -InstallCommand 'install.cmd 7'
        $result.ExitCode | Should -Be 7
        $result.Installed | Should -BeTrue
    }

    It 'does not install over an old version it could not remove' {
        $old = New-FakeSoftware -Name 'IAFD Replace Stuck' -Version '1.0' -Behaviour plain
        $result = Invoke-Replace -Removal @{ names = @('IAFD Replace Stuck'); versions = @{ mode = 'below'; value = '2.0' }; settle_seconds = 2 } -InstallCommand 'install.cmd 0'
        $result.ExitCode | Should -Be 1
        $result.Installed | Should -BeFalse
        $result.Output | Should -Match 'not installed'
        Test-Path $old.Key | Should -BeTrue
    }

    It 'leaves a newer version alone and still installs' {
        $newer = New-FakeSoftware -Name 'IAFD Replace Newer' -Version '3.0'
        $result = Invoke-Replace -Removal @{ names = @('IAFD Replace Newer'); versions = @{ mode = 'below'; value = '2.0' }; settle_seconds = 5 } -InstallCommand 'install.cmd 0'
        $result.ExitCode | Should -Be 0
        $result.Installed | Should -BeTrue
        Test-Path $newer.Key | Should -BeTrue
    }
}

Describe 'Store apps and helpers' {
    BeforeAll {
        # Load the functions without running anything, with Store settings.
        $configPath = Join-Path $script:Work 'store.json'
        $script:StoreScript = Join-Path $script:Work 'store.ps1'
        @{ names = @('Contoso.Weather'); kind = 'store'; versions = @{ mode = 'below'; value = '5.0' } } |
            ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $configPath -Encoding UTF8
        & $script:Python -m iafd.removal Detect $configPath $script:StoreScript
        . $script:StoreScript -Mode Library
    }

    It 'compares versions as numbers and leaves alone what it cannot compare' {
        (ConvertTo-ComparableVersion -Text '9.20') | Should -BeLessThan (ConvertTo-ComparableVersion -Text '23.01')
        (ConvertTo-ComparableVersion -Text '8') | Should -Be ([version]'8.0')
        (ConvertTo-ComparableVersion -Text 'beta') | Should -BeNullOrEmpty
        Test-VersionWanted -Version '4.9.1' | Should -BeTrue
        Test-VersionWanted -Version '5.0' | Should -BeFalse
        Test-VersionWanted -Version 'unknown' | Should -BeFalse
    }

    It 'selects Store packages by exact name and version' {
        Mock Get-AppxPackage {
            @(
                [pscustomobject]@{ Name = 'Contoso.Weather'; Version = '4.2.0.0'; PackageFullName = 'Contoso.Weather_4.2.0.0_x64__abc' },
                [pscustomobject]@{ Name = 'Contoso.Weather'; Version = '6.0.0.0'; PackageFullName = 'Contoso.Weather_6.0.0.0_x64__abc' },
                [pscustomobject]@{ Name = 'Contoso.WeatherPro'; Version = '1.0.0.0'; PackageFullName = 'Contoso.WeatherPro_1.0.0.0_x64__abc' }
            )
        }
        $found = Get-StoreSoftware
        $found.Count | Should -Be 1
        $found[0].PackageFullName | Should -Be 'Contoso.Weather_4.2.0.0_x64__abc'
    }

    It 'removes the package for every user and its provisioned copy' {
        Mock Get-AppxPackage { @() }
        Mock Remove-AppxPackage { }
        Mock Get-AppxProvisionedPackage {
            @(
                [pscustomobject]@{ DisplayName = 'Contoso.Weather'; PackageName = 'Contoso.Weather_4.2.0.0_neutral_~_abc' },
                [pscustomobject]@{ DisplayName = 'Contoso.Other'; PackageName = 'Contoso.Other_1.0.0.0_neutral_~_abc' }
            )
        }
        Mock Remove-AppxProvisionedPackage { }
        $entries = @([pscustomobject]@{ Name = 'Contoso.Weather'; Version = '4.2.0.0'; PackageFullName = 'Contoso.Weather_4.2.0.0_x64__abc' })
        $result = @(Remove-StoreSoftware -Entries $entries)
        $result[-1] | Should -Be 0
        Should -Invoke Remove-AppxPackage -Times 1 -Exactly -ParameterFilter { $Package -eq 'Contoso.Weather_4.2.0.0_x64__abc' -and $AllUsers }
        Should -Invoke Remove-AppxProvisionedPackage -Times 1 -Exactly -ParameterFilter { $PackageName -eq 'Contoso.Weather_4.2.0.0_neutral_~_abc' }
    }

    It 'reports a failure when Windows refuses to remove a package' {
        Mock Remove-AppxPackage { throw 'access denied' }
        Mock Get-AppxProvisionedPackage { @() }
        $entries = @([pscustomobject]@{ Name = 'Contoso.Weather'; Version = '4.2.0.0'; PackageFullName = 'Contoso.Weather_4.2.0.0_x64__abc' })
        $result = @(Remove-StoreSoftware -Entries $entries)
        $result[-1] | Should -Be 1
    }

    It 'matches a name exactly, ignoring case only: a character Windows skips when it sorts text makes another name' {
        # Windows PowerShell's -eq and -contains depend on the culture, which skips a
        # soft hyphen or a variation selector: "Microsoft Edge" + one of them was Edge.
        Test-NameWanted -Name 'contoso.weather' | Should -BeTrue
        Test-NameWanted -Name ('Contoso.Weather' + [char]0xFE0F) | Should -BeFalse
        Test-NameWanted -Name ('Contoso.' + [char]0x00AD + 'Weather') | Should -BeFalse
        Mock Get-AppxPackage {
            @([pscustomobject]@{ Name = ('Contoso.Weather' + [char]0x00AD); Version = '4.2.0.0'; PackageFullName = 'Contoso.Weather_4.2.0.0_x64__abc' })
        }
        $found = Get-StoreSoftware
        $found.Count | Should -Be 0
    }

    It 'leaves alone a package signed as part of Windows, or one Windows marks as not removable' {
        Mock Get-AppxPackage {
            @(
                [pscustomobject]@{ Name = 'Contoso.Weather'; Version = '4.2.0.0'; PackageFullName = 'system'; SignatureKind = 'System'; NonRemovable = $false },
                [pscustomobject]@{ Name = 'Contoso.Weather'; Version = '4.3.0.0'; PackageFullName = 'fixed'; SignatureKind = 'Store'; NonRemovable = $true },
                [pscustomobject]@{ Name = 'Contoso.Weather'; Version = '4.4.0.0'; PackageFullName = 'store'; SignatureKind = 'Store'; NonRemovable = $false }
            )
        }
        $found = Get-StoreSoftware
        $found.Count | Should -Be 1
        $found[0].PackageFullName | Should -Be 'store'
    }

    It 'removes a provisioned copy only in the versions chosen in the tool' {
        Mock Get-AppxPackage { @() }
        Mock Remove-AppxPackage { }
        Mock Get-AppxProvisionedPackage {
            @(
                [pscustomobject]@{ DisplayName = 'Contoso.Weather'; Version = '4.2.0.0'; PackageName = 'Contoso.Weather_4.2.0.0_neutral_~_abc' },
                [pscustomobject]@{ DisplayName = 'Contoso.Weather'; Version = '6.0.0.0'; PackageName = 'Contoso.Weather_6.0.0.0_neutral_~_abc' },
                [pscustomobject]@{ DisplayName = 'Contoso.Weather'; PackageName = 'Contoso.Weather_7.1.0.0_neutral_~_abc' }
            )
        }
        Mock Remove-AppxProvisionedPackage { }
        $entries = @([pscustomobject]@{ Name = 'Contoso.Weather'; Version = '4.2.0.0'; PackageFullName = 'Contoso.Weather_4.2.0.0_x64__abc' })
        $result = @(Remove-StoreSoftware -Entries $entries)
        $result[-1] | Should -Be 0
        # The version below 5.0 only; without a Version, the one in the package name counts.
        Should -Invoke Remove-AppxProvisionedPackage -Times 1 -Exactly
        Should -Invoke Remove-AppxProvisionedPackage -Times 1 -Exactly -ParameterFilter { $PackageName -eq 'Contoso.Weather_4.2.0.0_neutral_~_abc' }
    }

    It 'reports a failure when a provisioned copy cannot be removed' {
        Mock Get-AppxPackage { @() }
        Mock Remove-AppxPackage { }
        Mock Get-AppxProvisionedPackage {
            @([pscustomobject]@{ DisplayName = 'Contoso.Weather'; Version = '4.2.0.0'; PackageName = 'Contoso.Weather_4.2.0.0_neutral_~_abc' })
        }
        Mock Remove-AppxProvisionedPackage { throw 'access denied' }
        $entries = @([pscustomobject]@{ Name = 'Contoso.Weather'; Version = '4.2.0.0'; PackageFullName = 'Contoso.Weather_4.2.0.0_x64__abc' })
        $result = @(Remove-StoreSoftware -Entries $entries)
        $result[-1] | Should -Be 1
    }

    It 'reports a failure when the provisioned copies cannot be listed' {
        Mock Remove-AppxPackage { }
        Mock Get-AppxProvisionedPackage { throw 'DISM failed' }
        $entries = @([pscustomobject]@{ Name = 'Contoso.Weather'; Version = '4.2.0.0'; PackageFullName = 'Contoso.Weather_4.2.0.0_x64__abc' })
        $result = @(Remove-StoreSoftware -Entries $entries)
        $result[-1] | Should -Be 1
    }

    It 'keeps the provisioned copy of a package Windows keeps, even when another copy of that name is removed' {
        Mock Get-AppxPackage {
            @(
                [pscustomobject]@{ Name = 'Contoso.Weather'; Version = '4.2.0.0'; PackageFullName = 'system'; SignatureKind = 'System'; NonRemovable = $false },
                [pscustomobject]@{ Name = 'Contoso.Weather'; Version = '4.4.0.0'; PackageFullName = 'store'; SignatureKind = 'Store'; NonRemovable = $false }
            )
        }
        Mock Remove-AppxPackage { }
        Mock Get-AppxProvisionedPackage {
            @([pscustomobject]@{ DisplayName = 'Contoso.Weather'; Version = '4.2.0.0'; PackageName = 'Contoso.Weather_4.2.0.0_neutral_~_abc' })
        }
        Mock Remove-AppxProvisionedPackage { }
        $found = Get-StoreSoftware
        $result = @(Remove-StoreSoftware -Entries $found)
        $result[-1] | Should -Be 0
        Should -Invoke Remove-AppxPackage -Times 1 -Exactly -ParameterFilter { $Package -eq 'store' }
        Should -Invoke Remove-AppxProvisionedPackage -Times 0 -Exactly
    }
}

Describe 'Who can change an uninstaller' {
    BeforeAll {
        $configPath = Join-Path $script:Work 'rights.json'
        $script:RightsScript = Join-Path $script:Work 'rights.ps1'
        @{ names = @('IAFD Rights') } | ConvertTo-Json | Set-Content -LiteralPath $configPath -Encoding UTF8
        & $script:Python -m iafd.removal Uninstall $configPath $script:RightsScript
        . $script:RightsScript -Mode Library
        $script:RightsCounter = 0
        function New-Uninstaller {
            $script:RightsCounter++
            $folder = Join-Path $script:Work ("rights $($script:RightsCounter)")
            New-Item -ItemType Directory -Path $folder -Force | Out-Null
            $file = Join-Path $folder 'unins000.exe'
            Set-Content -LiteralPath $file -Value 'not a program'
            & icacls.exe $folder /setowner '*S-1-5-32-544' /T /Q | Out-Null
            return $file
        }
        function New-Plan {
            param([string]$Path)
            return [pscustomobject]@{ File = $null; Line = '"' + $Path + '" /VERYSILENT' }
        }
        # An uninstaller in "chain N\app", so the rights of the folders above it can be set.
        function New-NestedUninstaller {
            $script:RightsCounter++
            # The folders in the form the script reports them: it judges the path given by
            # GetFullPath, which on Windows PowerShell gives the long form of an 8.3 short
            # name, and TEMP is one on the CI runners (C:\Users\RUNNER~1\...).
            $top = Join-Path ([System.IO.Path]::GetFullPath($script:Work)) ("chain $($script:RightsCounter)")
            $folder = Join-Path $top 'app'
            New-Item -ItemType Directory -Path $folder -Force | Out-Null
            $file = Join-Path $folder 'unins000.exe'
            Set-Content -LiteralPath $file -Value 'not a program'
            & icacls.exe $top /setowner '*S-1-5-32-544' /T /Q | Out-Null
            return [pscustomobject]@{ File = $file; Folder = $folder; Top = $top }
        }
    }

    It 'accepts an uninstaller only administrators and SYSTEM can change' {
        Get-UnsafeUninstaller -Plan (New-Plan -Path (New-Uninstaller)) | Should -BeNullOrEmpty
        $msiexec = [pscustomobject]@{ File = (Join-Path $env:SystemRoot 'System32\msiexec.exe'); Line = '/x' }
        Get-UnsafeUninstaller -Plan $msiexec | Should -BeNullOrEmpty
    }

    It 'accepts an uninstaller an administrator named in the Administrators group can change' {
        # The account running the tests is a direct member of Administrators, like an
        # administrator who installed a program by hand and kept rights on its files.
        $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        Get-TrustedSids | Should -Contain $me
        $file = New-Uninstaller
        & icacls.exe $file /grant ('*' + $me + ':(M)') /Q | Out-Null
        & icacls.exe $file /setowner ('*' + $me) /Q | Out-Null
        Get-UnsafeUninstaller -Plan (New-Plan -Path $file) | Should -BeNullOrEmpty
    }

    It 'refuses an uninstaller a standard account can write' {
        $file = New-Uninstaller
        & icacls.exe $file /grant '*S-1-5-32-545:(M)' /Q | Out-Null
        Get-UnsafeUninstaller -Plan (New-Plan -Path $file) | Should -Match 'S-1-5-32-545 can change'
    }

    It 'refuses a folder where a standard account can add a file next to the uninstaller' {
        $file = New-Uninstaller
        & icacls.exe (Split-Path -Parent $file) /grant '*S-1-5-32-545:(WD)' /Q | Out-Null
        Get-UnsafeUninstaller -Plan (New-Plan -Path $file) | Should -Match 'S-1-5-32-545 can change'
    }

    It 'refuses an uninstaller owned by a standard account' {
        $file = New-Uninstaller
        & icacls.exe $file /setowner '*S-1-5-32-545' /Q | Out-Null
        Get-UnsafeUninstaller -Plan (New-Plan -Path $file) | Should -Match 'is owned by S-1-5-32-545'
    }

    It 'ignores rights that only apply to what will be created inside the folder' {
        $file = New-Uninstaller
        & icacls.exe (Split-Path -Parent $file) /grant '*S-1-5-32-545:(CI)(IO)M' /Q | Out-Null
        Get-UnsafeUninstaller -Plan (New-Plan -Path $file) | Should -BeNullOrEmpty
    }

    It 'refuses an uninstaller whose own folder a standard account can rename' {
        $chain = New-NestedUninstaller
        & icacls.exe $chain.Folder /grant '*S-1-5-32-545:(D)' /Q | Out-Null
        Get-UnsafeUninstaller -Plan (New-Plan -Path $chain.File) | Should -Match ('S-1-5-32-545 can rename or replace ' + [regex]::Escape($chain.Folder) + '$')
    }

    It 'refuses an uninstaller below a folder a standard account can rename, empty, or take over' {
        # D renames the folder itself, DC what it holds; WDAC and WO let an account grant
        # itself either; M holds D, F all of them.
        foreach ($right in @('D', 'DC', 'WDAC', 'WO', 'M', 'F')) {
            $chain = New-NestedUninstaller
            & icacls.exe $chain.Top /grant ('*S-1-5-32-545:(' + $right + ')') /Q | Out-Null
            Get-UnsafeUninstaller -Plan (New-Plan -Path $chain.File) | Should -Match ('S-1-5-32-545 can rename or replace ' + [regex]::Escape($chain.Top) + '$') -Because $right
        }
    }

    It 'refuses an uninstaller below a folder a standard account owns' {
        $chain = New-NestedUninstaller
        & icacls.exe $chain.Top /setowner '*S-1-5-32-545' /Q | Out-Null
        Get-UnsafeUninstaller -Plan (New-Plan -Path $chain.File) | Should -Match ([regex]::Escape($chain.Top) + ' is owned by S-1-5-32-545')
    }

    It 'accepts an uninstaller below a folder where standard accounts can only create entries' {
        # As in C:\ and C:\ProgramData: a new entry cannot take the name of one that exists.
        $chain = New-NestedUninstaller
        & icacls.exe $chain.Top /grant '*S-1-5-32-545:(WD,AD,WEA,WA)' /Q | Out-Null
        Get-UnsafeUninstaller -Plan (New-Plan -Path $chain.File) | Should -BeNullOrEmpty
    }

    It 'accepts an uninstaller in a locked folder of C:\ProgramData, where every user can create folders' {
        $top = Join-Path $env:ProgramData ('iafd-test-' + [guid]::NewGuid().ToString('N'))
        $folder = Join-Path $top 'app'
        New-Item -ItemType Directory -Path $folder -Force | Out-Null
        try {
            $file = Join-Path $folder 'unins000.exe'
            Set-Content -LiteralPath $file -Value 'not a program'
            # Only the uninstaller's folder is locked; the one above keeps what C:\ProgramData
            # gives every user: creating files and folders in it.
            $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
            & icacls.exe $folder /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' ('*' + $me + ':(OI)(CI)F') /Q | Out-Null
            Get-UnsafeUninstaller -Plan (New-Plan -Path $file) | Should -BeNullOrEmpty
        }
        finally { Remove-Item -LiteralPath $top -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'does not count Delete on the root of a drive, which cannot be renamed, but counts DC there' {
        # A drive letter for a folder of the tests (subst), whose root a standard account can delete.
        $root = Join-Path $script:Work ('drive ' + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path (Join-Path $root 'app') -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $root 'app\unins000.exe') -Value 'not a program'
        & icacls.exe $root /setowner '*S-1-5-32-544' /T /Q | Out-Null
        & icacls.exe $root /grant '*S-1-5-32-545:(D)' /Q | Out-Null
        $letter = [string](@([char[]](90..68) | Where-Object { -not (Test-Path -LiteralPath ([string]$_ + ':\')) })[0])
        & subst.exe ($letter + ':') $root
        $LASTEXITCODE | Should -Be 0
        try {
            $file = $letter + ':\app\unins000.exe'
            Get-UnsafeUninstaller -Plan (New-Plan -Path $file) | Should -BeNullOrEmpty
            & icacls.exe $root /grant '*S-1-5-32-545:(DC)' /Q | Out-Null
            Get-UnsafeUninstaller -Plan (New-Plan -Path $file) | Should -Match ('S-1-5-32-545 can rename or replace ' + $letter + ':\\$')
        }
        finally { & subst.exe ($letter + ':') /d | Out-Null }
    }

    It 'ignores app-package and capability SIDs, which give a standard account nothing on their own' {
        $chain = New-NestedUninstaller
        & icacls.exe $chain.Top /grant '*S-1-15-3-1024-1:(F)' /Q | Out-Null
        & icacls.exe $chain.Folder /grant '*S-1-15-2-1:(M)' /Q | Out-Null
        & icacls.exe $chain.File /grant '*S-1-15-2-1:(M)' /Q | Out-Null
        Get-UnsafeUninstaller -Plan (New-Plan -Path $chain.File) | Should -BeNullOrEmpty
        # A service SID is an account of its own: it still counts.
        & icacls.exe $chain.Top /grant '*S-1-5-80-0:(M)' /Q | Out-Null
        Get-UnsafeUninstaller -Plan (New-Plan -Path $chain.File) | Should -Match ('S-1-5-80-0 can rename or replace ' + [regex]::Escape($chain.Top) + '$')
    }

    It 'refuses only the entry whose rights cannot be read, says why, and goes on with the next one' {
        $blocked = New-NestedUninstaller
        $fine = New-NestedUninstaller
        $reason = 'its uninstaller or one of its folders could not be inspected: rights not readable (test)'
        # Pester 6 does not fall back to the real command: the default mock calls it.
        $script:RealGetAcl = Get-Command -Name Get-Acl -CommandType Cmdlet
        $script:BlockedTop = $blocked.Top
        Mock Get-Acl { & $script:RealGetAcl -LiteralPath $LiteralPath }
        Mock Get-Acl { throw 'rights not readable (test)' } -ParameterFilter { $LiteralPath -eq $script:BlockedTop }
        Get-UnsafeUninstaller -Plan (New-Plan -Path $blocked.File) | Should -Be $reason
        Get-UnsafeUninstaller -Plan (New-Plan -Path $fine.File) | Should -BeNullOrEmpty
        # In a removal: the first entry is reported and not run, the second one is removed.
        Mock Test-Elevated { $true }
        Mock Write-Log { }
        Mock Invoke-Plan { 0 }
        Mock Wait-EntryGone { $true }
        $entries = @(
            [pscustomobject]@{ Name = 'IAFD Blocked'; Version = '1.0'; KeyName = 'IAFD-Blocked'; UninstallString = ('"' + $blocked.File + '"'); QuietUninstallString = ('"' + $blocked.File + '" /S') },
            [pscustomobject]@{ Name = 'IAFD Fine'; Version = '1.0'; KeyName = 'IAFD-Fine'; UninstallString = ('"' + $fine.File + '"'); QuietUninstallString = ('"' + $fine.File + '" /S') }
        )
        $out = @(Remove-RegistrySoftware -Entries $entries)
        $out | Should -Be @(('IAFD Blocked 1.0: not run, ' + $reason), 'IAFD Fine 1.0: removed', 1)
        Should -Invoke Invoke-Plan -Times 1 -Exactly
    }

    It 'names the account and the folder in what the device reports, not only in the log' {
        $chain = New-NestedUninstaller
        & icacls.exe $chain.Top /grant '*S-1-5-32-545:(DC)' /Q | Out-Null
        Mock Test-Elevated { $true }
        Mock Write-Log { }
        Mock Invoke-Plan { 0 }
        $entry = [pscustomobject]@{ Name = 'IAFD Chain'; Version = '2.0'; KeyName = 'IAFD-Chain'; UninstallString = ('"' + $chain.File + '"'); QuietUninstallString = ('"' + $chain.File + '" /S') }
        $out = @(Remove-RegistrySoftware -Entries @($entry))
        $out[0] | Should -Be ('IAFD Chain 2.0: not run, its uninstaller can be changed by a standard account: S-1-5-32-545 can rename or replace ' + $chain.Top)
        $out[-1] | Should -Be 1
        Should -Invoke Invoke-Plan -Times 0 -Exactly
    }

    It 'judges the folders a path with .. really goes through' {
        $chain = New-NestedUninstaller
        & icacls.exe $chain.Top /grant '*S-1-5-32-545:(DC)' /Q | Out-Null
        # "missing" is not there: Windows drops it with the .. that follows it.
        $path = Join-Path $chain.Top 'missing\..\app\unins000.exe'
        Get-UnsafeUninstaller -Plan (New-Plan -Path $path) | Should -Match ('S-1-5-32-545 can rename or replace ' + [regex]::Escape($chain.Top) + '$')
    }

    It 'judges the file a recognised uninstaller starts as it is written, and a command line as cmd expands it' {
        # A folder literally named %IAFD_TEST_DIR%, where standard accounts can add files.
        $literal = Join-Path $script:Work '%IAFD_TEST_DIR%'
        New-Item -ItemType Directory -Path $literal -Force | Out-Null
        $file = Join-Path $literal 'unins000.exe'
        Set-Content -LiteralPath $file -Value 'not a program'
        & icacls.exe $literal /setowner '*S-1-5-32-544' /T /Q | Out-Null
        & icacls.exe $literal /grant '*S-1-5-32-545:(WD)' /Q | Out-Null
        # The variable names a folder only administrators and SYSTEM can change.
        $env:IAFD_TEST_DIR = Split-Path -Parent (New-Uninstaller)
        try {
            # Started as written: the folder named %IAFD_TEST_DIR% is the one judged.
            Get-UnsafeUninstaller -Plan ([pscustomobject]@{ File = $file; Line = '/S' }) | Should -Match 'S-1-5-32-545 can change'
            # Through cmd, %IAFD_TEST_DIR% becomes the other folder: that one is judged.
            Get-UnsafeUninstaller -Plan ([pscustomobject]@{ File = $null; Line = '"%IAFD_TEST_DIR%\unins000.exe" /S' }) | Should -BeNullOrEmpty
        }
        finally { Remove-Item -Path Env:\IAFD_TEST_DIR -ErrorAction SilentlyContinue }
    }

    It 'starts a recognised uninstaller only from a full path to a file that exists: the one it judged' {
        $file = New-Uninstaller
        { Invoke-Plan -Plan ([pscustomobject]@{ Method = 'inno'; File = 'unins000.exe'; Line = '/S' }) } | Should -Throw '*not found: unins000.exe*'
        { Invoke-Plan -Plan ([pscustomobject]@{ Method = 'burn'; File = 'C:\nowhere\setup.exe'; Line = '/S' }) } | Should -Throw '*not found*'
        # Windows would complete a name without extension with .exe: not judged, not started.
        { Invoke-Plan -Plan ([pscustomobject]@{ Method = 'inno'; File = $file.Substring(0, $file.Length - 4); Line = '/S' }) } | Should -Throw '*not found*'
    }

    It 'judges a bare program name as the one in System32, the folder cmd starts in' {
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ File = $null; Line = 'rundll32.exe x' }) | Should -BeNullOrEmpty
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ File = $null; Line = 'rundll32 x' }) | Should -BeNullOrEmpty
    }

    It 'does not run a line whose program it cannot find as a full path: cmd would look for it elsewhere' {
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ File = $null; Line = 'iafd-nowhere.exe /S' }) | Should -Match 'cannot be found'
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ File = $null; Line = 'tools\unins000.exe /S' }) | Should -Match 'cannot be found'
        Get-UnsafeUninstaller -Plan (New-Plan -Path 'C:\nowhere\unins000.exe') | Should -Match 'cannot be found'
    }

    It 'judges nothing for an empty line, which starts nothing' {
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ File = $null; Line = '' }) | Should -BeNullOrEmpty
    }

    It 'judges the program cmd finds for a name without extension, as it completes it with .exe' {
        $file = New-Uninstaller
        & icacls.exe $file /grant '*S-1-5-32-545:(M)' /Q | Out-Null
        $line = '"' + $file.Substring(0, $file.Length - 4) + '" /S'
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ File = $null; Line = $line }) | Should -Match 'S-1-5-32-545 can change'
    }

    It 'reads an unquoted program as cmd does, up to the first space' {
        # The folder name holds a space: cmd looks for "...\rights N" cut at "rights".
        $file = New-Uninstaller
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ File = $null; Line = ($file + ' /S') }) | Should -Match 'cannot be found'
    }

    It 'does not run a line from the registry that would start more than one program' {
        $safe = '"' + (New-Uninstaller) + '"'
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ($safe + ' /S & C:\Users\Public\x.exe') }) | Should -Match 'more than one program'
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'declared-silent'; File = $null; Line = ($safe + ' /S | more') }) | Should -Match 'more than one program'
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ($safe + ' /S > C:\Users\Public\x.txt') }) | Should -Match 'more than one program'
        # Between quotes, & is part of an argument.
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ($safe + ' /S "/LOG=R&D.txt"') }) | Should -BeNullOrEmpty
        # A command typed in the tool is the administrator's own: only its first program is judged.
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'command'; File = $null; Line = ($safe + ' /S & echo done') }) | Should -BeNullOrEmpty
    }

    It 'starts cmd in System32, the folder where it judged a bare program name' {
        $out = Join-Path $script:Work ('cwd-' + [guid]::NewGuid().ToString('N') + '.txt')
        $code = Invoke-Plan -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ('cd > "' + $out + '"') })
        $code | Should -Be 0
        (Get-Content -LiteralPath $out | Select-Object -First 1).Trim() | Should -Be (Join-Path $env:SystemRoot 'System32')
    }

    It 'starts cmd without NoDefaultCurrentDirectoryInExePath, which would make it skip System32 for a bare name' {
        $out = Join-Path $script:Work ('nodefault-' + [guid]::NewGuid().ToString('N') + '.txt')
        $env:NoDefaultCurrentDirectoryInExePath = '1'
        try { $code = Invoke-Plan -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ('echo [%NoDefaultCurrentDirectoryInExePath%] > "' + $out + '"') }) }
        finally { Remove-Item -Path Env:\NoDefaultCurrentDirectoryInExePath -ErrorAction SilentlyContinue }
        $code | Should -Be 0
        (Get-Content -LiteralPath $out | Select-Object -First 1).Trim() | Should -Be '[%NoDefaultCurrentDirectoryInExePath%]'
    }

    It 'accepts a quoted program whose path holds characters cmd keeps between quotes: ( ) , ; = &' {
        $folder = Join-Path $script:Work 'Program Files (x86), R&D; a=b'
        New-Item -ItemType Directory -Path $folder -Force | Out-Null
        $file = Join-Path $folder 'unins000.exe'
        Set-Content -LiteralPath $file -Value 'not a program'
        & icacls.exe $folder /setowner '*S-1-5-32-544' /T /Q | Out-Null
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ('"' + $file + '" /S') }) | Should -BeNullOrEmpty
    }

    It 'reads the program as cmd does when text follows its closing quote, and does not run it' {
        $file = New-Uninstaller
        $stem = $file.Substring(0, $file.Length - 4)
        # cmd starts "...\unins000evil.exe" here, not "...\unins000.exe".
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ('"' + $stem + '"evil.exe /S') }) | Should -Match 'cannot be found'
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ($file + '"x y" /S') }) | Should -Match 'cannot be found'
    }

    It 'reads ^ and quotes as cmd does: a ^" does not open quotes' {
        $safe = '"' + (New-Uninstaller) + '"'
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ($safe + ' /S ^" & C:\Users\Public\x.exe ^"') }) | Should -Match 'more than one program'
        # ^& outside quotes is a plain &.
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ($safe + ' /S /NAME=R^&D') }) | Should -BeNullOrEmpty
    }

    It 'does not run a line cmd alone can expand, or one that holds a line break' {
        $safe = '"' + (New-Uninstaller) + '"'
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ($safe + ' /S %IAFD_X:~0,1%') }) | Should -Match 'more than one program'
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ($safe + " /S`nC:\Users\Public\x.exe") }) | Should -Match 'more than one program'
    }

    It 'judges only a local full path: not a network share, nor an alternate data stream' {
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = '"\\server\share\unins000.exe" /S' }) | Should -Match 'cannot be found'
        $file = New-Uninstaller
        Get-UnsafeUninstaller -Plan ([pscustomobject]@{ Method = 'quiet'; File = $null; Line = ('"' + $file + ':s.exe" /S') }) | Should -Match 'cannot be found'
    }

    It 'checks what the registry puts into a command typed in the tool' {
        $safe = '"' + (New-Uninstaller) + '"'
        $plan = [pscustomobject]@{ Method = 'command'; File = $null; Line = ($safe + ' /S & echo done'); Inserted = @('C:\Users\Public & C:\Users\Public\x.exe') }
        Get-UnsafeUninstaller -Plan $plan | Should -Match 'more than one program'
        $plan = [pscustomobject]@{ Method = 'command'; File = $null; Line = ($safe + ' /S & echo done'); Inserted = @($safe + ' /S') }
        Get-UnsafeUninstaller -Plan $plan | Should -BeNullOrEmpty
    }
}

Describe 'The log' {
    BeforeAll {
        $configPath = Join-Path $script:Work 'log.json'
        $script:LogScript = Join-Path $script:Work 'log.ps1'
        @{ names = @('IAFD Log App') } | ConvertTo-Json | Set-Content -LiteralPath $configPath -Encoding UTF8
        & $script:Python -m iafd.removal Uninstall $configPath $script:LogScript
        . $script:LogScript -Mode Library
        $script:LogName = 'IAFD-Remove-iafd-log-app.log'
        $script:LogCounter = 0
        # A folder only administrators and SYSTEM can change, like the Intune log folder.
        function New-LogFolder {
            $script:LogCounter++
            $folder = Join-Path $script:Work ("log $($script:LogCounter)")
            New-Item -ItemType Directory -Path $folder -Force | Out-Null
            return $folder
        }
        # Get-LogFile, with these folders standing for ProgramData and the temp folder.
        function Invoke-GetLogFile {
            param([string]$ProgramData, [string]$Temp)
            $saved = @($env:ProgramData, $env:TEMP)
            try {
                $env:ProgramData = $ProgramData
                $env:TEMP = $Temp
                return (Get-LogFile)
            }
            finally {
                $env:ProgramData = $saved[0]
                $env:TEMP = $saved[1]
            }
        }
        function New-IntuneLogFolder {
            param([string]$ProgramData)
            $folder = Join-Path $ProgramData 'Microsoft\IntuneManagementExtension\Logs'
            New-Item -ItemType Directory -Path $folder -Force | Out-Null
            return $folder
        }
    }

    It 'writes in the Intune log folder first' {
        $programData = New-LogFolder
        $intune = New-IntuneLogFolder -ProgramData $programData
        Invoke-GetLogFile -ProgramData $programData -Temp (New-LogFolder) | Should -Be (Join-Path $intune $script:LogName)
    }

    It 'falls back to the temp folder on a device without the Intune agent' {
        $temp = New-LogFolder
        Invoke-GetLogFile -ProgramData (New-LogFolder) -Temp $temp | Should -Be (Join-Path $temp $script:LogName)
        Test-Path -LiteralPath (Join-Path $temp $script:LogName) | Should -BeTrue
    }

    It 'writes no log in a folder where a standard account can create files, as C:\Windows\Temp is for SYSTEM' {
        $temp = New-LogFolder
        & icacls.exe $temp /grant '*S-1-5-32-545:(OI)(CI)(WD,AD)' /Q | Out-Null
        Invoke-GetLogFile -ProgramData (New-LogFolder) -Temp $temp | Should -Be ''
        Test-Path -LiteralPath (Join-Path $temp $script:LogName) | Should -BeFalse
    }

    It 'skips an Intune log folder a standard account can write to' {
        $programData = New-LogFolder
        $intune = New-IntuneLogFolder -ProgramData $programData
        & icacls.exe $intune /grant '*S-1-5-32-545:(WD)' /Q | Out-Null
        $temp = New-LogFolder
        Invoke-GetLogFile -ProgramData $programData -Temp $temp | Should -Be (Join-Path $temp $script:LogName)
        Test-Path -LiteralPath (Join-Path $intune $script:LogName) | Should -BeFalse
    }

    It 'names only the first word of a command given in the tool, whatever its form' {
        $cases = @(
            @{ Line = '"C:\a b\uninstall.exe" /S /PASSWORD=Hunter2'; Want = 'command -> "C:\a b\uninstall.exe" (arguments not logged)' },
            @{ Line = 'uninst.cmd /PASSWORD=Hunter2 /then setup.exe'; Want = 'command -> uninst.cmd (arguments not logged)' },
            @{ Line = 'cmd /c set PW=Hunter2&& C:\x\u.exe /S'; Want = 'command -> cmd (arguments not logged)' },
            @{ Line = 'C:\x\remove.bat Hunter2 C:\y\z.exe'; Want = 'command -> C:\x\remove.bat (arguments not logged)' }
        )
        foreach ($case in $cases) {
            Get-PlanDescription -Plan ([pscustomobject]@{ Method = 'command'; File = $null; Line = $case.Line }) | Should -Be $case.Want
        }
        # The switches of a recognised installer are the script's own: written in full.
        Get-PlanDescription -Plan ([pscustomobject]@{ Method = 'inno'; File = 'C:\a\unins000.exe'; Line = '/VERYSILENT' }) | Should -Be 'inno -> C:\a\unins000.exe /VERYSILENT'
    }

    It 'lets the account running the script use its own folder' {
        $folder = New-LogFolder
        & icacls.exe $folder /grant '*S-1-5-32-545:(WD)' /Q | Out-Null
        Get-WriteRisk -Path $folder -Folder | Should -Match 'S-1-5-32-545 can change'
        Get-WriteRisk -Path $folder -Folder -AlsoTrusted 'S-1-5-32-545' | Should -BeNullOrEmpty
    }
}

Describe 'Script quality' {
    It 'has no PSScriptAnalyzer error' {
        $problems = @()
        foreach ($name in @('Remove-Software.ps1', 'Replace-Software.ps1')) {
            $problems += @(Invoke-ScriptAnalyzer -Path (Join-Path $script:Repo "src\iafd\scripts\$name") -Severity Error)
        }
        ($problems | ForEach-Object { "$($_.Line): $($_.RuleName) $($_.Message)" }) -join "`n" | Should -BeNullOrEmpty
    }
}
