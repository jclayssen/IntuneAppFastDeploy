# Runs the update script (src/iafd/scripts/Update-WingetPackage.ps1) on a real Windows.
#
# The script is rendered through the real Python renderer (python -m iafd.updaterule),
# which pastes the shared winget functions in, then either loaded with -Mode Library or
# run like Intune runs it. winget is the fake of WingetFake.ps1 replaying the synthetic
# fixtures (tests/windows/fixtures/winget). Needs Pester 6.2 and the project's .venv; no
# administrator rights: running as SYSTEM is pretended by mocking Test-RunningAsSystem.

BeforeAll {
    $script:Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
    $script:Python = Join-Path $script:Repo '.venv\Scripts\python.exe'
    . (Join-Path $PSScriptRoot 'WingetFake.ps1')
    $script:Fixtures = Join-Path $PSScriptRoot 'fixtures\winget'
    $script:Work = Join-Path $env:TEMP ('iafd-update-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $script:Work -Force | Out-Null
    $script:Work = Get-LongPath -Path $script:Work
    $script:Counter = 0
    $script:Utf8 = New-Object System.Text.UTF8Encoding($false)
    $script:Ellipsis = [string][char]0x2026
    $script:VCRedist = 'Microsoft.VCRedist.2015+.x64'
    # winget's own exit codes, as the int32 a process returns (winget-cli returnCodes.md).
    $script:NoApplicationsFound = -1978335212   # 0x8A150014
    $script:SourceDataMissing = -1978335217     # 0x8A15000F

    function New-Rendered {
        param([string]$Scope, [string]$Mode, [string]$Target = '2.47.1')
        $script:Counter++
        $settingsPath = Join-Path $script:Work ("settings-$($script:Counter).json")
        $scriptPath = Join-Path $script:Work ("update-$($script:Counter).ps1")
        @{ package_id = 'Git.Git'; scope = $Scope; target = $Target } | ConvertTo-Json | Set-Content -LiteralPath $settingsPath -Encoding UTF8
        & $script:Python -m iafd.updaterule $settingsPath $Mode $scriptPath
        if ($LASTEXITCODE -ne 0) { throw "rendering failed with exit code $LASTEXITCODE" }
        return $scriptPath
    }

    # The settings Invoke-Main is handed, as the script reads them from its base64 JSON.
    function New-Settings {
        param([string]$Scope = 'machine', [string]$Target = '2.47.1', [int]$Timeout = 60)
        return [pscustomobject]@{ package_id = 'Git.Git'; scope = $Scope; target = $Target; slug = 'git-git'; timeout_seconds = $Timeout }
    }

    function New-TextFile {
        param([string]$Text)
        $script:Counter++
        $path = Join-Path $script:Work ("text-$($script:Counter).txt")
        [System.IO.File]::WriteAllText($path, $Text, $script:Utf8)
        return $path
    }

    # A winget list table with the given rows (Name, Id, Version), laid out by spaces.
    function New-ListOutput {
        param([object[]]$Rows)
        $lines = @('Name Id Version Source', ('-' * 40))
        foreach ($row in $Rows) { $lines += ($row[0] + ' ' + $row[1] + ' ' + $row[2] + ' winget') }
        return New-TextFile -Text (($lines -join "`r`n") + "`r`n")
    }

    function Get-FakeArgument {
        param([string]$Folder = $script:FakeFolder)
        return @([System.IO.File]::ReadAllLines((Join-Path $Folder 'arguments.txt')))
    }

    function Test-FakeStarted {
        param([string]$Folder = $script:FakeFolder)
        return (Test-Path -LiteralPath (Join-Path $Folder 'arguments.txt'))
    }

    # Runs a rendered script in a new Windows PowerShell, as Intune does, with some
    # environment variables changed for it (the child inherits them).
    function Invoke-Rendered {
        param([string]$Path, [string[]]$Arguments = @(), [hashtable]$Environment = @{}, [switch]$From32Bit)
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
            $output = & $shell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $Path @Arguments 2>&1
            return [pscustomobject]@{ ExitCode = $LASTEXITCODE; Lines = @($output | ForEach-Object { [string]$_ }) }
        }
        finally {
            foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
        }
    }

    $script:InstallPath = New-Rendered -Scope 'machine' -Mode 'Install'
    $script:UserInstallPath = New-Rendered -Scope 'user' -Mode 'Install'
    $script:UserDetectPath = New-Rendered -Scope 'user' -Mode 'Detect' -Target '2.45.2'
    $script:UserDetectNewerPath = New-Rendered -Scope 'user' -Mode 'Detect' -Target '9.0'
    $script:UserRequirementPath = New-Rendered -Scope 'user' -Mode 'Requirement'
    . $script:InstallPath -Mode Library
    # The real Invoke-Winget under another name: a mock of Invoke-Winget hands it the runs
    # it does not replace (Pester 6 has no fall-through to the mocked command).
    ${function:Invoke-RealWinget} = ${function:Invoke-Winget}

    # winget for the user: the fake as the App Execution Alias of a local app data folder.
    $script:Local = Join-Path $script:Work 'Local'
    $script:FakeFolder = Join-Path $script:Local 'Microsoft\WindowsApps'
    $script:Fake = New-WingetFake -Folder $script:FakeFolder

    # Logs of the user go to TEMP: a folder of the test, not the real one.
    $script:SavedTemp = $env:TEMP
    $script:Temp = Join-Path $script:Work 'temp'
    New-Item -ItemType Directory -Path $script:Temp -Force | Out-Null
    $env:TEMP = $script:Temp
    $script:UserLog = Join-Path $script:Temp 'IAFD-Update-git-git.log'

    function Read-Log {
        param([string]$Path = $script:UserLog)
        if (-not (Test-Path -LiteralPath $Path)) { return '' }
        return [System.IO.File]::ReadAllText($Path)
    }

    function Clear-Log {
        param([string]$Path = $script:UserLog)
        if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Force }
    }
}

