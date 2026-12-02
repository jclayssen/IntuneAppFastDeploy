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
    $script:Work = Get-LongPath -Path $script:Work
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

    function Get-VCLibsFolder {
        param([string]$Version, [string]$Arch)
        return ('Microsoft.VCLibs.140.00.UWPDesktop_' + $Version + '_' + $Arch + '__8wekyb3d8bbwe')
    }

    # A fake VCLibs package folder (with its vcruntime140.dll) under Root; returns its path.
    function New-VCLibs {
        param([string]$Root, [string]$Version = '14.0.33519.0', [string]$Arch = (Get-WingetArchitecture))
        $folder = Join-Path $Root (Get-VCLibsFolder -Version $Version -Arch $Arch)
        New-Item -ItemType Directory -Path $folder -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $folder 'vcruntime140.dll') -Value 'fake'
        return $folder
    }

    # What the fake winget saw on its last run: its PATH, its current folder, TEMP, TMP
    # and the access rules of the TEMP folder (SDDL).
    function Read-FakeEnvironment {
        param([string]$Folder)
        $parts = [System.IO.File]::ReadAllText((Join-Path $Folder 'env.txt')).Split([char]10)
        return [pscustomobject]@{ Path = $parts[0]; Directory = $parts[1]; Temp = $parts[2]; Tmp = $parts[3]; Access = $parts[4] }
    }

    # A line laid out like winget's tables: each cell but the last padded to its width.
    function Format-Line {
        param([int[]]$Widths, [string[]]$Cells)
        $text = ''
        for ($i = 0; $i -lt $Cells.Count - 1; $i++) { $text += $Cells[$i].PadRight($Widths[$i]) }
        return ($text + $Cells[$Cells.Count - 1])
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
                'Python.Python.3.13|3.13.0|3.13.1-rc.1|Python 3.13.0 (64-bit)|skip=False|cut=False',
                # A version holding a space, kept whole by the column positions of the header.
                'Zoom.Zoom|5.17.11 (34827)|6.3.0|Zoom Workplace|skip=False|cut=False'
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
        Resolve-TruncatedId -Prefix 'Git' -Export ([pscustomobject]@{ WinGetVersion = '1.29.380' }) | Should -BeNullOrEmpty
    }

    It 'counts an Id listed twice in the export as one match' {
        # Also a source without packages and an empty package entry, which are passed over.
        $export = '{"Sources":[{"Packages":[{"PackageIdentifier":"Contoso.App"}]},{"SourceDetails":{}},{"Packages":[null,{"PackageIdentifier":"contoso.app"},{"PackageIdentifier":"Other.App"}]}]}' | ConvertFrom-Json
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

    It 'refuses an Id that starts with a dash, which winget would read as an option, like the server' {
        Test-WingetId -Id 'Git.Git' | Should -BeTrue
        Test-WingetId -Id '-x.y' | Should -BeFalse
        Test-WingetId -Id '--override.Git' | Should -BeFalse
        Test-WingetId -Id ('-Contos' + $script:Ellipsis) | Should -BeFalse
    }

    It 'accepts a cut Id even before its first dot' {
        $row = ConvertFrom-UpgradeRow -Line ('App Contos' + $script:Ellipsis + ' 1.0 2.0') -HasSource $false
        $row.Truncated | Should -BeTrue
        $row.Skip | Should -BeFalse
    }
}

