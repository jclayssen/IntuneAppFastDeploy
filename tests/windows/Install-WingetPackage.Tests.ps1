# Runs the install script (src/iafd/scripts/Install-WingetPackage.ps1) on a real Windows.
#
# The script is rendered through the real Python renderer (python -m iafd.wingetapp),
# which pastes the shared winget functions in, then either loaded with -Mode Library or
# run like Intune runs it. winget is the fake of WingetFake.ps1 replaying the synthetic
# fixtures (tests/windows/fixtures/winget). Needs Pester 6.2 and the project's .venv; no
# administrator rights: running as SYSTEM is pretended by mocking Test-RunningAsSystem.
# The functions it shares with the update script (Winget-Package.ps1) are tested there.

BeforeAll {
    $script:Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
    $script:Python = Join-Path $script:Repo '.venv\Scripts\python.exe'
    . (Join-Path $PSScriptRoot 'WingetFake.ps1')
    $script:Fixtures = Join-Path $PSScriptRoot 'fixtures\winget'
    $script:Work = Join-Path $env:TEMP ('iafd-install-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $script:Work -Force | Out-Null
    $script:Work = Get-LongPath -Path $script:Work
    $script:Counter = 0
    # winget's own exit codes, as the int32 a process returns (winget-cli returnCodes.md).
    $script:NoApplicationsFound = -1978335212   # 0x8A150014
    $script:PackageAlreadyInstalled = -1978335135   # 0x8A150061
    $script:InstallAlreadyInstalled = -1978334963   # 0x8A15010D
    $script:UpdateNotApplicable = -1978335189   # 0x8A15002B
    $script:SourceDataMissing = -1978335217     # 0x8A15000F

    function New-Rendered {
        param([string]$Scope, [string]$Mode, [string]$Target = '2.45.2')
        $script:Counter++
        $settingsPath = Join-Path $script:Work ("settings-$($script:Counter).json")
        $scriptPath = Join-Path $script:Work ("install-$($script:Counter).ps1")
        @{ package_id = 'Git.Git'; scope = $Scope; target = $Target } | ConvertTo-Json | Set-Content -LiteralPath $settingsPath -Encoding UTF8
        & $script:Python -m iafd.wingetapp $settingsPath $Mode $scriptPath
        if ($LASTEXITCODE -ne 0) { throw "rendering failed with exit code $LASTEXITCODE" }
        return $scriptPath
    }

    function New-Settings {
        param([string]$Scope = 'machine', [string]$Target = '2.45.2', [string]$Locale = '', [int]$Timeout = 60)
        return [pscustomobject]@{ package_id = 'Git.Git'; scope = $Scope; target = $Target; slug = 'git-git'; timeout_seconds = $Timeout; locale = $Locale }
    }

    function Get-FakeArgument {
        return @([System.IO.File]::ReadAllLines((Join-Path $script:FakeFolder 'arguments.txt')))
    }

    function Test-FakeStarted {
        return (Test-Path -LiteralPath (Join-Path $script:FakeFolder 'arguments.txt'))
    }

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
            if ($From32Bit) { $shell = Join-Path $env:SystemRoot 'SysWOW64\WindowsPowerShell\v1.0\powershell.exe' }
            $output = & $shell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $Path 2>&1
            return [pscustomobject]@{ ExitCode = $LASTEXITCODE; Lines = @($output | ForEach-Object { [string]$_ }) }
        }
        finally {
            foreach ($name in $saved.Keys) { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
        }
    }

    $script:InstallPath = New-Rendered -Scope 'machine' -Mode 'Install'
    $script:UserInstallPath = New-Rendered -Scope 'user' -Mode 'Install'
    $script:UserDetectPath = New-Rendered -Scope 'user' -Mode 'Detect'
    $script:UserDetectAnyPath = New-Rendered -Scope 'user' -Mode 'Detect' -Target ''
    $script:UserDetectNewerPath = New-Rendered -Scope 'user' -Mode 'Detect' -Target '9.0'
    $script:UserUninstallPath = New-Rendered -Scope 'user' -Mode 'Uninstall'
    . $script:InstallPath -Mode Library
    ${function:Invoke-RealWinget} = ${function:Invoke-Winget}

    $script:Local = Join-Path $script:Work 'Local'
    $script:FakeFolder = Join-Path $script:Local 'Microsoft\WindowsApps'
    $script:Fake = New-WingetFake -Folder $script:FakeFolder

    $script:SavedTemp = $env:TEMP
    $script:Temp = Join-Path $script:Work 'temp'
    New-Item -ItemType Directory -Path $script:Temp -Force | Out-Null
    $env:TEMP = $script:Temp
    $script:UserLog = Join-Path $script:Temp 'IAFD-Winget-git-git.log'

    function Read-Log {
        if (-not (Test-Path -LiteralPath $script:UserLog)) { return '' }
        return [System.IO.File]::ReadAllText($script:UserLog)
    }

    function Clear-Log {
        if (Test-Path -LiteralPath $script:UserLog) { Remove-Item -LiteralPath $script:UserLog -Force }
    }

    # The install itself answers this code, every other winget run is the real fake.
    function Set-InstallAnswer {
        param([int]$Code, [switch]$TimedOut)
        # A mock runs in its own scope: it reads the answer from the script scope.
        $script:InstallAnswer = [pscustomobject]@{ ExitCode = $Code; Lines = [string[]]@(); TimedOut = [bool]$TimedOut }
        Mock Invoke-Winget { $script:InstallAnswer } -ParameterFilter { $Arguments[0] -eq 'install' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'install' }
    }
}

