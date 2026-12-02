# Runs the winget collector (src/iafd/scripts/detections/Get-WingetUpdates.ps1) on a real Windows.
#
# The script is rendered through the real Python renderer, which pastes the shared winget
# functions in, then either loaded with -Mode Library or run like Intune runs it. winget is
# the fake of WingetFake.ps1 replaying the fixtures (tests/windows/fixtures/winget); what
# the collector prints is also read back by the server's parser (winget.parse_report).
# Needs Pester 6.2 and the project's .venv; no administrator rights.

BeforeAll {
    $script:Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
    $script:Python = Join-Path $script:Repo '.venv\Scripts\python.exe'
    . (Join-Path $PSScriptRoot 'WingetFake.ps1')
    $script:Fixtures = Join-Path $PSScriptRoot 'fixtures\winget'
    $script:Work = Join-Path $env:TEMP ('iafd-collector-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $script:Work -Force | Out-Null
    $script:Work = Get-LongPath -Path $script:Work
    $script:Counter = 0
    $script:Ellipsis = [string][char]0x2026
    $script:EAcute = [string][char]0x00E9
    $script:Utf8 = New-Object System.Text.UTF8Encoding($false)
    # winget's own exit codes, as the int32 a process returns.
    $script:UpdateNotApplicable = -1978335189   # 0x8A15002B
    $script:NoApplicationsFound = -1978335212   # 0x8A150014
    $script:SourceDataMissing = -1978335217     # 0x8A15000F

    function New-Rendered {
        param([string]$Scope)
        $script:Counter++
        $settingsPath = Join-Path $script:Work ("settings-$($script:Counter).json")
        $scriptPath = Join-Path $script:Work ("winget-updates-$($script:Counter).ps1")
        @{ scope = $Scope } | ConvertTo-Json | Set-Content -LiteralPath $settingsPath -Encoding UTF8
        & $script:Python -m iafd.scripttemplates winget_updates $settingsPath $scriptPath
        if ($LASTEXITCODE -ne 0) { throw "rendering failed with exit code $LASTEXITCODE" }
        return $scriptPath
    }

    # What the server makes of a line (winget.parse_report), as an object.
    $script:Reader = Join-Path $script:Work 'read_report.py'
    $reader = @(
        'import dataclasses, json, sys',
        'from iafd import winget',
        # Windows PowerShell may put a byte order mark before what it pipes.
        "text = sys.stdin.buffer.read().decode('utf-8-sig')",
        'print(json.dumps(dataclasses.asdict(winget.parse_report(text))))'
    ) -join "`n"
    [System.IO.File]::WriteAllText($script:Reader, $reader, $script:Utf8)
    function Read-ServerReport {
        param([string]$Line)
        $answer = $Line | & $script:Python $script:Reader
        if ($LASTEXITCODE -ne 0) { throw "the server's parser failed with exit code $LASTEXITCODE" }
        return ($answer | ConvertFrom-Json)
    }

    # The entries the server kept, one per line, to compare a whole list at once.
    function Format-Entry {
        param([object[]]$Updates)
        return (@($Updates | ForEach-Object { '{0}|{1}|{2}|{3}' -f $_.package_id, $_.installed, $_.available, $_.name }) -join "`n")
    }

    function New-Update {
        param([string]$Id, [string]$Installed = '1.0', [string]$Available = '2.0', [string]$Name = '')
        return [pscustomobject]@{ Id = $Id; Installed = $Installed; Available = $Available; Name = $Name }
    }

    # A winget table in a file the fake can replay: header, dashes, rows, footer, laid out
    # like winget's (each column as wide as its longest value plus one space).
    function New-UpgradeOutput {
        param([object[]]$Rows)
        $all = @(, @('Name', 'Id', 'Version', 'Available')) + $Rows
        $widths = @(0, 0, 0)
        foreach ($row in $all) {
            for ($i = 0; $i -lt 3; $i++) { $widths[$i] = [Math]::Max($widths[$i], $row[$i].Length + 1) }
        }
        $lines = @(foreach ($row in $all) {
                $row[0].PadRight($widths[0]) + $row[1].PadRight($widths[1]) + $row[2].PadRight($widths[2]) + $row[3]
            })
        $dashes = '-' * ($widths[0] + $widths[1] + $widths[2] + 10)
        $text = @($lines[0], $dashes) + @($lines | Select-Object -Skip 1) + @(('{0} upgrades available.' -f $Rows.Count))
        return New-TextFile -Text (($text -join "`r`n") + "`r`n")
    }

    function New-TextFile {
        param([string]$Text)
        $script:Counter++
        $path = Join-Path $script:Work ("text-$($script:Counter).txt")
        [System.IO.File]::WriteAllText($path, $Text, $script:Utf8)
        return $path
    }

    function Get-FakeArgument {
        param([string]$Folder = $script:FakeFolder)
        return @([System.IO.File]::ReadAllLines((Join-Path $Folder 'arguments.txt')))
    }

    # Runs a rendered script in a new Windows PowerShell, as Intune does, with some
    # environment variables changed for it (the child inherits them).
    function Invoke-Rendered {
        param([string]$Path, [hashtable]$Environment = @{}, [switch]$From32Bit)
        $saved = @{}
        foreach ($name in $Environment.Keys) {
            $saved[$name] = [Environment]::GetEnvironmentVariable($name)
            [Environment]::SetEnvironmentVariable($name, $Environment[$name])
        }
        try {
            $ErrorActionPreference = 'Continue'
            $shell = 'powershell.exe'
            # The Intune agent is a 32-bit process: this is how it would start the script.
            if ($From32Bit) { $shell = Join-Path $env:SystemRoot 'SysWOW64\WindowsPowerShell\v1.0\powershell.exe' }
            $output = & $shell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $Path 2>&1
            return [pscustomobject]@{ ExitCode = $LASTEXITCODE; Lines = @($output | ForEach-Object { [string]$_ }) }
        }
        finally {
            foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
        }
    }

    $script:MachinePath = New-Rendered -Scope 'machine'
    $script:UserPath = New-Rendered -Scope 'user'
    . $script:MachinePath -Mode Library
    # The real Invoke-Winget under another name: a mock of Invoke-Winget hands it the runs
    # it does not replace (Pester 6 has no fall-through to the mocked command).
    ${function:Invoke-RealWinget} = ${function:Invoke-Winget}
    ${function:New-RealPrivateFolder} = ${function:New-PrivateFolder}

    # winget for the user: the fake as the App Execution Alias of a local app data folder.
    $script:Local = Join-Path $script:Work 'Local'
    $script:FakeFolder = Join-Path $script:Local 'Microsoft\WindowsApps'
    $script:Fake = New-WingetFake -Folder $script:FakeFolder
    # winget for the machine: a copy of the fake as an App Installer package folder.
    $script:ProgramFiles = Join-Path $script:Work 'ProgramFiles'
    $package = 'Microsoft.DesktopAppInstaller_1.29.380.0_' + (Get-WingetArchitecture) + '__8wekyb3d8bbwe'
    $script:MachineFolder = Join-Path $script:ProgramFiles (Join-Path 'WindowsApps' $package)
    New-Item -ItemType Directory -Path $script:MachineFolder -Force | Out-Null
    Copy-Item -LiteralPath $script:Fake -Destination (Join-Path $script:MachineFolder 'winget.exe')
    # The VCLibs framework winget depends on, next to it.
    $vclibs = 'Microsoft.VCLibs.140.00.UWPDesktop_14.0.33519.0_' + (Get-WingetArchitecture) + '__8wekyb3d8bbwe'
    $script:VCLibsFolder = Join-Path $script:ProgramFiles (Join-Path 'WindowsApps' $vclibs)
    New-Item -ItemType Directory -Path $script:VCLibsFolder -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $script:VCLibsFolder 'vcruntime140.dll') -Value 'fake'

    # What the fake winget saw on its last run: its PATH and its current folder.
    function Read-FakeEnvironment {
        param([string]$Folder)
        $parts = [System.IO.File]::ReadAllText((Join-Path $Folder 'env.txt')).Split([char]10)
        return [pscustomobject]@{ Path = $parts[0]; Directory = $parts[1] }
    }
}

