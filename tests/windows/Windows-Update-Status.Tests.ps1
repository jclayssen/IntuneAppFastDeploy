# Runs the Windows Update status detection script (src/iafd/scripts/detections) on a real Windows.
#
# The script is rendered through the real Python renderer, then loaded with -Mode Library:
# its functions take their inputs as parameters, so no administrator rights and no real
# update history are needed. Needs Pester 6.2 (the version pinned in CI).

BeforeAll {
    $script:Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
    $script:Python = Join-Path $script:Repo '.venv\Scripts\python.exe'
    $script:Work = Join-Path $env:TEMP ('iafd-wu-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $script:Work -Force | Out-Null

    function New-Rendered {
        $settingsPath = Join-Path $script:Work 'settings.json'
        $scriptPath = Join-Path $script:Work 'windows_update.ps1'
        Set-Content -LiteralPath $settingsPath -Value '{}' -Encoding UTF8
        & $script:Python -m iafd.scripttemplates windows_update $settingsPath $scriptPath
        if ($LASTEXITCODE -ne 0) { throw "rendering failed with exit code $LASTEXITCODE" }
        return $scriptPath
    }

    function Invoke-Rendered {
        param([switch]$From32Bit, [string]$Path = (New-Rendered))
        $ErrorActionPreference = 'Continue'
        $shell = 'powershell.exe'
        # The Intune agent is a 32-bit process: this is how it would start the script.
        if ($From32Bit) { $shell = Join-Path $env:SystemRoot 'SysWOW64\WindowsPowerShell\v1.0\powershell.exe' }
        $output = & $shell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $Path 2>&1
        return [pscustomobject]@{ ExitCode = $LASTEXITCODE; Output = (@($output) -join "`n") }
    }

    function New-Entry {
        param([string]$Title, [datetime]$Date, [int]$ResultCode = 2)
        return [pscustomobject]@{ Title = $Title; Date = $Date; ResultCode = $ResultCode }
    }

    . (New-Rendered) -Mode Library
    $script:Now = [datetime]'2026-12-01T12:00:00'
    $script:Registry = @{ DisplayVersion = '24H2'; CurrentBuild = '26100'; UBR = 4946 }
    $script:NoReboot = @{ ComponentServicing = $false; WindowsUpdate = $false; FileRename = $false }
    $script:Service = [pscustomobject]@{ StartType = 'Manual'; Status = 'Running' }
}

AfterAll {
    Remove-Item -LiteralPath $script:Work -Recurse -Force -ErrorAction SilentlyContinue
}

Describe 'Windows Update status' {
    It 'reads the build and its revision' {
        $report = Get-UpdateStatus -Registry $script:Registry -History @() -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.DisplayVersion | Should -Be '24H2'
        $report.Build | Should -Be '26100.4946'
    }

    It 'leaves the build empty when the registry cannot be read' {
        $report = Get-UpdateStatus -Registry $null -History @() -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.DisplayVersion | Should -Be ''
        $report.Build | Should -Be ''
    }

    It 'leaves the revision out of the build when the registry has none' {
        $report = Get-UpdateStatus -Registry @{ DisplayVersion = '23H2'; CurrentBuild = '22631' } -History @() -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.Build | Should -Be '22631'
    }

    It 'finds the last cumulative update and its KB' {
        $history = @(
            (New-Entry -Title '2026-10 Cumulative Update for Windows 11 Version 24H2 (KB5044284)' -Date ([datetime]'2026-10-15T03:00:00')),
            (New-Entry -Title '2026-11 Cumulative Update for Windows 11 Version 24H2 (KB5046617)' -Date ([datetime]'2026-11-20T03:00:00')),
            (New-Entry -Title 'Security Intelligence Update for Microsoft Defender (KB2267602)' -Date ([datetime]'2026-11-30T03:00:00')),
            (New-Entry -Title '2026-11 Cumulative Update Preview (KB5050000)' -Date ([datetime]'2026-11-25T03:00:00') -ResultCode 4)
        )
        $report = Get-UpdateStatus -Registry $script:Registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.LastUpdateKB | Should -Be 'KB5046617'
        $report.LastUpdateDate | Should -Be '2026-11-20'
        $report.DaysSinceLastUpdate | Should -Be 11
        $report.LastResult | Should -Be 'Failed'
    }

    It 'finds an update by its KB and the build of the device, whatever the language' {
        $cases = @(
            @(('2026-11 Mise a jour de la pr' + [char]0xE9 + 'version (KB5132057) (26300.10075)'), '26300', 'KB5132057', '26300.10075'),
            @('2026-12 Security Update (KB5070000) (26100.7462)', '26100', 'KB5070000', '26100.7462'),
            @('2026-12 Preview Update (KB5070001) (26100.7463)', '26100', 'KB5070001', '26100.7463')
        )
        foreach ($case in $cases) {
            $registry = @{ DisplayVersion = '24H2'; CurrentBuild = $case[1]; UBR = 1 }
            $history = @((New-Entry -Title $case[0] -Date ([datetime]'2026-11-20T03:00:00')))
            $report = Get-UpdateStatus -Registry $registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
            $report.LastUpdateKB | Should -Be $case[2]
            $report.LastUpdateBuild | Should -Be $case[3]
        }
    }

    It 'does not take an update of another build, nor a Defender intelligence update' {
        $history = @(
            (New-Entry -Title '2026-12 Security Update (KB5070000) (22631.7462)' -Date ([datetime]'2026-11-20T03:00:00')),
            (New-Entry -Title 'Mise a jour de la selection disjointe pour Microsoft Defender Antivirus - 2267602 Ko (version 1.463.556.0) - Canal actuel (large)' -Date ([datetime]'2026-11-30T03:00:00')),
            (New-Entry -Title 'Security Intelligence Update for Microsoft Defender Antivirus - KB2267602 (Version 1.463.556.0)' -Date ([datetime]'2026-11-30T03:00:00'))
        )
        $report = Get-UpdateStatus -Registry $script:Registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.LastUpdateKB | Should -Be ''
        $report.LastUpdateBuild | Should -Be ''
    }

    It 'still finds an older cumulative update title that has no build' {
        $history = @(
            (New-Entry -Title '2025-06 Cumulative Update for Windows 11 Version 24H2 for x64-based Systems (KB5060000)' -Date ([datetime]'2026-11-20T03:00:00')),
            (New-Entry -Title '2026-11 Mise a jour cumulative pour Windows 11 Version 24H2 pour systemes x64 (KB5046617)' -Date ([datetime]'2026-11-10T03:00:00'))
        )
        $report = Get-UpdateStatus -Registry $script:Registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.LastUpdateKB | Should -Be 'KB5060000'
        $report.LastUpdateBuild | Should -Be ''
    }

    It 'never takes a .NET Framework update for the update of Windows' {
        $history = @(
            (New-Entry -Title 'Cumulative Update for .NET Framework 3.5 and 4.8.1 for Windows 11 Version 24H2 (KB5049622)' -Date ([datetime]'2026-11-25T03:00:00') -ResultCode 4),
            (New-Entry -Title ('Mise ' + [char]0xE0 + ' jour cumulative pour .NET Framework 3.5 et 4.8.1 pour Windows 11, version 24H2 (KB5049622)') -Date ([datetime]'2026-11-26T03:00:00') -ResultCode 4),
            (New-Entry -Title '2025-06 Cumulative Update for Windows 11 Version 24H2 for x64-based Systems (KB5060000)' -Date ([datetime]'2026-11-20T03:00:00'))
        )
        $report = Get-UpdateStatus -Registry $script:Registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.LastUpdateKB | Should -Be 'KB5060000'
        $report.LastResult | Should -Be 'Succeeded'
        $only = Get-UpdateStatus -Registry $script:Registry -History @($history[0], $history[1]) -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $only.LastUpdateKB | Should -Be ''
        $only.LastResult | Should -Be ''
    }

    It 'reads the month at the start of the title of the last update, whatever the language' {
        $cases = @(
            @('2026-11 Cumulative Update for Windows 11 Version 24H2 for x64-based Systems (KB5046617) (26100.4946)', '2026-11'),
            @(('2026-10 Mise ' + [char]0xE0 + ' jour cumulative pour Windows 11 Version 24H2 pour syst' + [char]0xE8 + 'mes x64 (KB5044284) (26100.4946)'), '2026-10'),
            @('2026-11 Security Hotpatch Update for Windows 11 Version 24H2 for x64-based Systems (KB5046700) (26100.4950)', '2026-11'),
            @('  2026-09 Cumulative Update (KB5043080) (26100.4946)', '2026-09')
        )
        foreach ($case in $cases) {
            $history = @((New-Entry -Title $case[0] -Date ([datetime]'2026-11-20T03:00:00')))
            $report = Get-UpdateStatus -Registry $script:Registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
            $report.LastUpdateMonth | Should -Be $case[1]
        }
    }

    It 'leaves the month empty when the title does not start with one' {
        $titles = @(
            'Security Update for Windows 11 Version 24H2 (KB5046617) (26100.4946)',
            '2026-13 Cumulative Update (KB5046617) (26100.4946)',
            '2026-00 Cumulative Update (KB5046617) (26100.4946)',
            '2026-111 Cumulative Update (KB5046617) (26100.4946)',
            'Update 2026-11 (KB5046617) (26100.4946)'
        )
        foreach ($title in $titles) {
            $history = @((New-Entry -Title $title -Date ([datetime]'2026-11-20T03:00:00')))
            $report = Get-UpdateStatus -Registry $script:Registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
            $report.LastUpdateKB | Should -Be 'KB5046617'
            $report.LastUpdateMonth | Should -Be ''
        }
    }

    It 'leaves the month empty when there is no last good update' {
        $failed = @((New-Entry -Title '2026-11 Cumulative Update (KB5046617) (26100.4946)' -Date ([datetime]'2026-11-20T03:00:00') -ResultCode 4))
        foreach ($entries in @($failed, @())) {
            $report = Get-UpdateStatus -Registry $script:Registry -History $entries -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
            $report.LastUpdateMonth | Should -Be ''
        }
    }

    It 'writes the KB in upper case, whatever the case of the title' {
        $history = @((New-Entry -Title '2026-12 Security Update (kb5070000) (26100.7462)' -Date ([datetime]'2026-11-20T03:00:00')))
        $report = Get-UpdateStatus -Registry $script:Registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.LastUpdateKB | Should -Be 'KB5070000'
    }

    It 'counts the days in UTC: an update of this morning is day 0, never negative' {
        $history = @((New-Entry -Title '2026-12 Security Update (KB5070000) (26100.4946)' -Date ([datetime]'2026-12-01T03:00:00')))
        $report = Get-UpdateStatus -Registry $script:Registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now ([datetime]'2026-12-01T05:00:00')
        $report.DaysSinceLastUpdate | Should -Be 0
        $report.LastUpdateDate | Should -Be '2026-12-01'
    }

    It 'says when no cumulative update is in the history' {
        $history = @((New-Entry -Title 'Security Intelligence Update (KB2267602)' -Date ([datetime]'2026-11-30T03:00:00')))
        foreach ($entries in @($history, @())) {
            $report = Get-UpdateStatus -Registry $script:Registry -History $entries -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
            $report.LastUpdateKB | Should -Be ''
            $report.LastUpdateDate | Should -Be ''
            $report.DaysSinceLastUpdate | Should -BeNullOrEmpty
        }
    }

    It 'ignores a cumulative update without a KB number' {
        $history = @((New-Entry -Title 'Cumulative Update for Windows' -Date ([datetime]'2026-11-20T03:00:00')))
        $report = Get-UpdateStatus -Registry $script:Registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.LastUpdateKB | Should -Be ''
    }

    It 'names the result of the newest cumulative update attempt: Succeeded, Failed or the code' {
        $cases = @(@(2, 'Succeeded'), @(4, 'Failed'), @(5, 'Aborted'), @(3, 'Succeeded with errors'), @(1, 'In progress'), @(0, 'Not started'), @(9, '9'))
        foreach ($case in $cases) {
            $history = @(
                (New-Entry -Title '2026-11 Cumulative Update (KB5046617)' -Date ([datetime]'2026-11-10T03:00:00')),
                (New-Entry -Title '2026-12 Cumulative Update (KB5050001)' -Date ([datetime]'2026-11-30T03:00:00') -ResultCode $case[0]),
                (New-Entry -Title 'Defender definitions (KB1)' -Date ([datetime]'2026-12-01T03:00:00') -ResultCode 4)
            )
            $report = Get-UpdateStatus -Registry $script:Registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
            $report.LastResult | Should -Be $case[1]
        }
    }

    It 'gives no result for an empty history' {
        $report = Get-UpdateStatus -Registry $script:Registry -History @() -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.LastResult | Should -Be ''
    }

    It 'detects each reboot-pending marker' {
        foreach ($marker in @('ComponentServicing', 'WindowsUpdate', 'FileRename')) {
            $reboot = @{ ComponentServicing = $false; WindowsUpdate = $false; FileRename = $false }
            $reboot[$marker] = $true
            $report = Get-UpdateStatus -Registry $script:Registry -History @() -Reboot $reboot -Service $script:Service -Now $script:Now
            $report.RebootPending | Should -BeTrue
        }
        $report = Get-UpdateStatus -Registry $script:Registry -History @() -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.RebootPending | Should -BeFalse
    }

    It 'reads the reboot markers from the values the machine holds' {
        Test-RebootPending -ComponentServicing $true -WindowsUpdate $false -FileRename $null | Should -BeTrue
        Test-RebootPending -ComponentServicing $false -WindowsUpdate $true -FileRename $null | Should -BeTrue
        Test-RebootPending -ComponentServicing $false -WindowsUpdate $false -FileRename @('\??\C:\x', '') | Should -BeTrue
        Test-RebootPending -ComponentServicing $false -WindowsUpdate $false -FileRename @('', ' ') | Should -BeFalse
        Test-RebootPending -ComponentServicing $false -WindowsUpdate $false -FileRename @() | Should -BeFalse
        Test-RebootPending -ComponentServicing $false -WindowsUpdate $false -FileRename $null | Should -BeFalse
    }

    It 'reports the Windows Update service' {
        $stopped = [pscustomobject]@{ StartType = 'Disabled'; Status = 'Stopped' }
        $report = Get-UpdateStatus -Registry $script:Registry -History @() -Reboot $script:NoReboot -Service $stopped -Now $script:Now
        $report.WuauservStartType | Should -Be 'Disabled'
        $report.WuauservStatus | Should -Be 'Stopped'
        $report = Get-UpdateStatus -Registry $script:Registry -History @() -Reboot $script:NoReboot -Service $null -Now $script:Now
        $report.WuauservStartType | Should -Be 'Missing'
        $report.WuauservStatus | Should -Be 'Missing'
    }

    It 'has exactly the documented keys, in order' {
        $report = Get-UpdateStatus -Registry $script:Registry -History @() -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        @($report.Keys) | Should -Be @('DisplayVersion', 'Build', 'LastUpdateKB', 'LastUpdateDate', 'LastUpdateMonth', 'LastUpdateBuild', 'DaysSinceLastUpdate', 'RebootPending', 'WuauservStartType', 'WuauservStatus', 'LastResult', 'HotpatchEnrolled', 'VbsRunning')
    }

    It 'reads the history through a reader, and a COM failure gives an empty history' {
        $com = [pscustomobject]@{ Title = 'X (KB1)'; Date = [datetime]'2026-11-01'; ResultCode = 2 }
        @(Get-UpdateHistory -Reader { throw 'COM is not available' }).Count | Should -Be 0
        @(Get-UpdateHistory -Reader { , @($com) }).Count | Should -Be 1
        @(Get-UpdateHistory -Reader { $null }).Count | Should -Be 0
    }

    It 'still gives a valid report when the history could not be read' {
        $history = @(Get-UpdateHistory -Reader { throw 'COM is not available' })
        $report = Get-UpdateStatus -Registry $script:Registry -History $history -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $report.LastUpdateKB | Should -Be ''
        $report.Build | Should -Be '26100.4946'
    }

    It 'reads VBS as running only when the status is 2' {
        Get-VbsRunning -Reader { [pscustomobject]@{ VirtualizationBasedSecurityStatus = 2 } } | Should -BeTrue
        Get-VbsRunning -Reader { [pscustomobject]@{ VirtualizationBasedSecurityStatus = 1 } } | Should -BeFalse
        Get-VbsRunning -Reader { [pscustomobject]@{ VirtualizationBasedSecurityStatus = 0 } } | Should -BeFalse
    }

    It 'leaves VBS unknown when Windows does not say' {
        $null -eq (Get-VbsRunning -Reader { throw 'no WMI' }) | Should -BeTrue
        $null -eq (Get-VbsRunning -Reader { $null }) | Should -BeTrue
    }

    It 'reads hotpatch enrolment from AllowRebootlessUpdates' {
        Get-HotpatchEnrolled -Reader { 1 } | Should -BeTrue
        Get-HotpatchEnrolled -Reader { 0 } | Should -BeFalse
    }

    It 'leaves hotpatch unknown when the value is absent or unreadable' {
        $null -eq (Get-HotpatchEnrolled -Reader { $null }) | Should -BeTrue
        $null -eq (Get-HotpatchEnrolled -Reader { throw 'denied' }) | Should -BeTrue
    }

    It 'reports hotpatch and VBS after LastResult' {
        $report = Get-UpdateStatus -Registry $script:Registry -History @() -Reboot $script:NoReboot -Service $script:Service -Now $script:Now -Hotpatch $true -Vbs $false
        $report.HotpatchEnrolled | Should -BeTrue
        $report.VbsRunning | Should -BeFalse
        $keys = @($report.Keys)
        $keys.IndexOf('HotpatchEnrolled') | Should -Be ($keys.IndexOf('LastResult') + 1)
        $keys.IndexOf('VbsRunning') | Should -Be ($keys.IndexOf('LastResult') + 2)
    }

    It 'writes an unknown hotpatch or VBS as null in the JSON' {
        $report = Get-UpdateStatus -Registry $script:Registry -History @() -Reboot $script:NoReboot -Service $script:Service -Now $script:Now -Hotpatch $null -Vbs $null
        $json = Format-Status -Report $report
        $json | Should -Match '"HotpatchEnrolled":null'
        $json | Should -Match '"VbsRunning":null'
    }

    It 'does not call the real readers when loaded as a library' {
        $text = Get-Content -LiteralPath (New-Rendered) -Raw
        foreach ($reader in 'Read-Machine', 'Read-HotpatchPolicy', 'Read-DeviceGuard') {
            $text = $text.Replace("function $reader {", "function $reader {`n    throw 'called'")
        }
        $path = Join-Path $script:Work 'guarded.ps1'
        Set-Content -LiteralPath $path -Value $text -Encoding UTF8
        { . $path -Mode Library } | Should -Not -Throw
    }

    It 'writes one line of JSON from the report' {
        $report = Get-UpdateStatus -Registry $script:Registry -History @() -Reboot $script:NoReboot -Service $script:Service -Now $script:Now
        $json = Format-Status -Report $report
        $json | Should -Not -Match '[\r\n]'
        ($json | ConvertFrom-Json).Build | Should -Be '26100.4946'
        $json.Length | Should -BeLessThan 2000
    }

    It 'writes one line of JSON under 2000 characters and exits 0, also from a 32-bit process' {
        foreach ($from32 in @($false, $true)) {
            $result = Invoke-Rendered -From32Bit:$from32
            $result.ExitCode | Should -Be 0
            $result.Output.Split("`n").Count | Should -Be 1
            $result.Output.Length | Should -BeLessThan 2000
            $parsed = $result.Output | ConvertFrom-Json
            $parsed.Build | Should -Match '^\d+(\.\d+)?$'
            $parsed.RebootPending | Should -BeOfType [bool]
        }
    }

    It 'reports an error as {"Error":...} and still exits 0' {
        $broken = (Get-Content -LiteralPath (New-Rendered) -Raw).Replace('function Get-UpdateStatus {', "function Get-UpdateStatus {`n    throw 'boom'")
        $path = Join-Path $script:Work 'broken.ps1'
        Set-Content -LiteralPath $path -Value $broken -Encoding UTF8
        $result = Invoke-Rendered -Path $path
        $result.ExitCode | Should -Be 0
        ($result.Output | ConvertFrom-Json).Error | Should -Be 'boom'
    }

    It 'passes analysis' {
        $path = Join-Path $script:Repo 'src\iafd\scripts\detections\Get-WindowsUpdateStatus.ps1'
        $problems = @(Invoke-ScriptAnalyzer -Path $path -Severity Error)
        ($problems | ForEach-Object { "$($_.Line): $($_.RuleName) $($_.Message)" }) -join "`n" | Should -BeNullOrEmpty
    }
}