AfterAll {
    $env:TEMP = $script:SavedTemp
    Remove-Item -LiteralPath $script:Work -Recurse -Force -ErrorAction SilentlyContinue
}

Describe 'Installing the update' {
    BeforeAll {
        Mock Test-RunningAsSystem { $false }
        Mock Find-Winget { $script:Fake }
    }
    BeforeEach { Clear-Log }

    It 'runs winget upgrade with each argument apart, and exits 0 on success' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode 0
        $result = Invoke-Main -Action Install -Settings (New-Settings)
        $result.ExitCode | Should -Be 0
        $result.Output | Should -BeNullOrEmpty
        $expected = @('upgrade', '--id', 'Git.Git', '--exact', '--scope', 'machine', '--source', 'winget', '--silent',
            '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
        (Get-FakeArgument) -join "`n" | Should -Be ($expected -join "`n")
    }

    It 'passes the user scope to winget' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        (Invoke-Main -Action Install -Settings (New-Settings -Scope user)).ExitCode | Should -Be 0
        $received = Get-FakeArgument
        $received[[Array]::IndexOf($received, '--scope') + 1] | Should -Be 'user'
        Should -Invoke Find-Winget -ParameterFilter { $Scope -eq 'user' }
    }

    It 'maps <Name> to 0 before checking the installed version' -ForEach @(
        @{ Name = 'UPDATE_NOT_APPLICABLE'; Code = -1978335189 }   # 0x8A15002B
        @{ Name = 'NO_APPLICATIONS_FOUND'; Code = -1978335212 }   # 0x8A150014
    ) {
        ConvertTo-IntuneExitCode -WingetCode $Code -TimedOut $false | Should -Be 0
        Test-NothingToDoCode -WingetCode $Code | Should -BeTrue
    }

    It 'does not check the installed version after any other code' {
        foreach ($code in @(0, 1, -1978334963, -1978334967, $script:SourceDataMissing)) {
            Test-NothingToDoCode -WingetCode $code | Should -BeFalse -Because $code
        }
    }

    It 'exits 0 when winget has nothing to do (<Name>) and the package is at the target' -ForEach @(
        @{ Name = 'UPDATE_NOT_APPLICABLE'; Code = -1978335189 }
        @{ Name = 'NO_APPLICATIONS_FOUND'; Code = -1978335212 }
    ) {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = $Code; Lines = [string[]]@('No available upgrade found.'); TimedOut = $false } } -ParameterFilter { $Arguments[0] -eq 'upgrade' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'upgrade' }
        (Invoke-Main -Action Install -Settings (New-Settings -Target '2.45.2')).ExitCode | Should -Be 0
        $expected = @('list', '--id', 'Git.Git', '--exact', '--scope', 'machine', '--source', 'winget',
            '--accept-source-agreements', '--disable-interactivity')
        (Get-FakeArgument) -join "`n" | Should -Be ($expected -join "`n")
        Read-Log | Should -Match 'already up to date: 2\.45\.2'
    }

    It 'exits 1 when winget finds no installer that fits and the package is below the target' {
        # A newer version whose installers all declare another scope (or architecture, or
        # installer type): winget upgrade answers UPDATE_NOT_APPLICABLE and installs nothing.
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        $lines = [string[]]@('No applicable upgrade found.', 'A newer package version is available in a configured source, but it does not apply to your system or requirements.')
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = -1978335189; Lines = $lines; TimedOut = $false } } -ParameterFilter { $Arguments[0] -eq 'upgrade' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'upgrade' }
        (Invoke-Main -Action Install -Settings (New-Settings -Target '2.47.1')).ExitCode | Should -Be 1
        $log = Read-Log
        $log | Should -Match 'not installed: 2\.45\.2 is below 2\.47\.1'
        $log | Should -Match 'exit code for Intune: 1'
    }

    It 'exits 1 when winget has nothing to do but no longer lists the package' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-none.txt') -ExitCode $script:NoApplicationsFound
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        Read-Log | Should -Match 'not installed: winget lists no installed version'
    }

    It 'exits 1 when winget has nothing to do but the installed version cannot be read' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-approx.txt')
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = -1978335189; Lines = [string[]]@(); TimedOut = $false } } -ParameterFilter { $Arguments[0] -eq 'upgrade' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'upgrade' }
        $settings = New-Settings -Target '1.0'
        $settings.package_id = 'Mozilla.Firefox'
        (Invoke-Main -Action Install -Settings $settings).ExitCode | Should -Be 1
        Read-Log | Should -Match 'not installed: winget only approximates'
    }

    It 'exits 1 when winget has nothing to do but winget list fails' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode $script:SourceDataMissing
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = -1978335189; Lines = [string[]]@(); TimedOut = $false } } -ParameterFilter { $Arguments[0] -eq 'upgrade' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'upgrade' }
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        Read-Log | Should -Match 'installed version not checked: winget list failed: 0x8A15000F'
    }

    It 'tells whether a version is at the target' {
        Test-AtTarget -Version '2.47.1' -Target '2.47.1' | Should -BeTrue
        Test-AtTarget -Version '2.48' -Target '2.47.1' | Should -BeTrue
        Test-AtTarget -Version '2.45.2' -Target '2.47.1' | Should -BeFalse
        Test-AtTarget -Version '6.0.0-beta4' -Target '6.0.0-beta4.1' | Should -BeFalse
        Test-AtTarget -Version '?' -Target '1.0' | Should -BeFalse
        Test-AtTarget -Version $null -Target '1.0' | Should -BeFalse
    }

    It 'maps <Name> to <Expected>' -ForEach @(
        @{ Name = 'INSTALL_ALREADY_INSTALLED'; Code = -1978334963; Expected = 1 }            # 0x8A15010D
        @{ Name = 'INSTALL_REBOOT_REQUIRED_TO_FINISH'; Code = -1978334967; Expected = 3010 } # 0x8A150109
        @{ Name = 'INSTALL_REBOOT_REQUIRED_FOR_INSTALL'; Code = -1978334966; Expected = 3010 } # 0x8A15010A
        @{ Name = 'INSTALL_REBOOT_INITIATED'; Code = -1978334965; Expected = 1641 }          # 0x8A15010B
        @{ Name = 'INSTALL_PACKAGE_IN_USE'; Code = -1978334975; Expected = 1618 }            # 0x8A150101
        @{ Name = 'INSTALL_INSTALL_IN_PROGRESS'; Code = -1978334974; Expected = 1618 }       # 0x8A150102
        @{ Name = 'INSTALL_FILE_IN_USE'; Code = -1978334973; Expected = 1618 }               # 0x8A150103
    ) {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode $Code
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be $Expected
        ConvertTo-IntuneExitCode -WingetCode $Code -TimedOut $false | Should -Be $Expected
    }

    It 'exits 1 on any other code, and logs it in hexadecimal' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode $script:SourceDataMissing
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        Read-Log | Should -Match '0x8A15000F'
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode 1234
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        Read-Log | Should -Match '0x000004D2'
    }

    It 'asks Intune to retry (1618) when winget does not finish in time' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = $null; Lines = [string[]]@(); TimedOut = $true } } -ParameterFilter { $Arguments[0] -eq 'upgrade' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'upgrade' }
        (Invoke-Main -Action Install -Settings (New-Settings -Timeout 90)).ExitCode | Should -Be 1618
        Should -Invoke Invoke-Winget -ParameterFilter { $Arguments[0] -eq 'upgrade' -and $TimeoutSeconds -eq 90 } -Times 1 -Exactly
        ConvertTo-IntuneExitCode -WingetCode 0 -TimedOut $true | Should -Be 1618
        Read-Log | Should -Match 'did not finish'
    }

    It 'ends winget past its time-out' {
        Set-WingetFake -Folder $script:FakeFolder -Sleep 30
        $run = Invoke-RealWinget -Path $script:Fake -Arguments @('upgrade') -Scope machine -TimeoutSeconds 1
        ConvertTo-IntuneExitCode -WingetCode $run.ExitCode -TimedOut $run.TimedOut | Should -Be 1618
    }

    It 'uses the default time-out when the settings have none' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = 0; Lines = [string[]]@(); TimedOut = $false } } -ParameterFilter { $Arguments[0] -eq 'upgrade' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'upgrade' }
        $settings = New-Settings
        $settings.PSObject.Properties.Remove('timeout_seconds')
        (Invoke-Main -Action Install -Settings $settings).ExitCode | Should -Be 0
        Should -Invoke Invoke-Winget -ParameterFilter { $Arguments[0] -eq 'upgrade' -and $TimeoutSeconds -eq 1800 } -Times 1 -Exactly
    }

    It 'refuses the user scope as SYSTEM before looking for winget' {
        Mock Test-RunningAsSystem { $true }
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        (Invoke-Main -Action Install -Settings (New-Settings -Scope user)).ExitCode | Should -Be 1
        Should -Invoke Find-Winget -Times 0 -Exactly
        Test-FakeStarted | Should -BeFalse
    }

    It 'exits 1 when winget is missing' {
        Mock Find-Winget { $null }
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        Read-Log | Should -Match 'winget not found'
    }

    It 'exits 1 when winget is too old, before running anything else' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.4.2161-preview'
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        (Get-FakeArgument) -join ' ' | Should -Be '--version'
        Read-Log | Should -Match 'too old'
    }

    It 'accepts winget from the first build with --disable-interactivity' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.4.3132-preview'
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 0
        (Get-FakeArgument)[0] | Should -Be 'upgrade'
    }

    It 'exits 1 when the version of winget cannot be read' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'Windows Package Manager' -ExitCode 5
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        (Get-FakeArgument) -join ' ' | Should -Be '--version'
        Read-Log | Should -Match '0x00000005'
    }

    It 'exits 1 when winget --version does not answer' {
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = $null; Lines = [string[]]@(); TimedOut = $true } }
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        Should -Invoke Invoke-Winget -Times 1 -Exactly -ParameterFilter { $TimeoutSeconds -eq 120 }
    }

    It 'exits 1 when winget cannot be started' {
        $folder = Join-Path $script:Work 'not-a-program'
        New-Item -ItemType Directory -Path $folder -Force | Out-Null
        $text = Join-Path $folder 'winget.exe'
        Set-Content -LiteralPath $text -Value 'not a program'
        Mock Find-Winget { $text }
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        Read-Log | Should -Match 'could not start'
    }

    It 'exits 1 when the upgrade itself cannot be started' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        Mock Invoke-Winget { throw 'gone' } -ParameterFilter { $Arguments[0] -eq 'upgrade' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'upgrade' }
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        Read-Log | Should -Match 'Error: gone'
    }

    It 'logs what winget printed' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (New-TextFile -Text "Found Git [Git.Git] Version 2.47.1`r`nSuccessfully installed`r`n")
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 0
        Read-Log | Should -Match 'Successfully installed'
    }
}