AfterAll {
    Remove-Item -LiteralPath $script:Work -Recurse -Force -ErrorAction SilentlyContinue
}

Describe 'Collecting the updates' {
    It 'reports the updates of the fixture' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-en.txt') -Version 'v1.29.380'
        $line = Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30
        $report = $line | ConvertFrom-Json
        $report.v | Should -Be 1
        $report.w | Should -Be '1.29.380'
        @($report.n, $report.x, $report.t) -join ',' | Should -Be '5,0,0'
        $report.PSObject.Properties.Name -contains 'us' | Should -BeFalse
        $server = Read-ServerReport -Line $line
        $server.kind | Should -Be 'ok'
        $server.skipped | Should -Be 0
        # Sorted by Id, ignoring case.
        Format-Entry -Updates $server.updates | Should -Be (@(
                '7zip.7zip|23.01|24.08|7-Zip 23.01 (x64)',
                'Git.Git|2.45.2|2.47.1|Git',
                'Microsoft.PowerShell|7.4.5.0|7.4.6.0|PowerShell 7-x64',
                'Microsoft.VCRedist.2015+.x64|14.38.33135.0|14.42.34433.0|Microsoft Visual C++ 2015-2022 Redistributable (x64) - 14.38.33135',
                'Notepad++.Notepad++|8.6.9|8.7.1|Notepad++ (64-bit x64)'
            ) -join "`n")
        (Get-FakeArgument) -join ' ' | Should -Be 'upgrade --source winget --scope machine --accept-source-agreements --disable-interactivity'
    }

    It 'reports a version holding a space or starting with a letter' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-nosource.txt') -Version 'v1.29.380'
        $server = Read-ServerReport -Line (Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30)
        @($server.updates).Count | Should -Be 5
        $server.skipped | Should -Be 0
        @($server.updates)[-1].installed | Should -Be '5.17.11 (34827)'

        $output = New-UpgradeOutput -Rows @(, @('Contoso Tool', 'Contoso.Tool', 'v2.0.3', 'v2.1.0'))
        Set-WingetFake -Folder $script:FakeFolder -Output $output -Version 'v1.29.380'
        $server = Read-ServerReport -Line (Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30)
        Format-Entry -Updates $server.updates | Should -Be 'Contoso.Tool|v2.0.3|v2.1.0|Contoso Tool'
    }

    It 'counts the rows it skips, and recovers a cut Id from the export' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-truncated-en.txt') -Version 'v1.29.380' -Export (Join-Path $script:Fixtures 'export.json')
        $line = Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30
        $report = $line | ConvertFrom-Json
        # VCRedist: two Ids start that way; Chrome: its available version is cut.
        @($report.n, $report.x, $report.t) -join ',' | Should -Be '4,2,0'
        $server = Read-ServerReport -Line $line
        Format-Entry -Updates $server.updates | Should -Be (@(
                'Git.Git|2.45.2|2.47.1|Git',
                ('JetBrains.IntelliJIDEA.Community|242.23726.103|243.22562.218|IntelliJ IDEA Community Editi' + $script:Ellipsis)
            ) -join "`n")
        $server.skipped | Should -Be 2
        # winget export wrote into a folder of its own, removed afterwards.
        $received = Get-FakeArgument
        $file = $received[[Array]::IndexOf($received, '--output') + 1]
        ($received -join ' ').Replace($file, '<file>') | Should -Be 'export --output <file> --source winget --include-versions --accept-source-agreements --disable-interactivity'
        Test-Path -LiteralPath (Split-Path -Parent $file) | Should -BeFalse
    }

    It 'counts cut Ids as skipped when the export cannot be read' {
        $broken = New-TextFile -Text '{"Sources": [ not json'
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-truncated-en.txt') -Version 'v1.29.380' -Export $broken
        $report = Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | ConvertFrom-Json
        @($report.n, $report.x, $report.t) -join ',' | Should -Be '4,3,0'
        @($report.u).Count | Should -Be 1
    }

    It 'gives up the export past its time-out, and removes its folder' {
        Set-WingetFake -Folder $script:FakeFolder -Export (Join-Path $script:Fixtures 'export.json') -Sleep 30
        Get-WingetExport -WingetPath $script:Fake -Scope machine -TimeoutSeconds 1 | Should -BeNullOrEmpty
        $received = Get-FakeArgument
        $file = $received[[Array]::IndexOf($received, '--output') + 1]
        Test-Path -LiteralPath (Split-Path -Parent $file) | Should -BeFalse
    }

    It 'counts cut Ids as skipped when the folder of the export cannot be made' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-truncated-en.txt') -Version 'v1.29.380' -Export (Join-Path $script:Fixtures 'export.json')
        # The export goes in a folder only SYSTEM, the administrators and this account can
        # open (New-PrivateFolder); here it cannot be made.
        Mock New-PrivateFolder { New-RealPrivateFolder -Prefix $Prefix }
        Mock New-PrivateFolder -ParameterFilter { $Prefix -eq 'iafd-winget-' } -MockWith { throw 'no folder' }
        $report = Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | ConvertFrom-Json
        Should -Invoke New-PrivateFolder -ParameterFilter { $Prefix -eq 'iafd-winget-' } -Times 1 -Exactly
        $report.PSObject.Properties.Name -contains 'e' | Should -BeFalse
        @($report.n, $report.x, $report.t) -join ',' | Should -Be '4,3,0'
        @($report.u).Count | Should -Be 1
        # winget export never ran: the last run is the list.
        (Get-FakeArgument)[0] | Should -Be 'upgrade'
    }

    It 'does not report a version the server would refuse' {
        $rows = @(
            @('Contoso Accent', 'Contoso.Accent', ('2.0' + $script:EAcute), '3.0'),
            @('Contoso Long', 'Contoso.Long', ('2' * 65), '3.0'),
            @('Git', 'Git.Git', '2.45.2', '2.47.1'))
        Set-WingetFake -Folder $script:FakeFolder -Output (New-UpgradeOutput -Rows $rows) -Version 'v1.29.380'
        $line = Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30
        $report = $line | ConvertFrom-Json
        @($report.n, $report.x, $report.t) -join ',' | Should -Be '3,2,0'
        Format-Entry -Updates (Read-ServerReport -Line $line).updates | Should -Be 'Git.Git|2.45.2|2.47.1|Git'
    }

    It 'reads the version after blank lines' {
        Read-WingetVersion -Lines @('', '   ', 'v1.29.380') | Should -Be '1.29.380'
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-none-fr.txt') -Version ("`r`n" + 'v1.29.380')
        (Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | ConvertFrom-Json).w | Should -Be '1.29.380'
    }

    It 'reports an empty list when there is nothing to update' {
        foreach ($code in @(0, $script:UpdateNotApplicable, $script:NoApplicationsFound)) {
            Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-none-fr.txt') -Version 'v1.29.380' -ExitCode $code
            Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | Should -Be '{"v":1,"w":"1.29.380","u":[],"n":0,"x":0,"t":0}' -Because $code
        }
    }

    It 'keeps the rows of a table winget printed before an error code' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-en.txt') -Version 'v1.29.380' -ExitCode $script:SourceDataMissing
        $report = Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | ConvertFrom-Json
        @($report.u).Count | Should -Be 5
        $report.n | Should -Be 5
    }

    It 'says winget failed when it prints no table and an error code' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode $script:SourceDataMissing
        Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | Should -Be '{"v":1,"e":"winget_failed","d":"0x8A15000F","w":"1.29.380"}'
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode 1
        Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | Should -Be '{"v":1,"e":"winget_failed","d":"0x00000001","w":"1.29.380"}'
    }

    It 'says the table could not be read when no row of it can be' {
        $output = New-TextFile -Text ("Name Id Version Available`r`n" + ('-' * 30) + "`r`nnothing that is a row`r`n")
        Set-WingetFake -Folder $script:FakeFolder -Output $output -Version 'v1.29.380'
        Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | Should -Be '{"v":1,"e":"parse_failed","d":"","w":"1.29.380"}'
    }

    It 'says winget is missing' {
        Invoke-Collector -WingetPath '' -Scope machine -TimeoutSeconds 5 | Should -Be '{"v":1,"e":"no_winget","d":""}'
        Invoke-Collector -WingetPath (Join-Path $script:Work 'missing\winget.exe') -Scope machine -TimeoutSeconds 5 | Should -Be '{"v":1,"e":"no_winget","d":""}'
    }

    It 'says winget is too old, before running anything else' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-en.txt') -Version 'v1.4.0'
        Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | Should -Be '{"v":1,"e":"winget_too_old","d":"","w":"1.4.0"}'
        (Get-FakeArgument) -join ' ' | Should -Be '--version'
    }

    It 'accepts winget from the first build with --disable-interactivity' {
        $cases = @{ 'v1.4.2161-preview' = $false; 'v1.4.3132-preview' = $true; 'v1.4.3531' = $true; 'v1.29.380' = $true }
        foreach ($version in $cases.Keys) {
            Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-none-fr.txt') -Version $version
            $report = Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | ConvertFrom-Json
            ($report.PSObject.Properties.Name -contains 'u') | Should -Be $cases[$version] -Because $version
            $report.w | Should -Be $version.Substring(1) -Because $version
        }
    }

    It 'says winget failed when its version cannot be read' {
        Set-WingetFake -Folder $script:FakeFolder
        Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | Should -Be '{"v":1,"e":"winget_failed","d":"0x00000000"}'
        Set-WingetFake -Folder $script:FakeFolder -Version 'Windows Package Manager' -ExitCode 5
        Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | Should -Be '{"v":1,"e":"winget_failed","d":"0x00000005"}'
    }

    It 'says winget failed when it cannot be started' {
        $folder = Join-Path $script:Work 'not-a-program'
        New-Item -ItemType Directory -Path $folder -Force | Out-Null
        $text = Join-Path $folder 'winget.exe'
        Set-Content -LiteralPath $text -Value 'not a program'
        # The Windows error of the start, as this Windows gives it: ERROR_BAD_EXE_FORMAT
        # (193), or ERROR_EXE_MACHINE_TYPE_MISMATCH (216) seen on a Windows 11 build 26300.
        $start = New-Object System.Diagnostics.ProcessStartInfo $text
        $start.UseShellExecute = $false
        $expected = 0
        try { [System.Diagnostics.Process]::Start($start).Dispose() }
        catch { $expected = $_.Exception.InnerException.NativeErrorCode }
        @(193, 216) -contains $expected | Should -BeTrue
        $detail = '0x{0:X8}' -f $expected
        Invoke-Collector -WingetPath $text -Scope machine -TimeoutSeconds 5 | Should -Be ('{"v":1,"e":"winget_failed","d":"' + $detail + '"}')
    }

    It 'says winget failed when the list of updates cannot be started' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds }
        # Not a Windows error: the HRESULT of the exception (ERROR_SHARING_VIOLATION here).
        Mock Invoke-Winget { throw (New-Object System.IO.IOException 'in use', -2147024864) } -ParameterFilter { $Arguments[0] -eq 'upgrade' }
        Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | Should -Be '{"v":1,"e":"winget_failed","d":"0x80070020","w":"1.29.380"}'
    }

    It 'says time-out when winget does not answer its version' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Sleep 30
        $clock = [System.Diagnostics.Stopwatch]::StartNew()
        Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 1 | Should -Be '{"v":1,"e":"timeout","d":""}'
        $clock.Elapsed.TotalSeconds | Should -BeLessThan 10
    }

    It 'says time-out when the list of updates does not come' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds }
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = $null; Lines = [string[]]@(); TimedOut = $true } } -ParameterFilter { $Arguments[0] -eq 'upgrade' }
        Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30 | Should -Be '{"v":1,"e":"timeout","d":"","w":"1.29.380"}'
        Should -Invoke Invoke-Winget -Times 1 -Exactly -ParameterFilter { $Arguments[0] -eq 'upgrade' }
    }

    It 'refuses the user scope while running as SYSTEM, and runs nothing' {
        Mock Test-RunningAsSystem { $true }
        Mock Invoke-Winget { throw 'winget must not run' }
        $line = Invoke-Collector -WingetPath $script:Fake -Scope user -TimeoutSeconds 30
        # No user: as SYSTEM, USERNAME is the device's own account.
        $line | Should -Be '{"v":1,"e":"run_as_system","d":""}'
        (Read-ServerReport -Line $line).error | Should -Be 'run_as_system'
        $user = [System.Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes('{"scope":"user"}'))
        Invoke-CollectorRun -Encoded $user | Should -Be '{"v":1,"e":"run_as_system","d":""}'
        Should -Invoke Invoke-Winget -Times 0 -Exactly
        # The machine scope is meant to run as SYSTEM.
        Invoke-Collector -WingetPath '' -Scope machine -TimeoutSeconds 5 | Should -Be '{"v":1,"e":"no_winget","d":""}'
    }

    It 'adds the user in user mode' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'upgrade-en.txt') -Version 'v1.29.380'
        $line = Invoke-Collector -WingetPath $script:Fake -Scope user -TimeoutSeconds 30
        ($line | ConvertFrom-Json).us | Should -Be $env:USERNAME
        (Read-ServerReport -Line $line).user | Should -Be $env:USERNAME
        (Get-FakeArgument) -join ' ' | Should -Be 'upgrade --source winget --scope user --accept-source-agreements --disable-interactivity'
        # Its errors say who too.
        (Invoke-Collector -WingetPath '' -Scope user -TimeoutSeconds 5 | ConvertFrom-Json).us | Should -Be $env:USERNAME
    }
}