AfterAll {
    $env:TEMP = $script:SavedTemp
    Remove-Item -LiteralPath $script:Work -Recurse -Force -ErrorAction SilentlyContinue
}

Describe 'Installing' {
    BeforeAll {
        Mock Test-RunningAsSystem { $false }
        Mock Find-Winget { $script:Fake }
    }
    BeforeEach { Clear-Log }

    It 'runs winget install with each argument apart, and exits 0 on success' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode 0
        $result = Invoke-Main -Action Install -Settings (New-Settings -Target '')
        $result.ExitCode | Should -Be 0
        $expected = @('install', '--id', 'Git.Git', '--exact', '--scope', 'machine', '--source', 'winget', '--silent',
            '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
        (Get-FakeArgument) -join "`n" | Should -Be ($expected -join "`n")
    }

    It 'asks winget for the language of the settings' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        (Invoke-Main -Action Install -Settings (New-Settings -Target '' -Locale 'fr-FR')).ExitCode | Should -Be 0
        (Get-FakeArgument)[-2..-1] -join ' ' | Should -Be '--locale fr-FR'
    }

    It 'exits 0 when winget says the package is there (<Name>) at the target' -ForEach @(
        @{ Name = 'PACKAGE_ALREADY_INSTALLED'; Code = -1978335135 }
        @{ Name = 'INSTALL_ALREADY_INSTALLED'; Code = -1978334963 }
        @{ Name = 'UPDATE_NOT_APPLICABLE'; Code = -1978335189 }
    ) {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        Set-InstallAnswer -Code $Code
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 0
        (Get-FakeArgument)[0] | Should -Be 'list'
        Read-Log | Should -Match 'already installed: 2\.45\.2'
    }

    It 'exits 1 when winget says the package is there but below the target' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        Set-InstallAnswer -Code $script:UpdateNotApplicable
        (Invoke-Main -Action Install -Settings (New-Settings -Target '2.47.1')).ExitCode | Should -Be 1
        Read-Log | Should -Match 'not installed: 2\.45\.2 is below 2\.47\.1'
    }

    It 'exits 1 when winget says the package is there but does not list it' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-none.txt') -ExitCode $script:NoApplicationsFound
        Set-InstallAnswer -Code $script:PackageAlreadyInstalled
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        Read-Log | Should -Match 'winget lists no installed version'
    }

    It 'exits 1 when winget says the package is there but winget list fails' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode $script:SourceDataMissing
        Set-InstallAnswer -Code $script:PackageAlreadyInstalled
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        Read-Log | Should -Match 'installed version not checked'
    }

    It 'maps <Name> to <Expected>' -ForEach @(
        @{ Name = 'INSTALL_REBOOT_REQUIRED_TO_FINISH'; Code = -1978334967; Expected = 3010 }
        @{ Name = 'INSTALL_REBOOT_REQUIRED_FOR_INSTALL'; Code = -1978334966; Expected = 3010 }
        @{ Name = 'INSTALL_REBOOT_INITIATED'; Code = -1978334965; Expected = 1641 }
        @{ Name = 'INSTALL_PACKAGE_IN_USE'; Code = -1978334975; Expected = 1618 }
        @{ Name = 'INSTALL_PACKAGE_IN_USE_BY_APPLICATION'; Code = -1978334959; Expected = 1618 }
        @{ Name = 'INSTALL_INSTALL_IN_PROGRESS'; Code = -1978334974; Expected = 1618 }
        @{ Name = 'INSTALL_FILE_IN_USE'; Code = -1978334973; Expected = 1618 }
        @{ Name = 'SOURCE_DATA_MISSING'; Code = -1978335217; Expected = 1 }
    ) {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode $Code
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be $Expected
        ConvertTo-IntuneExitCode -WingetCode $Code -TimedOut $false | Should -Be $Expected
    }

    It 'checks the target after a success: winget may install an older version' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        Set-InstallAnswer -Code 0
        (Invoke-Main -Action Install -Settings (New-Settings -Target '2.47.1')).ExitCode | Should -Be 1
        (Invoke-Main -Action Install -Settings (New-Settings -Target '2.45.2')).ExitCode | Should -Be 0
    }

    It 'exits 1 when winget finds no such package' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode $script:NoApplicationsFound
        (Invoke-Main -Action Install -Settings (New-Settings -Target '')).ExitCode | Should -Be 1
    }

    It 'asks Intune to retry (1618) when winget does not finish in time, with the time-out of the settings' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        Set-InstallAnswer -Code 0 -TimedOut
        (Invoke-Main -Action Install -Settings (New-Settings -Timeout 90)).ExitCode | Should -Be 1618
        Should -Invoke Invoke-Winget -ParameterFilter { $Arguments[0] -eq 'install' -and $TimeoutSeconds -eq 90 } -Times 1 -Exactly
        Read-Log | Should -Match 'did not finish'
    }

    It 'uses the default time-out when the settings have none' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        Set-InstallAnswer -Code 0
        $settings = New-Settings -Target ''
        $settings.PSObject.Properties.Remove('timeout_seconds')
        (Invoke-Main -Action Install -Settings $settings).ExitCode | Should -Be 0
        Should -Invoke Invoke-Winget -ParameterFilter { $Arguments[0] -eq 'install' -and $TimeoutSeconds -eq 1800 } -Times 1 -Exactly
    }

    It 'runs without the language when the settings have none' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        $settings = New-Settings -Target ''
        $settings.PSObject.Properties.Remove('locale')
        (Invoke-Main -Action Install -Settings $settings).ExitCode | Should -Be 0
        (Get-FakeArgument) -contains '--locale' | Should -BeFalse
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
    }

    It 'exits 1 on an error nobody expected' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        Mock Invoke-Winget { throw 'gone' } -ParameterFilter { $Arguments[0] -eq 'install' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'install' }
        (Invoke-Main -Action Install -Settings (New-Settings)).ExitCode | Should -Be 1
        Read-Log | Should -Match 'Error: gone'
    }
}