Describe 'Reading by column positions' {
    BeforeAll {
        # Name, Id, Version, Available: columns start at 0, 16, 27 and 44.
        $script:Widths = @(16, 11, 17)
        $script:Header = Format-Line -Widths $script:Widths -Cells @('Name', 'Id', 'Version', 'Available')
        $script:Dashes = '-' * 53
        $script:Git = Format-Line -Widths $script:Widths -Cells @('Git', 'Git.Git', '2.45.2', '2.47.1')
        $script:GitRow = 'Git.Git|2.45.2|2.47.1|Git|skip=False|cut=False'
        $script:Columns = @(0, 16, 27, 44)
    }

    It 'keeps a version holding a space whole' {
        $zoom = Format-Line -Widths $script:Widths -Cells @('Zoom Workplace', 'Zoom.Zoom', '5.17.11 (34827)', '6.3.0')
        $zoom | Should -Be 'Zoom Workplace  Zoom.Zoom  5.17.11 (34827)  6.3.0'
        $beta = Format-Line -Widths $script:Widths -Cells @('Beta App', 'Contoso.B', '1.0 beta', '2.0')
        $lines = @($script:Header, $script:Dashes, $zoom, $beta, $script:Git, '3 upgrades available.')
        Format-Table -Rows @(ConvertFrom-WingetOutput -Lines $lines) | Should -Be (@(
                'Zoom.Zoom|5.17.11 (34827)|6.3.0|Zoom Workplace|skip=False|cut=False',
                'Contoso.B|1.0 beta|2.0|Beta App|skip=False|cut=False',
                $script:GitRow
            ) -join "`n")
    }

    It 'marks such a row Skip when it can only be read as words, and goes on' {
        # Read from the right, the first word of the version lands in the place of the Id.
        $zoom = ConvertFrom-UpgradeRow -Line 'Zoom Workplace  Zoom.Zoom  5.17.11 (34827)  6.3.0' -HasSource $false
        $zoom.Id | Should -Be '5.17.11'
        $zoom.Skip | Should -BeTrue
        $beta = ConvertFrom-UpgradeRow -Line 'Beta App  Contoso.B  1.0 beta  2.0' -HasSource $false
        $beta.Skip | Should -BeTrue
        (ConvertFrom-UpgradeRow -Line 'App Contoso.A latest 2.0' -HasSource $false).Skip | Should -BeTrue
        (ConvertFrom-UpgradeRow -Line 'App Contoso.A 1.0 latest' -HasSource $false).Skip | Should -BeTrue
    }

    It 'reads a row with wide characters as words, and the next row still' {
        $wide = [string][char]0x5FAE + [char]0x4FE1 + ' WeChat'
        $widths = @(16, 15, 13)
        $lines = @(
            (Format-Line -Widths $widths -Cells @('Name', 'Id', 'Version', 'Available')),
            ('-' * 50),
            (Format-Line -Widths $widths -Cells @($wide, 'Tencent.WeChat', '3.9.12 (51)', '4.0.0')),
            (Format-Line -Widths $widths -Cells @('Git', 'Git.Git', '2.45.2', '2.47.1')))
        $rows = @(ConvertFrom-WingetOutput -Lines $lines)
        $rows.Count | Should -Be 2
        $rows[0].Skip | Should -BeTrue
        Format-Row -Row $rows[1] | Should -Be $script:GitRow
    }

    It 'reads words when the header does not give four or five columns' {
        # "Package name" and "Installed version": six starts, so no positions.
        $widths = @(16, 11, 19)
        $zoom = Format-Line -Widths $widths -Cells @('Zoom Workplace', 'Zoom.Zoom', '5.17.11 (34827)', '6.3.0')
        $lines = @(
            (Format-Line -Widths $widths -Cells @('Package name', 'Id', 'Installed version', 'Available')),
            ('-' * 55), $zoom, $script:Git)
        $rows = @(ConvertFrom-WingetOutput -Lines $lines)
        $rows.Count | Should -Be 2
        $rows[0].Skip | Should -BeTrue
        Format-Row -Row $rows[1] | Should -Be $script:GitRow
    }

    It 'does not use positions the rows contradict' {
        # A header of four columns over rows that end with a source: Available is not "2.0 winget".
        $widths = @(8, 11, 9)
        $lines = @(
            (Format-Line -Widths $widths -Cells @('Name', 'Id', 'Version', 'Available')),
            ('-' * 40),
            (Format-Line -Widths $widths -Cells @('App', 'Contoso.A', '1.0', '2.0 winget')))
        Format-Table -Rows @(ConvertFrom-WingetOutput -Lines $lines) | Should -Be 'Contoso.A|1.0|2.0|App|skip=False|cut=False'
    }

    It 'finds the columns of a header' {
        (Get-WingetColumn -Header $script:Header) -join ',' | Should -Be '0,16,27,44'
        (Get-WingetColumn -Header ($script:Header + '  Source')) -join ',' | Should -Be '0,16,27,44,55'
        Get-WingetColumn -Header (' ' + $script:Header) | Should -BeNullOrEmpty
        Get-WingetColumn -Header 'Name  Id  Version' | Should -BeNullOrEmpty
        Get-WingetColumn -Header 'Name  Id  Version  Available  Source  More' | Should -BeNullOrEmpty
        Get-WingetColumn -Header ('Name  Id  Version  Available  ' + [char]0x6E90) | Should -BeNullOrEmpty
        Get-WingetColumn -Header '' | Should -BeNullOrEmpty
    }

    It 'tells wide characters from narrow ones' {
        Test-WingetWide -Text ('Lecteur multim' + [char]0x00E9 + 'dia VLC') | Should -BeFalse
        Test-WingetWide -Text ('Microsoft.VCRedist.2015+.x' + $script:Ellipsis) | Should -BeFalse
        Test-WingetWide -Text ([string][char]0x5FAE) | Should -BeTrue
        Test-WingetWide -Text ([string][char]0xAC00) | Should -BeTrue
        Test-WingetWide -Text ([string][char]0xD83D + [char]0xDE00) | Should -BeTrue
        Test-WingetWide -Text '' | Should -BeFalse
    }

    It 'reads words for a row that does not fit the columns' {
        $fits = Format-Line -Widths $script:Widths -Cells @('Beta App', 'Contoso.B', '1.0 beta', '2.0')
        (ConvertFrom-UpgradeRow -Line $fits -HasSource $false -Columns $script:Columns).Installed | Should -Be '1.0 beta'
        $misfits = @(
            # The Id one column late, the name running into the Id column.
            (Format-Line -Widths @(17, 10, 17) -Cells @('Beta App', 'Contoso.B', '1.0 beta', '2.0')),
            (Format-Line -Widths $script:Widths -Cells @('Beta Application', 'Contoso.B', '1.0 beta', '2.0')),
            # An Id that is not one, a version without a digit.
            (Format-Line -Widths $script:Widths -Cells @('Beta App', 'Contoso..B', '1.0 beta', '2.0')),
            (Format-Line -Widths $script:Widths -Cells @('Beta App', 'Contoso.B', 'latest', '2.0')),
            # No Available column at all.
            (Format-Line -Widths $script:Widths -Cells @('Beta App', 'Contoso.B', '1.0 beta')))
        foreach ($line in $misfits) {
            $row = ConvertFrom-UpgradeRow -Line $line -HasSource $false -Columns $script:Columns
            $row | Should -Not -BeNullOrEmpty -Because $line
            $row.Skip | Should -BeTrue -Because $line
        }
        # Three positions are not a table: words.
        (ConvertFrom-UpgradeRow -Line $fits -HasSource $false -Columns @(0, 16, 27)).Skip | Should -BeTrue
    }

    It 'refuses a source other than winget by position too' {
        $columns = @(0, 16, 27, 44, 52)
        $winget = Format-Line -Widths @(16, 11, 17, 8) -Cells @('Beta App', 'Contoso.B', '1.0 beta', '2.0', 'winget')
        $store = Format-Line -Widths @(16, 11, 17, 8) -Cells @('Beta App', 'Contoso.B', '1.0 beta', '2.0', 'msstore')
        (ConvertFrom-UpgradeRow -Line $winget -HasSource $true -Columns $columns).Installed | Should -Be '1.0 beta'
        ConvertFrom-UpgradeRow -Line $store -HasSource $true -Columns $columns | Should -BeNullOrEmpty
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
        $env:ProgramFiles = $null
        Find-Winget -Scope machine -Architecture 'x64' | Should -BeNullOrEmpty
    }

    It 'passes over a folder whose version is not one' {
        $root = Join-Path $TestDrive 'BadVersion'
        $v21 = Get-AppInstallerFolder -Version '1.21.3482.0' -Arch 'x64'
        # A part past 2^31 - 1 is not a [version]: that folder is left out, not taken as the highest.
        $huge = Get-AppInstallerFolder -Version '1.99999999999.0.0' -Arch 'x64'
        New-WindowsApps -Root $root -Folders @($v21, $huge)
        Find-Winget -Scope machine -Root $root -Architecture 'x64' | Should -Be (Join-Path (Join-Path $root $v21) 'winget.exe')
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

    It 'finds the VCLibs framework like winget: highest version, this architecture, no link' {
        $root = Join-Path $TestDrive 'VCLibs'
        $old = New-VCLibs -Root $root -Version '14.0.30704.0' -Arch 'x64'
        $current = New-VCLibs -Root $root -Version '14.0.33519.0' -Arch 'x64'
        $x86 = New-VCLibs -Root $root -Version '14.0.33728.0' -Arch 'x86'
        # A higher version without the DLL, and the other VCLibs package (not UWPDesktop).
        New-Item -ItemType Directory -Path (Join-Path $root (Get-VCLibsFolder -Version '14.0.40000.0' -Arch 'x64')) -Force | Out-Null
        $other = Join-Path $root 'Microsoft.VCLibs.140.00_14.0.50000.0_x64__8wekyb3d8bbwe'
        New-Item -ItemType Directory -Path $other -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $other 'vcruntime140.dll') -Value 'fake'
        Find-WingetVCLibs -Root $root -Architecture 'x64' | Should -Be $current
        Find-WingetVCLibs -Root $root -Architecture 'x86' | Should -Be $x86
        Find-WingetVCLibs -Root $root -Architecture 'arm64' | Should -BeNullOrEmpty
        Find-WingetVCLibs -Root $root -Architecture $null | Should -BeNullOrEmpty
        Find-WingetVCLibs -Root (Join-Path $TestDrive 'missing') -Architecture 'x64' | Should -BeNullOrEmpty

        # The highest folder becomes a junction to a folder a user could fill: the next one.
        $elsewhere = Join-Path $TestDrive 'elsewhere-vclibs'
        New-Item -ItemType Directory -Path $elsewhere -Force | Out-Null
        Set-Content -LiteralPath (Join-Path $elsewhere 'vcruntime140.dll') -Value 'fake'
        Remove-Item -LiteralPath $current -Recurse -Force
        New-Item -ItemType Junction -Path $current -Target $elsewhere | Out-Null
        try { Find-WingetVCLibs -Root $root -Architecture 'x64' | Should -Be $old }
        finally { [System.IO.Directory]::Delete($current, $false) }
    }

    It 'builds the PATH of winget as SYSTEM from fixed folders, never the PATH inherited' {
        $root = Join-Path $TestDrive 'SearchPath'
        $vclibs = New-VCLibs -Root $root -Arch 'x64'
        $env:PATH = (Join-Path $TestDrive 'planted') + ';' + $env:PATH
        $winget = 'C:\Program Files\WindowsApps\' + (Get-AppInstallerFolder -Version '1.29.380.0' -Arch 'x64') + '\winget.exe'
        $windows = [Environment]::GetFolderPath('Windows')
        $tail = @((Split-Path -Parent $winget), (Join-Path $windows 'System32'), $windows)
        Get-WingetSearchPath -WingetPath $winget -Root $root -Architecture 'x64' | Should -Be ((@($vclibs) + $tail) -join ';')
        # Without VCLibs, the same folders without it.
        Get-WingetSearchPath -WingetPath $winget -Root (Join-Path $TestDrive 'missing') -Architecture 'x64' | Should -Be ($tail -join ';')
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

        # The child copy the fake started (child.pid), if it still runs: only a process
        # that is this fake, so a process id used again by Windows is never touched.
        function Get-FakeChild {
            $pidFile = Join-Path $script:FakeFolder 'child.pid'
            if (-not (Test-Path -LiteralPath $pidFile)) { return }
            $id = [int](Get-Content -LiteralPath $pidFile)
            Get-Process -Id $id -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $script:Fake }
        }
    }

    It 'quotes the arguments for the command line' {
        Join-WingetArgument -Arguments @('upgrade', '--id', 'Notepad++.Notepad++') | Should -Be 'upgrade --id Notepad++.Notepad++'
        Join-WingetArgument -Arguments @('a b', 'say "hi"', 'C:\my dir\', 'C:\dir\', '') | Should -Be '"a b" "say \"hi\"" "C:\my dir\\" C:\dir\ ""'
        Join-WingetArgument -Arguments @('x\\"y z') | Should -Be '"x\\\\\"y z"'
    }

    It 'returns the exit code and the lines, read as UTF-8' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-fr.txt') -ExitCode -1978335231
        $sent = @('upgrade', '--source', 'winget', 'a b', '', 'say "hi"', 'C:\my dir\')
        $result = Invoke-Winget -Path $script:Fake -Arguments $sent -Scope user -TimeoutSeconds 30
        $result.TimedOut | Should -BeFalse
        $result.ExitCode | Should -Be -1978335231
        $footer = '2 mises ' + [char]0x00E0 + ' niveau disponibles.'
        @($result.Lines) -contains $footer | Should -BeTrue
        # Lone carriage returns of the spinner stay in the line, for ConvertTo-CleanLine.
        $result.Lines[0] | Should -Match "`r"
        @(ConvertFrom-WingetOutput -Lines $result.Lines).Count | Should -Be 2
        # One argument per line: each one arrived whole, the empty one included.
        $received = @([System.IO.File]::ReadAllLines((Join-Path $script:FakeFolder 'arguments.txt')))
        $received.Count | Should -Be $sent.Count
        $received -join '|' | Should -Be ($sent -join '|')
    }

    It 'stops waiting for a child left running a few seconds after winget ended, keeping what was printed' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-en.txt') -ExitCode 3 -Child 30
        $clock = [System.Diagnostics.Stopwatch]::StartNew()
        try {
            $result = Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -Scope user -TimeoutSeconds 60
            $clock.Stop()
            $result.TimedOut | Should -BeFalse
            $result.ExitCode | Should -Be 3
            ($result.Lines -join "`n") | Should -Be ((Read-Fixture -Name 'upgrade-en.txt') -join "`n")
            $clock.Elapsed.TotalSeconds | Should -BeGreaterThan 4.5
            $clock.Elapsed.TotalSeconds | Should -BeLessThan 15
        }
        finally {
            Get-FakeChild | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 300
        }
    }

    It 'keeps the output printed before the wait gave up' {
        # winget printed, then hung with a child holding its output; only winget itself is
        # ended (what the Kill fallback of Stop-WingetTree does), so the output never ends.
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-en.txt') -OutputFirst -Sleep 30 -Child 30
        Mock Stop-WingetTree { [System.Diagnostics.Process]::GetProcessById($ProcessId).Kill() }
        try {
            $result = Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -Scope user -TimeoutSeconds 1
            $result.TimedOut | Should -BeTrue
            Should -Invoke Stop-WingetTree -Times 1 -Exactly
            Get-FakeChild | Should -Not -BeNullOrEmpty
            ($result.Lines -join "`n") | Should -Be ((Read-Fixture -Name 'upgrade-en.txt') -join "`n")
        }
        finally {
            Get-FakeChild | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 300
        }
    }

    It 'returns no line when winget prints nothing' {
        Set-WingetFake -Folder $script:FakeFolder
        $result = Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -Scope user -TimeoutSeconds 30
        $result.ExitCode | Should -Be 0
        @($result.Lines).Count | Should -Be 0
    }

    It 'stops a run past its time-out, with the processes it started' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-en.txt') -Sleep 60 -Child 60
        $clock = [System.Diagnostics.Stopwatch]::StartNew()
        $result = Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -Scope machine -TimeoutSeconds 2
        $clock.Stop()
        $result.TimedOut | Should -BeTrue
        $result.ExitCode | Should -BeNullOrEmpty
        $clock.Elapsed.TotalSeconds | Should -BeLessThan 7
        # The child winget started is ended too (taskkill /T), not only winget itself.
        $pidFile = Join-Path $script:FakeFolder 'child.pid'
        Test-Path -LiteralPath $pidFile | Should -BeTrue
        $alive = Get-FakeChild
        if ($alive) { $alive | Stop-Process -Force -ErrorAction SilentlyContinue }
        $alive | Should -BeNullOrEmpty
        # The processes are gone: their folder can be written again.
        { Set-WingetFake -Folder $script:FakeFolder } | Should -Not -Throw
        @(Get-Process -Name 'winget' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $script:Fake }).Count | Should -Be 0
    }

    It 'throws when winget cannot be started' {
        { Invoke-Winget -Path (Join-Path $script:Work 'missing\winget.exe') -Arguments @('upgrade') -Scope machine -TimeoutSeconds 5 } | Should -Throw
        { Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -Scope 'all' -TimeoutSeconds 5 } | Should -Throw
    }

    It 'starts winget as SYSTEM in its own folder, with a PATH only administrators can write to' {
        $saved = @{ Path = $env:PATH; W6432 = $env:ProgramW6432 }
        try {
            $programFiles = Join-Path $script:Work 'ProgramFilesVCLibs'
            $vclibs = New-VCLibs -Root (Join-Path $programFiles 'WindowsApps')
            $env:ProgramW6432 = $programFiles
            # A folder a user could write to, in the PATH the script inherits.
            $planted = Join-Path $script:Work 'planted'
            New-Item -ItemType Directory -Path $planted -Force | Out-Null
            $env:PATH = $planted + ';' + $env:PATH
            $windows = [Environment]::GetFolderPath('Windows')
            $tail = @($script:FakeFolder, (Join-Path $windows 'System32'), $windows)
            Set-WingetFake -Folder $script:FakeFolder
            $result = Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -Scope machine -TimeoutSeconds 30
            $result.ExitCode | Should -Be 0
            $seen = Read-FakeEnvironment -Folder $script:FakeFolder
            $seen.Path | Should -Be ((@($vclibs) + $tail) -join ';')
            $seen.Directory | Should -Be $script:FakeFolder
            # Without VCLibs, still the same fixed folders: never the PATH inherited.
            Remove-Item -LiteralPath $vclibs -Recurse -Force
            $null = Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -Scope machine -TimeoutSeconds 30
            (Read-FakeEnvironment -Folder $script:FakeFolder).Path | Should -Be ($tail -join ';')
        }
        finally {
            $env:PATH = $saved.Path
            $env:ProgramW6432 = $saved.W6432
        }
    }

    It 'uses the restricted PATH when running as SYSTEM even for user scope' {
        Mock Test-RunningAsSystem { $true }
        Set-WingetFake -Folder $script:FakeFolder
        $null = Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -Scope user -TimeoutSeconds 30
        $seen = Read-FakeEnvironment -Folder $script:FakeFolder
        $seen.Path | Should -Be (Get-WingetSearchPath -WingetPath $script:Fake)
        $seen.Directory | Should -Be $script:FakeFolder
    }

    It 'gives winget as SYSTEM a temp folder of its own, that standard accounts cannot open, removed afterwards' {
        # SYSTEM's TEMP is C:\Windows\Temp, where a standard account could reach the
        # installers winget downloads there before it starts them.
        Mock Test-RunningAsSystem { $true }
        Set-WingetFake -Folder $script:FakeFolder
        $null = Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -Scope user -TimeoutSeconds 30
        $seen = Read-FakeEnvironment -Folder $script:FakeFolder
        $seen.Tmp | Should -Be $seen.Temp
        Split-Path -Leaf $seen.Temp | Should -Match '^iafd-winget-temp-[0-9a-f]{32}$'
        # Protected from inheritance; nothing for Users, Authenticated Users or Everyone.
        $seen.Access | Should -Match '^D:P'
        $seen.Access | Should -Not -Match ';(BU|AU|WD|IU)\)'
        Test-Path -LiteralPath $seen.Temp | Should -BeFalse
    }

    It 'makes a new folder only SYSTEM, the administrators and this account can open' {
        $folder = New-PrivateFolder -Prefix 'iafd-test-'
        try {
            $acl = Get-Acl -LiteralPath $folder
            $acl.AreAccessRulesProtected | Should -BeTrue
            $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
            $sids = @($acl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]) | ForEach-Object { $_.IdentityReference.Value })
            @($sids | Sort-Object -Unique) | Should -Be @(@('S-1-5-18', 'S-1-5-32-544', $me) | Sort-Object -Unique)
        }
        finally { Remove-Item -LiteralPath $folder -Recurse -Force -ErrorAction SilentlyContinue }
    }

    It 'tells whether it runs as SYSTEM' {
        $expected = [Security.Principal.WindowsIdentity]::GetCurrent().IsSystem
        Test-RunningAsSystem | Should -BeExactly $expected
    }

    It 'starts winget for the user in System32, with the PATH inherited' {
        Set-WingetFake -Folder $script:FakeFolder
        $null = Invoke-Winget -Path $script:Fake -Arguments @('upgrade') -Scope user -TimeoutSeconds 30
        $seen = Read-FakeEnvironment -Folder $script:FakeFolder
        $seen.Path | Should -Be $env:PATH
        $seen.Directory | Should -Be (Join-Path ([Environment]::GetFolderPath('Windows')) 'System32')
        # The user's own TEMP: the user gains nothing there.
        $seen.Temp | Should -Be $env:TEMP
    }
}