Describe 'Writing the report' {
    It 'writes one entry per update, without a name when there is none' {
        $updates = @((New-Update -Id 'Git.Git' -Installed '2.45.2' -Available '2.47.1' -Name 'Git'), (New-Update -Id 'Zoom.Zoom' -Installed '6.2.0' -Available '6.3.0'))
        Format-WingetReport -Updates $updates -Found 3 -Skipped 1 -Winget '1.29.380' -User '' -MaxLength 2000 |
            Should -Be '{"v":1,"w":"1.29.380","u":[["Git.Git","2.45.2","2.47.1","Git"],["Zoom.Zoom","6.2.0","6.3.0"]],"n":3,"x":1,"t":0}'
    }

    It 'writes an empty list, and the user when there is one' {
        Format-WingetReport -Updates @() -Found 0 -Skipped 0 -Winget '1.29.380' -User '' -MaxLength 2000 |
            Should -Be '{"v":1,"w":"1.29.380","u":[],"n":0,"x":0,"t":0}'
        Format-WingetReport -Updates $null -Found 0 -Skipped 0 -Winget '1.29.380' -User '' -MaxLength 2000 |
            Should -Be '{"v":1,"w":"1.29.380","u":[],"n":0,"x":0,"t":0}'
        Format-WingetReport -Updates @($null, (New-Update -Id 'Git.Git')) -Found 1 -Skipped 0 -Winget '1.29.380' -User '' -MaxLength 2000 |
            Should -Be '{"v":1,"w":"1.29.380","u":[["Git.Git","1.0","2.0"]],"n":1,"x":0,"t":0}'
        Format-WingetReport -Updates @() -Found 2 -Skipped 2 -Winget '1.29.380' -User 'jdoe' -MaxLength 2000 |
            Should -Be '{"v":1,"w":"1.29.380","u":[],"n":2,"x":2,"t":0,"us":"jdoe"}'
    }

    It 'writes ASCII only' {
        $name = 'Caf' + $script:EAcute + ' Tool ' + $script:Ellipsis
        $output = New-UpgradeOutput -Rows @(, @($name, 'Contoso.Cafe', '1.0', '2.0'))
        Set-WingetFake -Folder $script:FakeFolder -Output $output -Version 'v1.29.380'
        $line = Invoke-Collector -WingetPath $script:Fake -Scope machine -TimeoutSeconds 30
        $line | Should -BeLikeExactly '*"Caf\u00e9 Tool \u2026"*'
        @($line.ToCharArray() | Where-Object { [int]$_ -lt 0x20 -or [int]$_ -gt 0x7E }).Count | Should -Be 0
        (Read-ServerReport -Line $line).updates[0].name | Should -Be $name
        # Quotes, backslashes and control characters too, and the user.
        $odd = 'a"b\c' + [char]9 + [char]0x7F + 'd'
        $line = Format-WingetReport -Updates @(New-Update -Id 'Contoso.Odd' -Name $odd) -Found 1 -Skipped 0 -Winget '1.29.380' -User ('J' + $script:EAcute) -MaxLength 2000
        $line | Should -BeLikeExactly '*"a\"b\\c\u0009\u007fd"*'
        $line | Should -BeLikeExactly '*"us":"J\u00e9"}'
        @($line.ToCharArray() | Where-Object { [int]$_ -lt 0x20 -or [int]$_ -gt 0x7E }).Count | Should -Be 0
        $parsed = $line | ConvertFrom-Json
        @($parsed.u)[0][3] | Should -Be $odd
    }

    It 'sorts the entries by Id, ignoring case, in a stable order' {
        $updates = @('b.B', 'A.a', 'a.C', 'A.A') | ForEach-Object { New-Update -Id $_ }
        $parsed = Format-WingetReport -Updates $updates -Found 4 -Skipped 0 -Winget '1.29.380' -User '' -MaxLength 2000 | ConvertFrom-Json
        (@($parsed.u) | ForEach-Object { $_[0] }) -join ',' | Should -Be 'A.a,A.A,a.C,b.B'
    }

    It 'stays under 2000 characters: names dropped first, then entries' {
        $updates = foreach ($i in 80..1) {
            New-Update -Id ('Contoso.App{0:D2}' -f $i) -Installed '1.0.0' -Available '2.0.0' -Name ('Contoso application number {0:D2} with a long name' -f $i)
        }
        $line = Format-WingetReport -Updates $updates -Found 80 -Skipped 0 -Winget '1.29.380' -User '' -MaxLength 2000
        $line.Length | Should -BeLessOrEqual 2000
        $line.Length | Should -BeGreaterThan 1950
        $report = $line | ConvertFrom-Json
        $kept = @($report.u)
        $kept.Count | Should -BeGreaterThan 0
        @($kept | Where-Object { $_.Count -ne 3 }).Count | Should -Be 0
        $report.t | Should -Be (80 - $kept.Count)
        $report.n | Should -Be 80
        # The first ones by Id are kept.
        ($kept | ForEach-Object { $_[0] }) -join ',' | Should -Be ((1..$kept.Count | ForEach-Object { 'Contoso.App{0:D2}' -f $_ }) -join ',')
    }

    It 'drops the names of the last entries first' {
        $updates = foreach ($i in 1..30) {
            New-Update -Id ('Contoso.App{0:D2}' -f $i) -Installed '1.0.0' -Available '2.0.0' -Name ('Contoso application number {0:D2} with a long name' -f $i)
        }
        $line = Format-WingetReport -Updates $updates -Found 30 -Skipped 0 -Winget '1.29.380' -User '' -MaxLength 2000
        $line.Length | Should -BeLessOrEqual 2000
        $report = $line | ConvertFrom-Json
        $report.t | Should -Be 0
        $sizes = @($report.u | ForEach-Object { $_.Count })
        $sizes.Count | Should -Be 30
        $named = @($sizes | Where-Object { $_ -eq 4 }).Count
        $named | Should -BeGreaterThan 0
        $named | Should -BeLessThan 30
        # Named entries first, then entries without name.
        ($sizes -join '') | Should -Be (('4' * $named) + ('3' * (30 - $named)))
    }

    It 'drops every entry when even one does not fit' {
        $line = Format-WingetReport -Updates @(New-Update -Id 'Git.Git' -Name 'Git') -Found 1 -Skipped 0 -Winget '1.29.380' -User '' -MaxLength 60
        $line | Should -Be '{"v":1,"w":"1.29.380","u":[],"n":1,"x":0,"t":1}'
    }
}