Describe 'Detecting' {
    BeforeAll {
        Mock Test-RunningAsSystem { $false }
        Mock Find-Winget { $script:Fake }
    }

    It 'says the package is installed at the target or later' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        (Invoke-Main -Action Detect -Settings (New-Settings)).Output | Should -Be 'Installed: 2.45.2'
    }

    It 'takes any version when there is no target' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        (Invoke-Main -Action Detect -Settings (New-Settings -Target '')).Output | Should -Be 'Installed: 2.45.2'
        Test-Wanted -Version '?' -Target '' | Should -BeTrue
        Test-Wanted -Version '?' -Target '1.0' | Should -BeFalse
        Test-Wanted -Version '' -Target '' | Should -BeFalse
    }

    It 'prints nothing on an error nobody expected' {
        Mock Get-InstalledVersion { throw 'gone' }
        (Invoke-Main -Action Detect -Settings (New-Settings)).Output | Should -BeNullOrEmpty
        Mock Find-Winget { throw 'broken' }
        (Invoke-Main -Action Detect -Settings (New-Settings)).Output | Should -BeNullOrEmpty
    }

    It 'prints nothing below the target, when not listed, or when winget fails' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        (Invoke-Main -Action Detect -Settings (New-Settings -Target '9.0')).Output | Should -BeNullOrEmpty
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-none.txt') -ExitCode $script:NoApplicationsFound
        (Invoke-Main -Action Detect -Settings (New-Settings)).Output | Should -BeNullOrEmpty
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode $script:SourceDataMissing
        (Invoke-Main -Action Detect -Settings (New-Settings)).Output | Should -BeNullOrEmpty
    }

    It 'prints nothing when winget is missing, or for the user scope as SYSTEM' {
        Mock Find-Winget { $null }
        (Invoke-Main -Action Detect -Settings (New-Settings)).Output | Should -BeNullOrEmpty
        Mock Test-RunningAsSystem { $true }
        (Invoke-Main -Action Detect -Settings (New-Settings -Scope user)).Output | Should -BeNullOrEmpty
    }
}