Describe 'Ending a process tree' {
    BeforeAll {
        # A program that runs for a while and starts nothing, to be ended.
        function Start-LongPing {
            $start = New-Object System.Diagnostics.ProcessStartInfo
            $start.FileName = Join-Path ([Environment]::GetFolderPath('Windows')) 'System32\PING.EXE'
            $start.Arguments = '-n 30 127.0.0.1'
            $start.UseShellExecute = $false
            $start.CreateNoWindow = $true
            $start.RedirectStandardOutput = $true
            return [System.Diagnostics.Process]::Start($start)
        }

        # Stop-WingetTree on a long PING, with $env:SystemRoot pointing at Root (so taskkill
        # is Root\System32\taskkill.exe); returns whether PING has ended.
        function Test-StopWithRoot {
            param([string]$Root)
            $ping = Start-LongPing
            $saved = $env:SystemRoot
            try {
                $env:SystemRoot = $Root
                Stop-WingetTree -ProcessId $ping.Id
                $env:SystemRoot = $saved
                $null = $ping.WaitForExit(5000)
                return $ping.HasExited
            }
            finally {
                $env:SystemRoot = $saved
                if (-not $ping.HasExited) { $ping.Kill() }
                $ping.Dispose()
            }
        }

        # A taskkill.exe that ends nothing: the fake winget under that name, which reads its
        # exit code and its wait from the files next to it.
        $script:FakeRoot = Join-Path $script:Work 'FakeRoot'
        $script:FakeSystem32 = Join-Path $script:FakeRoot 'System32'
        $fake = New-WingetFake -Folder $script:FakeSystem32
        Copy-Item -LiteralPath $fake -Destination (Join-Path $script:FakeSystem32 'taskkill.exe') -Force
    }

    It 'falls back to Kill when taskkill cannot start' {
        # A Windows folder without taskkill.exe.
        Test-StopWithRoot -Root (Join-Path $script:Work 'NoWindows') | Should -BeTrue
    }

    It 'falls back to Kill when taskkill fails' {
        Set-WingetFake -Folder $script:FakeSystem32 -ExitCode 1
        Test-StopWithRoot -Root $script:FakeRoot | Should -BeTrue
    }

    It 'falls back to Kill when taskkill does not end in 10 seconds, and ends taskkill' {
        Set-WingetFake -Folder $script:FakeSystem32 -Sleep 11
        $fakeKill = Join-Path $script:FakeSystem32 'taskkill.exe'
        try {
            Test-StopWithRoot -Root $script:FakeRoot | Should -BeTrue
            @(Get-Process -Name 'taskkill' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $fakeKill }).Count | Should -Be 0
        }
        finally {
            Get-Process -Name 'taskkill' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $fakeKill } | Stop-Process -Force -ErrorAction SilentlyContinue
        }
    }

    It 'swallows the error of Kill when taskkill fails and the process cannot be ended' {
        # Process 0 (System Idle Process): taskkill refuses it and so does Kill.
        { Stop-WingetTree -ProcessId 0 } | Should -Not -Throw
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