Describe 'Agreeing with the server' {
    It 'reports only the Ids and versions the server accepts' {
        $candidates = @(
            @('Git.Git', '2.45.2', '2.47.1'),
            @('Contoso.Letter', 'v2.0.3', '2.47.1'),
            @('Zoom.Zoom', '5.17.11 (34827)', '6.3.0'),
            @('Notepad++.Notepad++', '8.6.9', '8.7.1'),
            @('Contoso.Long', ('2' * 64), '3'),
            @('Contoso.TooLong', ('2' * 65), '3'),
            @('Contoso.Beta', 'beta', '2'),
            @('Contoso.Empty', '', '2'),
            @('Contoso.Accent', ('2.0' + $script:EAcute), '3'),
            @('Contoso.Cut', ('2.0' + $script:Ellipsis), '3'),
            @('Contoso.Tab', ('2.0' + [char]9), '3'),
            @(('Contoso.Caf' + $script:EAcute), '1', '2'),
            @(('Contoso.App' + $script:Ellipsis), '1', '2'),
            @('Contoso..App', '1', '2'),
            @('Contoso App.X', '1', '2'),
            @(('A.' + ('b' * 32)), '1', '2'),
            @(('A.' + ('b' * 33)), '1', '2'),
            @(((@('a' * 31) * 4) -join '.'), '1', '2'),
            @(((@('a' * 32) * 4) -join '.'), '1', '2')
        )
        $entries = foreach ($candidate in $candidates) { '[' + ((@($candidate) | ForEach-Object { ConvertTo-JsonText -Text $_ }) -join ',') + ']' }
        $server = Read-ServerReport -Line ('{"v":1,"u":[' + ($entries -join ',') + ']}')
        $accepted = @($server.updates | ForEach-Object { $_.package_id + '|' + $_.installed })
        $kept = foreach ($candidate in $candidates) {
            if ((Test-ReportedId -Id $candidate[0]) -and (Test-ReportedVersion -Version $candidate[1]) -and (Test-ReportedVersion -Version $candidate[2])) {
                $candidate[0] + '|' + $candidate[1]
            }
        }
        @($kept) -join "`n" | Should -Be ($accepted -join "`n")
        @($kept).Count | Should -Be 7
    }
}

