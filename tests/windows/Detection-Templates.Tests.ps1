# Runs the ready-made detection scripts (src/iafd/scripts/detections) on a real Windows.
#
# Each script is rendered through the real Python renderer, then either loaded with
# -Mode Library to test its functions one by one, or run like Intune runs it.
# Needs administrator rights (it writes to HKLM) and Pester 6.2 (the version pinned in CI).

BeforeAll {
    $script:Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
    $script:Python = Join-Path $script:Repo '.venv\Scripts\python.exe'
    $script:Work = Join-Path $env:TEMP ('iafd-templates-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $script:Work -Force | Out-Null
    $script:Counter = 0

    function New-Rendered {
        param([string]$Template, [hashtable]$Settings = @{})
        $script:Counter++
        $settingsPath = Join-Path $script:Work ("settings-$($script:Counter).json")
        $scriptPath = Join-Path $script:Work ("$Template-$($script:Counter).ps1")
        $Settings | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $settingsPath -Encoding UTF8
        & $script:Python -m iafd.scripttemplates $Template $settingsPath $scriptPath
        if ($LASTEXITCODE -ne 0) { throw "rendering failed with exit code $LASTEXITCODE" }
        return $scriptPath
    }

    function Invoke-Template {
        param([string]$Template, [hashtable]$Settings = @{}, [switch]$From32Bit)
        $path = New-Rendered -Template $Template -Settings $Settings
        $ErrorActionPreference = 'Continue'
        $shell = 'powershell.exe'
        # The Intune agent is a 32-bit process: this is how it would start the script.
        if ($From32Bit) { $shell = Join-Path $env:SystemRoot 'SysWOW64\WindowsPowerShell\v1.0\powershell.exe' }
        $output = & $shell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $path 2>&1
        return [pscustomobject]@{ ExitCode = $LASTEXITCODE; Output = (@($output) -join "`n") }
    }
}

AfterAll {
    Remove-Item -LiteralPath $script:Work -Recurse -Force -ErrorAction SilentlyContinue
}

Describe 'Uptime' {
    BeforeAll { . (New-Rendered -Template 'uptime') -Mode Library }

    It 'counts days from the last start, rounded to one decimal' {
        $report = Get-UptimeReport -LastBoot ([datetime]'2026-11-17T08:00:00') -Now ([datetime]'2026-11-29T20:00:00') -FastStartup $true
        $report.UptimeDays | Should -Be 12.5
        $report.LastBoot | Should -Be '2026-11-17T08:00:00'
        $report.FastStartup | Should -BeTrue
    }

    It 'leaves fast startup out when the setting cannot be read' {
        $report = Get-UptimeReport -LastBoot (Get-Date).AddHours(-2) -Now (Get-Date) -FastStartup $null
        $report.Contains('FastStartup') | Should -BeFalse
        $report.UptimeDays | Should -Be 0.1
    }

    It 'writes one line of JSON and exits 0, also from a 32-bit process' {
        foreach ($from32 in @($false, $true)) {
            $result = Invoke-Template -Template 'uptime' -From32Bit:$from32
            $result.ExitCode | Should -Be 0
            $parsed = $result.Output | ConvertFrom-Json
            $parsed.UptimeDays | Should -BeGreaterOrEqual 0
            $parsed.LastBoot | Should -Match '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$'
            $result.Output.Split("`n").Count | Should -Be 1
        }
    }
}

Describe 'Installed programs' {
    BeforeAll {
        . (New-Rendered -Template 'installed_apps' -Settings @{ names = @() }) -Mode Library
        $script:Programs = @(
            [ordered]@{ Name = 'Google Chrome'; Version = '131.0' },
            [ordered]@{ Name = '7-Zip 23.01 (x64)'; Version = '23.01' },
            [ordered]@{ Name = 'Zoom Workplace'; Version = '6.2.11' }
        )
    }

    It 'keeps every program when no name is given' {
        @(Select-Program -Programs $script:Programs -Names @()).Count | Should -Be 3
        @(Select-Program -Programs $script:Programs -Names @('', ' ')).Count | Should -Be 3
    }

    It 'keeps the programs whose name contains one of the parts, ignoring case' {
        $kept = @(Select-Program -Programs $script:Programs -Names @('CHROME', 'zoom'))
        ($kept | ForEach-Object { $_.Name }) | Should -Be @('Google Chrome', 'Zoom Workplace')
    }

    It 'writes an empty list as []' {
        Format-ProgramList -Programs @() -MaxLength 2000 | Should -Be '[]'
    }

    It 'writes a single program as a list' {
        $json = Format-ProgramList -Programs @($script:Programs[0]) -MaxLength 2000
        $json | Should -Be '[{"Name":"Google Chrome","Version":"131.0"}]'
    }

    It 'cuts the list under the limit and says how many were left out' {
        $json = Format-ProgramList -Programs $script:Programs -MaxLength 90
        $json.Length | Should -BeLessOrEqual 90
        $parsed = $json | ConvertFrom-Json
        $parsed[-1].Name | Should -Be '...'
        ($parsed.Count - 1 + $parsed[-1].Truncated) | Should -Be 3
    }

    # Writes to HKLM: needs administrator rights, as in CI.
    Context 'on the machine' {
        BeforeAll {
            $root = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'
            $script:Key = 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\IAFD-Template-Test'
            $script:Hidden = Join-Path $root 'IAFD-Template-Hidden'
            New-Item -Path $script:Key -Force | Out-Null
            New-ItemProperty -LiteralPath $script:Key -Name DisplayName -Value 'IAFD Template Probe 32' -Force | Out-Null
            New-ItemProperty -LiteralPath $script:Key -Name DisplayVersion -Value '1.2.3' -Force | Out-Null
            New-Item -Path $script:Hidden -Force | Out-Null
            New-ItemProperty -LiteralPath $script:Hidden -Name DisplayName -Value 'IAFD Template Hidden' -Force | Out-Null
            New-ItemProperty -LiteralPath $script:Hidden -Name SystemComponent -Value 1 -PropertyType DWord -Force | Out-Null
        }

        AfterAll {
            Remove-Item -LiteralPath $script:Key -Recurse -Force -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath $script:Hidden -Recurse -Force -ErrorAction SilentlyContinue
        }

        It 'reads 32-bit programs from a 32-bit process and leaves system components out' {
            $result = Invoke-Template -Template 'installed_apps' -Settings @{ names = @('IAFD Template') } -From32Bit
            $result.ExitCode | Should -Be 0
            $parsed = @($result.Output | ConvertFrom-Json)
            ($parsed | ForEach-Object { $_.Name }) | Should -Be @('IAFD Template Probe 32')
            $parsed[0].Version | Should -Be '1.2.3'
        }
    }
}

Describe 'Folder size' {
    BeforeAll {
        . (New-Rendered -Template 'folder_size' -Settings @{ paths = @('C:\') }) -Mode Library
        $script:Folder = Join-Path $script:Work 'sized'
        New-Item -ItemType Directory -Path (Join-Path $script:Folder 'sub') -Force | Out-Null
        [System.IO.File]::WriteAllBytes((Join-Path $script:Folder 'a.bin'), (New-Object byte[] 1536))
        [System.IO.File]::WriteAllBytes((Join-Path $script:Folder 'sub\b.bin'), (New-Object byte[] 512))
    }

    It 'writes sizes with a unit, in the invariant culture' {
        Format-Size -Bytes 512 | Should -Be '512 B'
        Format-Size -Bytes 2048 | Should -Be '2.0 KB'
        Format-Size -Bytes (1.5 * 1GB) | Should -Be '1.5 GB'
    }

    It 'adds the files of every subfolder' {
        Get-FolderByte -Path $script:Folder | Should -Be 2048
    }

    It 'does not follow a junction to a folder' {
        $junction = Join-Path $script:Folder 'loop'
        & cmd.exe /c mklink /J "$junction" "$script:Folder" | Out-Null
        try {
            Test-Path -LiteralPath $junction | Should -BeTrue
            Get-FolderByte -Path $script:Folder | Should -Be 2048
        } finally {
            & cmd.exe /c rmdir "$junction" | Out-Null
        }
    }

    It 'does not follow a folder given in the settings that is itself a junction, and says link' {
        $junction = Join-Path $script:Work 'root-link'
        & cmd.exe /c mklink /J "$junction" "$script:Folder" | Out-Null
        try {
            Test-Path -LiteralPath $junction -PathType Container | Should -BeTrue
            # With or without a closing backslash, as a person may type it.
            $report = Get-FolderReport -Paths @($junction, ($junction + '\'), $script:Folder)
            $report[$junction] | Should -Be 'link'
            $report[$junction + '\'] | Should -Be 'link'
            $report[$script:Folder] | Should -Be '2.0 KB'
        } finally {
            & cmd.exe /c rmdir "$junction" | Out-Null
        }
    }

    It 'says absent for a missing folder, skips empty lines and expands variables' {
        $env:IAFD_TEST_FOLDER = $script:Folder
        $report = Get-FolderReport -Paths @('%IAFD_TEST_FOLDER%', '', 'Z:\does\not\exist')
        $report['%IAFD_TEST_FOLDER%'] | Should -Be '2.0 KB'
        $report['Z:\does\not\exist'] | Should -Be 'absent'
        $report.Count | Should -Be 2
    }

    It 'writes one JSON object, one field per folder, and exits 0' {
        $result = Invoke-Template -Template 'folder_size' -Settings @{ paths = @($script:Folder) }
        $result.ExitCode | Should -Be 0
        ($result.Output | ConvertFrom-Json).$($script:Folder) | Should -Be '2.0 KB'
    }
}

Describe 'Template quality' {
    It 'has no PSScriptAnalyzer error' {
        $folder = Join-Path $script:Repo 'src\iafd\scripts\detections'
        $problems = @(Invoke-ScriptAnalyzer -Path $folder -Severity Error)
        ($problems | ForEach-Object { "$($_.ScriptName):$($_.Line): $($_.RuleName) $($_.Message)" }) -join "`n" | Should -BeNullOrEmpty
    }
}