Describe 'Detecting the update' {
    BeforeAll {
        Mock Test-RunningAsSystem { $false }
        Mock Find-Winget { $script:Fake }
    }

    It 'says the package is up to date at the target version or later' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        $result = Invoke-Main -Action Detect -Settings (New-Settings -Target '2.45.2')
        $result.Output | Should -Be 'Up to date: 2.45.2'
        $result.ExitCode | Should -Be 0
        (Invoke-Main -Action Detect -Settings (New-Settings -Target '2.44')).Output | Should -Be 'Up to date: 2.45.2'
        $expected = @('list', '--id', 'Git.Git', '--exact', '--scope', 'machine', '--source', 'winget',
            '--accept-source-agreements', '--disable-interactivity')
        (Get-FakeArgument) -join "`n" | Should -Be ($expected -join "`n")
    }

    It 'prints nothing for an older version' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        $result = Invoke-Main -Action Detect -Settings (New-Settings -Target '2.47.1')
        $result.Output | Should -BeNullOrEmpty
        $result.ExitCode | Should -Be 0
    }

    It 'reads the whole version of an Id winget cut with an ellipsis' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-truncated.txt')
        $settings = New-Settings -Target '14.38'
        $settings.package_id = $script:VCRedist
        (Invoke-Main -Action Detect -Settings $settings).Output | Should -Be 'Up to date: 14.38.33135.0'
        $settings.target = '14.42.34433.0'
        (Invoke-Main -Action Detect -Settings $settings).Output | Should -BeNullOrEmpty
    }

    It 'prints nothing when the version of a cut Id is cut too' {
        $output = New-ListOutput -Rows @(, @(('Microsoft Visual' + $script:Ellipsis), ('Microsoft.VCRe' + $script:Ellipsis), ('14.38.33' + $script:Ellipsis)))
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output $output
        $settings = New-Settings -Target '1.0'
        $settings.package_id = $script:VCRedist
        (Invoke-Main -Action Detect -Settings $settings).Output | Should -BeNullOrEmpty
        (Invoke-Main -Action Requirement -Settings $settings).Output | Should -Be 'present'
    }

    It 'uses the highest version of side-by-side installs' {
        $output = New-ListOutput -Rows @(@('Git', 'Git.Git', '2.40.0'), @('Git', 'Git.Git', '2.47.1'), @('Git', 'Git.Git', '< 2.50'))
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output $output
        (Invoke-Main -Action Detect -Settings (New-Settings -Target '2.47.1')).Output | Should -Be 'Up to date: 2.47.1'
        Select-HighestVersion -Versions @('?', '?') | Should -Be '?'
        Select-HighestVersion -Versions @('?', '1.0', '1.10', '1.9') | Should -Be '1.10'
    }

    It 'prints nothing for a version winget only approximates' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-approx.txt')
        $settings = New-Settings -Target '1.0'
        $settings.package_id = 'Mozilla.Firefox'
        (Invoke-Main -Action Detect -Settings $settings).Output | Should -BeNullOrEmpty
    }

    It 'prints nothing when the package is not listed' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-none.txt') -ExitCode $script:NoApplicationsFound
        $result = Invoke-Main -Action Detect -Settings (New-Settings -Target '1.0')
        $result.Output | Should -BeNullOrEmpty
        $result.ExitCode | Should -Be 0
    }

    It 'prints nothing when winget fails' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode $script:SourceDataMissing
        $result = Invoke-Main -Action Detect -Settings (New-Settings -Target '1.0')
        $result.Output | Should -BeNullOrEmpty
        $result.ExitCode | Should -Be 0
    }

    It 'prints nothing when winget is missing or too old' {
        Mock Find-Winget { $null }
        (Invoke-Main -Action Detect -Settings (New-Settings -Target '1.0')).Output | Should -BeNullOrEmpty
        Mock Find-Winget { $script:Fake }
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.4.0' -Output (Join-Path $script:Fixtures 'list-found.txt')
        (Invoke-Main -Action Detect -Settings (New-Settings -Target '1.0')).Output | Should -BeNullOrEmpty
    }

    It 'prints nothing for the user scope as SYSTEM, without starting winget' {
        Mock Test-RunningAsSystem { $true }
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        $result = Invoke-Main -Action Detect -Settings (New-Settings -Scope user -Target '1.0')
        $result.Output | Should -BeNullOrEmpty
        $result.ExitCode | Should -Be 0
        Test-FakeStarted | Should -BeFalse
    }
}

