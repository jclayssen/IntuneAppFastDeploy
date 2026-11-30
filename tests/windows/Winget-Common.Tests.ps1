# Runs the shared winget functions (src/iafd/scripts/winget/Winget-Common.ps1) on a real Windows.
#
# The winget output comes from synthetic fixtures (tests/windows/fixtures/winget, see its
# README) and from a fake winget.exe (WingetFake.ps1) that replays them. Needs Pester 6.2;
# no administrator rights, except one test that creates a symbolic link (skipped without).

BeforeAll {
    $script:Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
    . (Join-Path $script:Repo 'src\iafd\scripts\winget\Winget-Common.ps1')
    . (Join-Path $PSScriptRoot 'WingetFake.ps1')
    $script:Fixtures = Join-Path $PSScriptRoot 'fixtures\winget'
    $script:Work = Join-Path $env:TEMP ('iafd-winget-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $script:Work -Force | Out-Null
    $script:Ellipsis = [string][char]0x2026

    # The lines of a fixture, split the way Invoke-Winget splits what winget prints.
    function Read-Fixture {
        param([string]$Name)
        $text = [System.IO.File]::ReadAllText((Join-Path $script:Fixtures $Name), [System.Text.Encoding]::UTF8)
        return @(Split-WingetOutput -Text $text)
    }

    function Read-Upgrade {
        param([string]$Name)
        return @(ConvertFrom-WingetOutput -Lines (Read-Fixture -Name $Name))
    }

    # One row as text, so a whole table compares in one assertion with a readable diff.
    function Format-Row {
        param($Row)
        return ('{0}|{1}|{2}|{3}|skip={4}|cut={5}' -f $Row.Id, $Row.Installed, $Row.Available, $Row.Name, $Row.Skip, $Row.Truncated)
    }

    function Format-Table {
        param([object[]]$Rows)
        return (@($Rows | ForEach-Object { Format-Row -Row $_ }) -join "`n")
    }

    # A fake WindowsApps folder: one folder per name, each with a winget.exe unless told otherwise.
    function New-WindowsApps {
        param([string]$Root, [string[]]$Folders, [string[]]$WithoutExe = @())
        New-Item -ItemType Directory -Path $Root -Force | Out-Null
        foreach ($folder in $Folders) {
            $path = Join-Path $Root $folder
            New-Item -ItemType Directory -Path $path -Force | Out-Null
            if ($WithoutExe -notcontains $folder) { Set-Content -LiteralPath (Join-Path $path 'winget.exe') -Value 'fake' }
        }
    }

    function Get-AppInstallerFolder {
        param([string]$Version, [string]$Arch)
        return ('Microsoft.DesktopAppInstaller_' + $Version + '_' + $Arch + '__8wekyb3d8bbwe')
    }
}

AfterAll {
    Remove-Item -LiteralPath $script:Work -Recurse -Force -ErrorAction SilentlyContinue
}

Describe 'Reading the upgrade table' {
    It 'reads the English table' {
        $rows = Read-Upgrade -Name 'upgrade-en.txt'
        Format-Table -Rows $rows | Should -Be (@(
                'Microsoft.VCRedist.2015+.x64|14.38.33135.0|14.42.34433.0|Microsoft Visual C++ 2015-2022 Redistributable (x64) - 14.38.33135|skip=False|cut=False',
                'Notepad++.Notepad++|8.6.9|8.7.1|Notepad++ (64-bit x64)|skip=False|cut=False',
                '7zip.7zip|23.01|24.08|7-Zip 23.01 (x64)|skip=False|cut=False',
                'Git.Git|2.45.2|2.47.1|Git|skip=False|cut=False',
                'Microsoft.PowerShell|7.4.5.0|7.4.6.0|PowerShell 7-x64|skip=False|cut=False'
            ) -join "`n")
    }

    It 'reads the French table and stops before the second one' {
        $name = 'Lecteur multim' + [char]0x00E9 + 'dia VLC'
        $rows = Read-Upgrade -Name 'upgrade-fr.txt'
        Format-Table -Rows $rows | Should -Be (@(
                'Notepad++.Notepad++|8.6.9|8.7.1|Notepad++ (64-bit x64)|skip=False|cut=False',
                ('VideoLAN.VLC|3.0.20|3.0.21|' + $name + '|skip=False|cut=False')
            ) -join "`n")
    }

    It 'stops before the explicit-targeting table in English too' {
        $rows = Read-Upgrade -Name 'upgrade-explicit-en.txt'
        ($rows | ForEach-Object { $_.Id }) -join ',' | Should -Be 'Notepad++.Notepad++,7zip.7zip'
    }

    It 'reads a table without the Source column' {
        $rows = Read-Upgrade -Name 'upgrade-nosource.txt'
        Format-Table -Rows $rows | Should -Be (@(
                'Mozilla.Firefox.fr|132.0.2|133.0|Mozilla Firefox (x64 fr)|skip=False|cut=False',
                'VideoLAN.VLC|3.0.20|3.0.21|VLC media player|skip=False|cut=False',
                'Google.Chrome|131.0.6778.86|131.0.6778.109|Google Chrome|skip=False|cut=False',
                'Python.Python.3.13|3.13.0|3.13.1-rc.1|Python 3.13.0 (64-bit)|skip=False|cut=False'
            ) -join "`n")
    }

    It 'skips version ranges' {
        $rows = Read-Upgrade -Name 'upgrade-range.txt'
        Format-Table -Rows $rows | Should -Be (@(
                'Zoom.Zoom|< 6.2.11|6.3.0|Zoom Workplace (64-bit)|skip=True|cut=False',
                'Git.Git|2.45.2|2.47.1|Git|skip=False|cut=False'
            ) -join "`n")
    }

    It 'marks a cut Id and recovers it from the export' {
        $rows = Read-Upgrade -Name 'upgrade-truncated-en.txt'
        $e = $script:Ellipsis
        Format-Table -Rows $rows | Should -Be (@(
                ('Microsoft.VCRedist.2015+.x' + $e + '|14.38.33135.0|14.42.34433.0|Microsoft Visual C++ 2015-202' + $e + '|skip=False|cut=True'),
                ('JetBrains.IntelliJIDEA.Com' + $e + '|242.23726.103|243.22562.218|IntelliJ IDEA Community Editi' + $e + '|skip=False|cut=True'),
                ('Google.Chrome|131.0.6778.86|131.0.6778.1' + $e + '|Google Chrome|skip=True|cut=False'),
                'Git.Git|2.45.2|2.47.1|Git|skip=False|cut=False'
            ) -join "`n")
        $export = [System.IO.File]::ReadAllText((Join-Path $script:Fixtures 'export.json'), [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        # The Id as cut, with or without its ellipsis, in any case.
        Resolve-TruncatedId -Prefix $rows[1].Id -Export $export | Should -Be 'JetBrains.IntelliJIDEA.Community'
        Resolve-TruncatedId -Prefix 'jetbrains.intellijidea.com' -Export $export | Should -Be 'JetBrains.IntelliJIDEA.Community'
        # Two matches (x64 and x86), none, an empty prefix, no export: nothing.
        Resolve-TruncatedId -Prefix $rows[0].Id -Export $export | Should -BeNullOrEmpty
        Resolve-TruncatedId -Prefix 'Contoso.Nothing' -Export $export | Should -BeNullOrEmpty
        Resolve-TruncatedId -Prefix $script:Ellipsis -Export $export | Should -BeNullOrEmpty
        Resolve-TruncatedId -Prefix 'Git' -Export $null | Should -BeNullOrEmpty
    }

    It 'counts an Id listed twice in the export as one match' {
        $export = '{"Sources":[{"Packages":[{"PackageIdentifier":"Contoso.App"}]},{"Packages":[{"PackageIdentifier":"contoso.app"},{"PackageIdentifier":"Other.App"}]}]}' | ConvertFrom-Json
        Resolve-TruncatedId -Prefix 'Contoso.A' -Export $export | Should -Be 'Contoso.App'
    }

    It 'finds no table when there is nothing to update' {
        @(Read-Upgrade -Name 'upgrade-none-fr.txt').Count | Should -Be 0
        @(Get-WingetTable -Lines (ConvertTo-CleanLine -Lines (Read-Fixture -Name 'upgrade-none-fr.txt'))).Count | Should -Be 0
    }
}

Describe 'Pieces of the table reader' {
    It 'keeps the text after the last carriage return, without escape codes or trailing spaces' {
        $esc = [string][char]27
        $lines = @(
            ($esc + '[?25l  - ' + "`r" + '  \ ' + "`r" + $esc + '[2K' + $esc + ']9;4;0;0' + $esc + '\' + 'Name   Id  ' + $esc + '[0m   '),
            ($esc + ']0;title' + [char]7 + '-----------'),
            '',
            "progress`r"
        )
        $clean = @(ConvertTo-CleanLine -Lines $lines)
        $clean -join '|' | Should -Be 'Name   Id|-----------||'
    }

    It 'splits lines on CRLF and LF, keeping lone carriage returns' {
        $parts = @(Split-WingetOutput -Text ("a`r`nb`nc`rd`r`n`r`n"))
        $parts -join '|' | Should -Be ("a|b|c`rd|")
        @(Split-WingetOutput -Text '').Count | Should -Be 0
    }

    It 'starts a table only after a line of at least ten dashes' {
        $lines = @('---------', 'App  Contoso.App  1.0  2.0')
        @(Get-WingetTable -Lines $lines).Count | Should -Be 0
    }

    It 'ends the table at a blank line' {
        $lines = @('----------', 'App  Contoso.App  1.0  2.0', '', 'Other  Contoso.Other  1.0  2.0')
        @(Get-WingetTable -Lines $lines) -join '|' | Should -Be 'App  Contoso.App  1.0  2.0'
    }

    It 'decides the Source column from the rows' {
        Test-WingetSourceColumn -Rows @() | Should -BeFalse
        Test-WingetSourceColumn -Rows @('App Contoso.App 1.0 2.0 winget', 'B Contoso.B 1 2 WINGET') | Should -BeTrue
        Test-WingetSourceColumn -Rows @('App Contoso.App 1.0 2.0 winget', 'B Contoso.B 1 2') | Should -BeFalse
    }

    It 'ends a Source table at the first row without winget as its source' {
        $lines = @('----------', 'App  Contoso.App  1.0  2.0  winget', 'Store  Contoso.Store  1.0  2.0  msstore')
        @(Get-WingetTable -Lines $lines) -join '|' | Should -Be 'App  Contoso.App  1.0  2.0  winget'
    }

    It 'reads a row from the right and keeps the spaces of the name' {
        $row = ConvertFrom-UpgradeRow -Line 'My  App  Contoso.App  1.0  2.0' -HasSource $false
        Format-Row -Row $row | Should -Be 'Contoso.App|1.0|2.0|My  App|skip=False|cut=False'
        $row = ConvertFrom-UpgradeRow -Line 'Contoso.App 1.0 2.0' -HasSource $false
        $row.Name | Should -Be ''
        $row = ConvertFrom-UpgradeRow -Line 'App Contoso.App 1.0 2.0 winget' -HasSource $true
        Format-Row -Row $row | Should -Be 'Contoso.App|1.0|2.0|App|skip=False|cut=False'
    }

    It 'skips both forms of an approximate version' {
        (ConvertFrom-UpgradeRow -Line 'App Contoso.App > 1.0 2.0' -HasSource $false).Installed | Should -Be '> 1.0'
        (ConvertFrom-UpgradeRow -Line 'App Contoso.App > 1.0 2.0' -HasSource $false).Skip | Should -BeTrue
        (ConvertFrom-UpgradeRow -Line 'App Contoso.App <1.0 2.0' -HasSource $false).Skip | Should -BeTrue
        (ConvertFrom-UpgradeRow -Line 'App Contoso.App 1.0 >2.0' -HasSource $false).Skip | Should -BeTrue
        (ConvertFrom-UpgradeRow -Line ('App Contoso.App 1.0' + $script:Ellipsis + ' 2.0') -HasSource $false).Skip | Should -BeTrue
    }

    It 'refuses what is not a row' {
        $e = $script:Ellipsis
        foreach ($line in @(
                '',
                'Contoso.App 1.0',
                '< 1.0 2.0',
                '5 upgrades available.',
                ('2 mises ' + [char]0x00E0 + ' niveau disponibles.'),
                '1 package(s) have version numbers that cannot be determined. Use --include-unknown to see all results.',
                'The following packages have an upgrade available, but require explicit targeting for upgrade:',
                'App Contoso..App 1.0 2.0',
                'App Contoso/App.X 1.0 2.0',
                ('App Contoso/Ap' + $e + ' 1.0 2.0'),
                ('App ' + $e + ' 1.0 2.0'))) {
            ConvertFrom-UpgradeRow -Line $line -HasSource $false | Should -BeNullOrEmpty -Because $line
            ConvertFrom-UpgradeRow -Line ($line + ' winget') -HasSource $true | Should -BeNullOrEmpty -Because $line
        }
        ConvertFrom-UpgradeRow -Line 'App Contoso.App 1.0 2.0 msstore' -HasSource $true | Should -BeNullOrEmpty
    }

    It 'accepts a cut Id even before its first dot' {
        $row = ConvertFrom-UpgradeRow -Line ('App Contos' + $script:Ellipsis + ' 1.0 2.0') -HasSource $false
        $row.Truncated | Should -BeTrue
        $row.Skip | Should -BeFalse
    }
}

Describe 'Comparing versions' {
    It 'orders versions like the server' {
        $path = Join-Path $script:Repo 'tests\fixtures\winget_versions.json'
        $cases = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
        $wrong = @()
        foreach ($case in $cases) {
            $a = [string]$case[0]
            $b = [string]$case[1]
            $expected = [int]$case[2]
            $forward = Compare-WingetVersion -A $a -B $b
            $backward = Compare-WingetVersion -A $b -B $a
            if ($forward -ne $expected) { $wrong += ('"{0}" vs "{1}": {2}, expected {3}' -f $a, $b, $forward, $expected) }
            if ($backward -ne -$expected) { $wrong += ('"{0}" vs "{1}": {2}, expected {3}' -f $b, $a, $backward, -$expected) }
        }
        @($cases).Count | Should -BeGreaterThan 20
        $wrong -join "`n" | Should -BeNullOrEmpty
    }

    It 'returns integers' {
        Compare-WingetVersion -A '1.2' -B '1.10' | Should -BeOfType [int]
    }
}

Describe 'Finding winget' {
    BeforeEach {
        $script:Saved = @{
            Path        = $env:PATH
            Local       = $env:LOCALAPPDATA
            W6432       = $env:ProgramW6432
            Program     = $env:ProgramFiles
            Arch        = $env:PROCESSOR_ARCHITECTURE
            ArchW6432   = $env:PROCESSOR_ARCHITEW6432
        }
    }

    AfterEach {
        $env:PATH = $script:Saved.Path
        $env:LOCALAPPDATA = $script:Saved.Local
        $env:ProgramW6432 = $script:Saved.W6432
        $env:ProgramFiles = $script:Saved.Program
        $env:PROCESSOR_ARCHITECTURE = $script:Saved.Arch
        $env:PROCESSOR_ARCHITEW6432 = $script:Saved.ArchW6432
    }

    It 'finds the highest winget for this architecture and refuses a junction' {
        $root = Join-Path $TestDrive 'WindowsApps'
        $v19 = Get-AppInstallerFolder -Version '1.9.25200.0' -Arch 'x64'
        $v21 = Get-AppInstallerFolder -Version '1.21.3482.0' -Arch 'x64'
        $v22 = Get-AppInstallerFolder -Version '1.22.10582.0' -Arch 'x64'
        $arm = Get-AppInstallerFolder -Version '1.23.1911.0' -Arch 'arm64'
        New-WindowsApps -Root $root -Folders @($v19, $v21, $v22, $arm, 'Microsoft.DesktopAppInstaller_1.24.0.0_neutral_~_8wekyb3d8bbwe', 'Microsoft.DesktopAppInstaller_8wekyb3d8bbwe')
        # 1.22 beats 1.9: versions, not text.
        Find-Winget -Scope machine -Root $root -Architecture 'x64' | Should -Be (Join-Path (Join-Path $root $v22) 'winget.exe')
        Find-Winget -Scope machine -Root $root -Architecture 'arm64' | Should -Be (Join-Path (Join-Path $root $arm) 'winget.exe')
        Find-Winget -Scope machine -Root $root -Architecture 'x86' | Should -BeNullOrEmpty

        # The highest folder becomes a junction to a folder a user could fill: the next one.
        $elsewhere = Join-Path $TestDrive 'elsewhere'
        New-Item -ItemType Directory -Path $elsewhere -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $elsewhere 'winget.exe') -Value 'fake'
        Remove-Item -LiteralPath (Join-Path $root $v22) -Recurse -Force
        $junction = Join-Path $root $v22
        New-Item -ItemType Junction -Path $junction -Target $elsewhere | Out-Null
        try {
            Test-Path -LiteralPath (Join-Path $junction 'winget.exe') | Should -BeTrue
            Find-Winget -Scope machine -Root $root -Architecture 'x64' | Should -Be (Join-Path (Join-Path $root $v21) 'winget.exe')
        }
        finally { [System.IO.Directory]::Delete($junction, $false) }
    }

    It 'skips a folder without winget.exe and a folder it cannot read' {
        $root = Join-Path $TestDrive 'NoExe'
        $v21 = Get-AppInstallerFolder -Version '1.21.3482.0' -Arch 'x64'
        $v22 = Get-AppInstallerFolder -Version '1.22.10582.0' -Arch 'x64'
        New-WindowsApps -Root $root -Folders @($v21, $v22) -WithoutExe @($v22)
        Find-Winget -Scope machine -Root $root -Architecture 'x64' | Should -Be (Join-Path (Join-Path $root $v21) 'winget.exe')
        Find-Winget -Scope machine -Root (Join-Path $TestDrive 'missing') -Architecture 'x64' | Should -BeNullOrEmpty
        Find-Winget -Scope machine -Root $root -Architecture $null | Should -BeNullOrEmpty
    }

    It 'refuses a winget.exe that is a link' {
        $root = Join-Path $TestDrive 'FileLink'
        $v21 = Get-AppInstallerFolder -Version '1.21.3482.0' -Arch 'x64'
        $v22 = Get-AppInstallerFolder -Version '1.22.10582.0' -Arch 'x64'
        New-WindowsApps -Root $root -Folders @($v21, $v22) -WithoutExe @($v22)
        $target = Join-Path $TestDrive 'target.exe'
        Set-Content -LiteralPath $target -Value 'fake'
        try {
            New-Item -ItemType SymbolicLink -Path (Join-Path (Join-Path $root $v22) 'winget.exe') -Target $target -ErrorAction Stop | Out-Null
        }
        catch {
            Set-ItResult -Skipped -Because 'creating a symbolic link needs administrator rights here'
            return
        }
        Find-Winget -Scope machine -Root $root -Architecture 'x64' | Should -Be (Join-Path (Join-Path $root $v21) 'winget.exe')
    }

    It 'looks in Program Files by default, the 64-bit one first' {
        $folder = Get-AppInstallerFolder -Version '1.22.10582.0' -Arch 'x64'
        $native = Join-Path $TestDrive 'Program Files'
        $x86 = Join-Path $TestDrive 'Program Files (x86)'
        New-WindowsApps -Root (Join-Path $native 'WindowsApps') -Folders @($folder)
        New-WindowsApps -Root (Join-Path $x86 'WindowsApps') -Folders @($folder)
        $env:ProgramW6432 = $native
        $env:ProgramFiles = $x86
        Find-Winget -Scope machine -Architecture 'x64' | Should -Be (Join-Path (Join-Path (Join-Path $native 'WindowsApps') $folder) 'winget.exe')
        $env:ProgramW6432 = $null
        Find-Winget -Scope machine -Architecture 'x64' | Should -Be (Join-Path (Join-Path (Join-Path $x86 'WindowsApps') $folder) 'winget.exe')
    }

    It 'never looks in PATH as SYSTEM' {
        $root = Join-Path $TestDrive 'Empty'
        New-Item -ItemType Directory -Path $root -Force | Out-Null
        $planted = Join-Path $TestDrive 'planted'
        New-Item -ItemType Directory -Path $planted -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $planted 'winget.exe') -Value 'fake'
        $env:PATH = $planted + ';' + $env:PATH
        $local = Join-Path $TestDrive 'Local'
        New-Item -ItemType Directory -Path (Join-Path $local 'Microsoft\WindowsApps') -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $local 'Microsoft\WindowsApps\winget.exe') -Value 'fake'
        $env:LOCALAPPDATA = $local
        Find-Winget -Scope machine -Root $root -Architecture 'x64' | Should -BeNullOrEmpty
        # The default root too: an empty WindowsApps, and PATH is still not looked at.
        $programFiles = Join-Path $TestDrive 'EmptyProgramFiles'
        New-Item -ItemType Directory -Path (Join-Path $programFiles 'WindowsApps') -Force | Out-Null
        $env:ProgramW6432 = $programFiles
        Find-Winget -Scope machine -Architecture 'x64' | Should -BeNullOrEmpty
    }

    It 'takes the user winget from the local app data' {
        $local = Join-Path $TestDrive 'UserLocal'
        $exe = Join-Path $local 'Microsoft\WindowsApps\winget.exe'
        New-Item -ItemType Directory -Path (Split-Path -Parent $exe) -Force | Out-Null
        $env:LOCALAPPDATA = $local
        Find-Winget -Scope user | Should -BeNullOrEmpty
        Set-Content -LiteralPath $exe -Value 'fake'
        Find-Winget -Scope user | Should -Be $exe
        $env:LOCALAPPDATA = $null
        Find-Winget -Scope user | Should -BeNullOrEmpty
    }

    It 'names the architecture of Windows, not of the process' {
        $env:PROCESSOR_ARCHITEW6432 = 'AMD64'
        $env:PROCESSOR_ARCHITECTURE = 'x86'
        Get-WingetArchitecture | Should -Be 'x64'
        $env:PROCESSOR_ARCHITEW6432 = 'ARM64'
        Get-WingetArchitecture | Should -Be 'arm64'
        $env:PROCESSOR_ARCHITEW6432 = $null
        Get-WingetArchitecture | Should -Be 'x86'
        $env:PROCESSOR_ARCHITECTURE = 'AMD64'
        Get-WingetArchitecture | Should -Be 'x64'
        $env:PROCESSOR_ARCHITECTURE = 'IA64'
        Get-WingetArchitecture | Should -BeNullOrEmpty
    }
}

Describe 'Running winget' {
    BeforeAll {
        $script:FakeFolder = Join-Path $script:Work 'fake'
        $script:Fake = New-WingetFake -Folder $script:FakeFolder
    }

    It 'quotes the arguments for the command line' {
        Join-WingetArgument -Arguments @('upgrade', '--id', 'Notepad++.Notepad++') | Should -Be 'upgrade --id Notepad++.Notepad++'
        Join-WingetArgument -Arguments @('a b', 'say "hi"', 'C:\my dir\', 'C:\dir\', '') | Should -Be '"a b" "say \"hi\"" "C:\my dir\\" C:\dir\ ""'
        Join-WingetArgument -Arguments @('x\\"y z') | Should -Be '"x\\\\\"y z"'
    }

    It 'returns the exit code and the lines, read as UTF-8' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-fr.txt') -ExitCode -1978335231
        $result = Invoke-Winget -Path $script:Fake -Arguments @('upgrade', '--source', 'winget', 'a b', 'say "hi"') -TimeoutSeconds 30
        $result.TimedOut | Should -BeFalse
        $result.ExitCode | Should -Be -1978335231
        $footer = '2 mises ' + [char]0x00E0 + ' niveau disponibles.'
        @($result.Lines) -contains $footer | Should -BeTrue
        # Lone carriage returns of the spinner stay in the line, for ConvertTo-CleanLine.
        $result.Lines[0] | Should -Match "`r"
        @(ConvertFrom-WingetOutput -Lines $result.Lines).Count | Should -Be 2
        [System.IO.File]::ReadAllText((Join-Path $script:FakeFolder 'arguments.txt')) | Should -Be 'upgrade --source winget a b say "hi"'
    }

    It 'returns no line when winget prints nothing' {
        Set-WingetFake -Folder $script:FakeFolder
        $result = Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -TimeoutSeconds 30
        $result.ExitCode | Should -Be 0
        @($result.Lines).Count | Should -Be 0
    }

    It 'stops a run past its time-out' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-en.txt') -Sleep 60
        $clock = [System.Diagnostics.Stopwatch]::StartNew()
        $result = Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -TimeoutSeconds 2
        $clock.Stop()
        $result.TimedOut | Should -BeTrue
        $result.ExitCode | Should -BeNullOrEmpty
        $clock.Elapsed.TotalSeconds | Should -BeLessThan 7
        # The process is gone: its folder can be written again.
        { Set-WingetFake -Folder $script:FakeFolder } | Should -Not -Throw
        @(Get-Process -Name 'winget' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $script:Fake }).Count | Should -Be 0
    }

    It 'throws when winget cannot be started' {
        { Invoke-Winget -Path (Join-Path $script:Work 'missing\winget.exe') -Arguments @('upgrade') -TimeoutSeconds 5 } | Should -Throw
    }
}

Describe 'Winget-Common quality' {
    It 'passes analysis' {
        $path = Join-Path $script:Repo 'src\iafd\scripts\winget\Winget-Common.ps1'
        $problems = @(Invoke-ScriptAnalyzer -Path $path -Severity Error)
        ($problems | ForEach-Object { "$($_.Line): $($_.RuleName) $($_.Message)" }) -join "`n" | Should -BeNullOrEmpty
    }

    It 'only defines functions, in ASCII' {
        $path = Join-Path $script:Repo 'src\iafd\scripts\winget\Winget-Common.ps1'
        $bytes = [System.IO.File]::ReadAllBytes($path)
        @($bytes | Where-Object { $_ -gt 0x7E -or ($_ -lt 0x20 -and $_ -ne 9 -and $_ -ne 10 -and $_ -ne 13) }).Count | Should -Be 0
        $tokens = $null
        $errors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
        @($errors).Count | Should -Be 0
        $ast.ParamBlock | Should -BeNullOrEmpty
        $others = @($ast.EndBlock.Statements | Where-Object { $_ -isnot [System.Management.Automation.Language.FunctionDefinitionAst] })
        $others.Count | Should -Be 0
    }
}