Describe 'Running like Intune' {
    It 'exits 0 and prints one line, also from a 32-bit process' {
        $runs = @(
            @{ Path = $script:MachinePath; Folder = $script:MachineFolder; Environment = @{ ProgramW6432 = $script:ProgramFiles }; Scope = 'machine' },
            @{ Path = $script:UserPath; Folder = $script:FakeFolder; Environment = @{ LOCALAPPDATA = $script:Local }; Scope = 'user' }
        )
        foreach ($run in $runs) {
            foreach ($from32 in @($false, $true)) {
                $because = "$($run.Scope), 32-bit: $from32"
                Set-WingetFake -Folder $run.Folder -Output (Join-Path $script:Fixtures 'upgrade-en.txt') -Version 'v1.29.380'
                $result = Invoke-Rendered -Path $run.Path -Environment $run.Environment -From32Bit:$from32
                $result.ExitCode | Should -Be 0 -Because $because
                $result.Lines.Count | Should -Be 1 -Because $because
                $server = Read-ServerReport -Line $result.Lines[0]
                $server.kind | Should -Be 'ok' -Because $because
                @($server.updates).Count | Should -Be 5 -Because $because
                (Get-FakeArgument -Folder $run.Folder) -join ' ' | Should -Match ('--scope ' + $run.Scope + ' ') -Because $because
                if ($run.Scope -eq 'user') { $server.user | Should -Be $env:USERNAME -Because $because }
                else { $server.user | Should -Be '' -Because $because }
                # As SYSTEM: VCLibs, winget's folder, System32 and Windows only, in winget's
                # folder. For the user: the PATH inherited, in System32.
                $seen = Read-FakeEnvironment -Folder $run.Folder
                $windows = [Environment]::GetFolderPath('Windows')
                if ($run.Scope -eq 'machine') {
                    $seen.Path | Should -Be (@($script:VCLibsFolder, $script:MachineFolder, (Join-Path $windows 'System32'), $windows) -join ';') -Because $because
                    $seen.Directory | Should -Be $script:MachineFolder -Because $because
                }
                else {
                    $seen.Path | Should -Be $env:PATH -Because $because
                    $seen.Directory | Should -Be (Join-Path $windows 'System32') -Because $because
                }
            }
        }
    }

    It 'says winget is missing when there is none, and still exits 0' {
        $empty = Join-Path $script:Work 'Empty'
        New-Item -ItemType Directory -Path (Join-Path $empty 'WindowsApps') -Force | Out-Null
        $result = Invoke-Rendered -Path $script:MachinePath -Environment @{ ProgramW6432 = $empty }
        $result.ExitCode | Should -Be 0
        $result.Lines -join "`n" | Should -Be '{"v":1,"e":"no_winget","d":""}'
        $result = Invoke-Rendered -Path $script:UserPath -Environment @{ LOCALAPPDATA = $empty }
        $result.ExitCode | Should -Be 0
        ($result.Lines -join "`n" | ConvertFrom-Json).e | Should -Be 'no_winget'
    }

    It 'prints an error line with the code of the exception when its settings cannot be read' {
        # FormatException (COR_E_FORMAT), then the RuntimeException of throw (COR_E_SYSTEM).
        $line = Invoke-CollectorRun -Encoded 'not base64'
        $line | Should -Be '{"v":1,"e":"parse_failed","d":"0x80131537"}'
        (Read-ServerReport -Line $line).detail | Should -Be '0x80131537'
        $other = [System.Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes('{"scope":"all"}'))
        Invoke-CollectorRun -Encoded $other | Should -Be '{"v":1,"e":"parse_failed","d":"0x80131501"}'
    }
}

Describe 'Collector quality' {
    It 'passes analysis' {
        $problems = @(Invoke-ScriptAnalyzer -Path $script:MachinePath -Severity Error)
        ($problems | ForEach-Object { "$($_.Line): $($_.RuleName) $($_.Message)" }) -join "`n" | Should -BeNullOrEmpty
    }

    It 'is Windows PowerShell in ASCII, with one settings line' {
        $tokens = $null
        $errors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile($script:MachinePath, [ref]$tokens, [ref]$errors)
        @($errors).Count | Should -Be 0
        $bytes = [System.IO.File]::ReadAllBytes($script:MachinePath)
        # The byte order mark first, then ASCII only.
        @($bytes | Select-Object -Skip 3 | Where-Object { $_ -gt 0x7E }).Count | Should -Be 0
        @(Select-String -LiteralPath $script:MachinePath -Pattern '^\s*\$ConfigBase64\s*=').Count | Should -Be 1
    }
}