Describe 'Requirement' {
    BeforeAll {
        Mock Test-RunningAsSystem { $false }
        Mock Find-Winget { $script:Fake }
    }

    It 'says present when the package is listed' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        $result = Invoke-Main -Action Requirement -Settings (New-Settings)
        $result.Output | Should -Be 'present'
        $result.ExitCode | Should -Be 0
    }

    It 'says present for an Id winget cut with an ellipsis' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-truncated.txt')
        $settings = New-Settings
        $settings.package_id = $script:VCRedist
        (Invoke-Main -Action Requirement -Settings $settings).Output | Should -Be 'present'
    }

    It 'says present for a version winget only approximates' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-approx.txt')
        $settings = New-Settings
        $settings.package_id = 'Mozilla.Firefox'
        (Invoke-Main -Action Requirement -Settings $settings).Output | Should -Be 'present'
    }

    It 'says absent when the package is not listed' {
        foreach ($code in @(0, $script:NoApplicationsFound)) {
            Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-none.txt') -ExitCode $code
            $result = Invoke-Main -Action Requirement -Settings (New-Settings)
            $result.Output | Should -Be 'absent' -Because $code
            $result.ExitCode | Should -Be 0 -Because $code
        }
    }

    It 'says absent for the user scope as SYSTEM, without starting winget' {
        Mock Test-RunningAsSystem { $true }
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        (Invoke-Main -Action Requirement -Settings (New-Settings -Scope user)).Output | Should -Be 'absent'
        Should -Invoke Find-Winget -Times 0 -Exactly
        Test-FakeStarted | Should -BeFalse
    }

    It 'says present when winget fails' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode $script:SourceDataMissing
        $result = Invoke-Main -Action Requirement -Settings (New-Settings)
        $result.Output | Should -Be 'present'
        $result.ExitCode | Should -Be 0
    }

    It 'says present when winget list does not finish in time' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = $null; Lines = [string[]]@(); TimedOut = $true } } -ParameterFilter { $Arguments[0] -eq 'list' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'list' }
        (Invoke-Main -Action Requirement -Settings (New-Settings)).Output | Should -Be 'present'
    }

    It 'says present when winget is missing or too old' {
        Mock Find-Winget { $null }
        (Invoke-Main -Action Requirement -Settings (New-Settings)).Output | Should -Be 'present'
        Mock Find-Winget { $script:Fake }
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.4.0' -Output (Join-Path $script:Fixtures 'list-none.txt')
        (Invoke-Main -Action Requirement -Settings (New-Settings)).Output | Should -Be 'present'
    }
}