Describe 'Uninstalling' {
    BeforeAll {
        Mock Test-RunningAsSystem { $false }
        Mock Find-Winget { $script:Fake }
    }

    It 'runs winget uninstall with each argument apart, and exits 0 on success' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode 0
        (Invoke-Main -Action Uninstall -Settings (New-Settings)).ExitCode | Should -Be 0
        $expected = @('uninstall', '--id', 'Git.Git', '--exact', '--scope', 'machine', '--source', 'winget', '--silent',
            '--accept-source-agreements', '--disable-interactivity')
        (Get-FakeArgument) -join "`n" | Should -Be ($expected -join "`n")
    }

    It 'exits 0 when there is nothing to remove' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-none.txt') -ExitCode $script:NoApplicationsFound
        (Invoke-Main -Action Uninstall -Settings (New-Settings)).ExitCode | Should -Be 0
    }

    It 'exits 1 when winget says nothing was found but still lists it' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = $script:NoApplicationsFound; Lines = [string[]]@(); TimedOut = $false } } -ParameterFilter { $Arguments[0] -eq 'uninstall' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'uninstall' }
        (Invoke-Main -Action Uninstall -Settings (New-Settings)).ExitCode | Should -Be 1
    }

    It 'exits 1 when the removal cannot be checked' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode $script:SourceDataMissing
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = $script:NoApplicationsFound; Lines = [string[]]@(); TimedOut = $false } } -ParameterFilter { $Arguments[0] -eq 'uninstall' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'uninstall' }
        (Invoke-Main -Action Uninstall -Settings (New-Settings)).ExitCode | Should -Be 1
    }

    It 'maps a restart and a file in use like the install, and refuses the user scope as SYSTEM' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode -1978334967
        (Invoke-Main -Action Uninstall -Settings (New-Settings)).ExitCode | Should -Be 3010
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode -1978334973
        (Invoke-Main -Action Uninstall -Settings (New-Settings)).ExitCode | Should -Be 1618
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -ExitCode -1978334965
        (Invoke-Main -Action Uninstall -Settings (New-Settings)).ExitCode | Should -Be 1641
        Mock Test-RunningAsSystem { $true }
        (Invoke-Main -Action Uninstall -Settings (New-Settings -Scope user)).ExitCode | Should -Be 1
    }

    It 'exits 1 when winget is missing' {
        Mock Find-Winget { $null }
        (Invoke-Main -Action Uninstall -Settings (New-Settings)).ExitCode | Should -Be 1
    }

    It 'asks Intune to retry (1618) when winget uninstall does not finish in time' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        Mock Invoke-Winget { [pscustomobject]@{ ExitCode = $null; Lines = [string[]]@(); TimedOut = $true } } -ParameterFilter { $Arguments[0] -eq 'uninstall' }
        Mock Invoke-Winget { Invoke-RealWinget -Path $Path -Arguments $Arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds } -ParameterFilter { $Arguments[0] -ne 'uninstall' }
        (Invoke-Main -Action Uninstall -Settings (New-Settings)).ExitCode | Should -Be 1618
    }
}

Describe 'Running like Intune' {
    BeforeEach { Clear-Log }

    It 'installs and exits 0, in 64-bit PowerShell also when started from a 32-bit process' {
        foreach ($from32 in @($false, $true)) {
            Clear-Log
            # The install succeeds, then winget list shows the target.
            Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
            $result = Invoke-Rendered -Path $script:UserInstallPath -Environment @{ LOCALAPPDATA = $script:Local } -From32Bit:$from32
            $result.ExitCode | Should -Be 0 -Because "32-bit: $from32"
            (Get-FakeArgument)[0] | Should -Be 'list' -Because "32-bit: $from32"
            Read-Log | Should -Match 'winget install Git\.Git' -Because "32-bit: $from32"
            Read-Log | Should -Match '\[Install, 64-bit\]' -Because "32-bit: $from32"
        }
    }

    It 'detects with its embedded mode and prints one line, or not even an empty one' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380' -Output (Join-Path $script:Fixtures 'list-found.txt')
        (Invoke-Rendered -Path $script:UserDetectPath -Environment @{ LOCALAPPDATA = $script:Local }).Lines -join "`n" | Should -Be 'Installed: 2.45.2'
        (Invoke-Rendered -Path $script:UserDetectAnyPath -Environment @{ LOCALAPPDATA = $script:Local }).Lines -join "`n" | Should -Be 'Installed: 2.45.2'
        (Invoke-Rendered -Path $script:UserDetectNewerPath -Environment @{ LOCALAPPDATA = $script:Local }).Lines.Count | Should -Be 0
    }

    It 'uninstalls with its embedded mode' {
        Set-WingetFake -Folder $script:FakeFolder -Version 'v1.29.380'
        (Invoke-Rendered -Path $script:UserUninstallPath -Environment @{ LOCALAPPDATA = $script:Local }).ExitCode | Should -Be 0
        (Get-FakeArgument)[0] | Should -Be 'uninstall'
    }
}

Describe 'Install script quality' {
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
        @($bytes | Select-Object -Skip 3 | Where-Object { $_ -gt 0x7E }).Count | Should -Be 0
        @(Select-String -LiteralPath $script:InstallPath -Pattern '^\s*\$ConfigBase64\s*=').Count | Should -Be 1
    }
}