Describe 'An error nobody expected' {
    BeforeAll { Mock Find-UsableWinget { throw 'unexpected' } }

    It 'exits 1 in Install, prints nothing in Detect, present in Requirement' {
        $install = Invoke-Main -Action Install -Settings (New-Settings)
        $install.ExitCode | Should -Be 1
        $detect = Invoke-Main -Action Detect -Settings (New-Settings)
        $detect.Output | Should -BeNullOrEmpty
        $detect.ExitCode | Should -Be 0
        $requirement = Invoke-Main -Action Requirement -Settings (New-Settings)
        $requirement.Output | Should -Be 'present'
        $requirement.ExitCode | Should -Be 0
    }
}

Describe 'Reading the installed version' {
    It 'reads the version after the Id, ignoring case' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'list-found.txt')
        Get-InstalledVersion -WingetPath $script:Fake -Id 'git.git' -Scope machine -TimeoutSeconds 30 | Should -Be '2.45.2'
    }

    It 'gives ? for an approximate version' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'list-approx.txt')
        Get-InstalledVersion -WingetPath $script:Fake -Id 'Mozilla.Firefox' -Scope machine -TimeoutSeconds 30 | Should -Be '?'
        $greater = New-TextFile -Text ("Name Id Version Source`r`n" + ('-' * 30) + "`r`nTool Contoso.Tool >2.0 winget`r`n")
        Set-WingetFake -Folder $script:FakeFolder -Output $greater
        Get-InstalledVersion -WingetPath $script:Fake -Id 'Contoso.Tool' -Scope machine -TimeoutSeconds 30 | Should -Be '?'
    }

    It 'gives nothing when no row holds the Id' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'list-none.txt') -ExitCode $script:NoApplicationsFound
        Get-InstalledVersion -WingetPath $script:Fake -Id 'Git.Git' -Scope machine -TimeoutSeconds 30 | Should -BeNullOrEmpty
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'list-found.txt')
        Get-InstalledVersion -WingetPath $script:Fake -Id 'Other.Package' -Scope machine -TimeoutSeconds 30 | Should -BeNullOrEmpty
    }

    It 'keeps a listed row whatever the exit code' {
        Set-WingetFake -Folder $script:FakeFolder -Output (Join-Path $script:Fixtures 'list-found.txt') -ExitCode $script:SourceDataMissing
        Get-InstalledVersion -WingetPath $script:Fake -Id 'Git.Git' -Scope machine -TimeoutSeconds 30 | Should -Be '2.45.2'
    }

    It 'throws when winget fails without a row, or does not finish' {
        Set-WingetFake -Folder $script:FakeFolder -ExitCode $script:SourceDataMissing
        { Get-InstalledVersion -WingetPath $script:Fake -Id 'Git.Git' -Scope machine -TimeoutSeconds 30 } | Should -Throw '*0x8A15000F*'
        Set-WingetFake -Folder $script:FakeFolder -Sleep 30
        { Get-InstalledVersion -WingetPath $script:Fake -Id 'Git.Git' -Scope machine -TimeoutSeconds 1 } | Should -Throw '*time*'
    }
}

Describe 'Scope' {
    It 'refuses the user scope only when running as SYSTEM' {
        Mock Test-RunningAsSystem { $true }
        Test-ScopeAllowed -Scope user | Should -BeFalse
        Test-ScopeAllowed -Scope machine | Should -BeTrue
        Mock Test-RunningAsSystem { $false }
        Test-ScopeAllowed -Scope user | Should -BeTrue
        Test-ScopeAllowed -Scope machine | Should -BeTrue
    }
}

Describe 'Logging' {
    BeforeAll {
        $script:SavedProgramData = $env:ProgramData
        $script:ProgramData = Join-Path $script:Work 'ProgramData'
        $script:ImeLogs = Join-Path $script:ProgramData 'Microsoft\IntuneManagementExtension\Logs'
    }
    AfterAll { $env:ProgramData = $script:SavedProgramData }
    AfterEach { $env:ProgramData = $script:SavedProgramData }

    It 'writes to the Intune log folder as SYSTEM' {
        Mock Test-RunningAsSystem { $true }
        New-Item -ItemType Directory -Path $script:ImeLogs -Force | Out-Null
        $env:ProgramData = $script:ProgramData
        $expected = Join-Path $script:ImeLogs 'IAFD-Update-git-git.log'
        Get-PackageLogFile -Slug 'git-git' | Should -Be $expected
        Clear-Log
        Write-Log 'as system'
        Read-Log -Path $expected | Should -Match '\] as system'
        Read-Log | Should -BeNullOrEmpty
    }

    It 'writes nothing as SYSTEM in an Intune log folder where a standard account can add files' {
        Mock Test-RunningAsSystem { $true }
        $open = Join-Path $script:Work 'OpenProgramData'
        $logs = Join-Path $open 'Microsoft\IntuneManagementExtension\Logs'
        New-Item -ItemType Directory -Path $logs -Force | Out-Null
        & icacls.exe $logs /grant '*S-1-5-32-545:(OI)(CI)M' /Q | Out-Null
        $env:ProgramData = $open
        Get-PackageLogFile -Slug 'git-git' | Should -Be ''
    }

    It 'writes nothing as SYSTEM to a log file that is a link' {
        Mock Test-RunningAsSystem { $true }
        $linked = Join-Path $script:Work 'LinkProgramData'
        $logs = Join-Path $linked 'Microsoft\IntuneManagementExtension\Logs'
        New-Item -ItemType Directory -Path $logs -Force | Out-Null
        $target = Join-Path $script:Work 'elsewhere.txt'
        Set-Content -LiteralPath $target -Value ''
        try { New-Item -ItemType SymbolicLink -Path (Join-Path $logs 'IAFD-Update-git-git.log') -Target $target -ErrorAction Stop | Out-Null }
        catch { Set-ItResult -Skipped -Because 'a symbolic link needs administrator rights or developer mode'; return }
        $env:ProgramData = $linked
        Get-PackageLogFile -Slug 'git-git' | Should -Be ''
    }

    It 'writes nothing as SYSTEM without the Intune log folder' {
        Mock Test-RunningAsSystem { $true }
        $env:ProgramData = Join-Path $script:Work 'NoProgramData'
        Get-PackageLogFile -Slug 'git-git' | Should -Be ''
        Clear-Log
        { Write-Log 'nowhere' } | Should -Not -Throw
        Read-Log | Should -BeNullOrEmpty
    }

    It 'writes to TEMP as the user' {
        Mock Test-RunningAsSystem { $false }
        $env:ProgramData = $script:ProgramData
        Get-PackageLogFile -Slug 'git-git' | Should -Be $script:UserLog
        Clear-Log
        Write-Log 'as user'
        Read-Log | Should -Match '\] as user'
    }

    It 'starts the log afresh past 1 MB' {
        Mock Test-RunningAsSystem { $false }
        Clear-Log
        [System.IO.File]::WriteAllText($script:UserLog, ('x' * (1MB + 1)), $script:Utf8)
        Write-Log 'fresh'
        (Get-Item -LiteralPath $script:UserLog).Length | Should -BeLessThan 1000
        Read-Log | Should -Match '\] fresh'
        Write-Log 'appended'
        Read-Log | Should -Match '(?s)fresh.*appended'
    }

    It 'never fails the script when the log cannot be written' {
        Mock Test-RunningAsSystem { $false }
        Clear-Log
        # A folder in the place of the log file.
        New-Item -ItemType Directory -Path $script:UserLog -Force | Out-Null
        try { { Write-Log 'blocked' } | Should -Not -Throw }
        finally { Remove-Item -LiteralPath $script:UserLog -Recurse -Force }
    }
}

Describe 'Running like Intune' {
    BeforeEach { Clear-Log }

    It 'installs and exits 0, in 64-bit PowerShell also when started from a 32-bit process' {
        foreach ($from32 in @($false, $true)) {
            Clear-Log
            Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
            $result = Invoke-Rendered -Path $script:UserInstallPath -Arguments @('-Mode', 'Install') -Environment @{ LOCALAPPDATA = $script:Local } -From32Bit:$from32
            $result.ExitCode | Should -Be 0 -Because "32-bit: $from32"
            (Get-FakeArgument)[0] | Should -Be 'upgrade' -Because "32-bit: $from32"
            Read-Log | Should -Match '\[Install, 64-bit\]' -Because "32-bit: $from32"
        }
    }

    It 'passes the exit code of the mapping to Intune' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode -1978334967
        (Invoke-Rendered -Path $script:UserInstallPath -Arguments @('-Mode', 'Install') -Environment @{ LOCALAPPDATA = $script:Local }).ExitCode | Should -Be 3010
    }

    It 'detects with its embedded mode and prints one line' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        $result = Invoke-Rendered -Path $script:UserDetectPath -Environment @{ LOCALAPPDATA = $script:Local }
        $result.ExitCode | Should -Be 0
        $result.Lines -join "`n" | Should -Be 'Up to date: 2.45.2'
    }

    It 'prints not even an empty line when the update is missing' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        $result = Invoke-Rendered -Path $script:UserDetectNewerPath -Environment @{ LOCALAPPDATA = $script:Local }
        $result.ExitCode | Should -Be 0
        $result.Lines.Count | Should -Be 0
    }

    It 'answers the requirement with its embedded mode' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        $result = Invoke-Rendered -Path $script:UserRequirementPath -Environment @{ LOCALAPPDATA = $script:Local }
        $result.ExitCode | Should -Be 0
        $result.Lines -join "`n" | Should -Be 'present'
    }

    It 'exits 1 in Install when there is no winget' {
        $empty = Join-Path $script:Work 'Empty'
        New-Item -ItemType Directory -Path $empty -Force | Out-Null
        $result = Invoke-Rendered -Path $script:UserInstallPath -Arguments @('-Mode', 'Install') -Environment @{ LOCALAPPDATA = $empty }
        $result.ExitCode | Should -Be 1
        $result.Lines -join "`n" | Should -BeNullOrEmpty
    }
}

Describe 'Update script quality' {
    It 'passes analysis' {
        $problems = @(Invoke-ScriptAnalyzer -Path $script:InstallPath -Severity Error)
        ($problems | ForEach-Object { "$($_.Line): $($_.RuleName) $($_.Message)" }) -join "`n" | Should -BeNullOrEmpty
    }

    It 'is Windows PowerShell in ASCII, with one settings line' {
        $tokens = $null
        $errors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile($script:InstallPath, [ref]$tokens, [ref]$errors)
        @($errors).Count | Should -Be 0
        $bytes = [System.IO.File]::ReadAllBytes($script:InstallPath)
        # The byte order mark first, then ASCII only.
        @($bytes | Select-Object -Skip 3 | Where-Object { $_ -gt 0x7E }).Count | Should -Be 0
        @(Select-String -LiteralPath $script:InstallPath -Pattern '^\s*\$ConfigBase64\s*=').Count | Should -Be 1
    }
}
