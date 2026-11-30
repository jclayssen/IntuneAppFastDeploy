<#
  IntuneAppFastDeploy - functions shared by the scripts that run winget on the devices.

  Not a script of its own: its text is pasted into the scripts that use it when the tool
  renders them (the winget collector, the update script), and the Pester tests dot-source
  it. It only defines functions: nothing runs when it is loaded, and nothing in it depends
  on a variable of the script around it. Runs on Windows PowerShell 5.1 (the Intune
  Management Extension); ASCII only, as Windows PowerShell reads a file without BOM in
  the ANSI code page.

    Find-Winget              where winget.exe is, for the machine (as SYSTEM) or the user
    Invoke-Winget            runs it without cmd, with a time-out that ends its process tree
    ConvertFrom-WingetOutput the rows of "winget upgrade", whatever the display language
    Resolve-TruncatedId      the full Id of a row cut with an ellipsis, from "winget export"
    Compare-WingetVersion    winget's version order, the same as the server's (winget.py)
#>

function Get-WingetArchitecture {
    # The architecture of Windows as winget's package folders name it (x64, arm64, x86),
    # also from a 32-bit process on 64-bit Windows; $null when it is none of those.
    $name = $env:PROCESSOR_ARCHITEW6432
    if ([string]::IsNullOrEmpty($name)) { $name = $env:PROCESSOR_ARCHITECTURE }
    switch ($name) {
        'AMD64' { return 'x64' }
        'ARM64' { return 'arm64' }
        'x86' { return 'x86' }
    }
    return $null
}

function Find-Winget {
    # The full path of winget.exe, or $null.
    # machine: only the App Installer package folders under WindowsApps, which only
    #   administrators and SYSTEM can change; never PATH, never a folder of the user (as
    #   SYSTEM, either would let a standard account choose what runs). The highest version
    #   for the architecture of Windows; a folder or a winget.exe that is a link is refused.
    # user: the App Execution Alias of the signed-in user.
    param(
        [Parameter(Mandatory = $true)][ValidateSet('machine', 'user')][string]$Scope,
        [string]$Root = '',
        [string]$Architecture = (Get-WingetArchitecture)
    )
    if ($Scope -eq 'user') {
        if ([string]::IsNullOrEmpty($env:LOCALAPPDATA)) { return $null }
        $alias = Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\winget.exe'
        if ([System.IO.File]::Exists($alias)) { return $alias }
        return $null
    }
    if ([string]::IsNullOrEmpty($Architecture)) { return $null }
    if ([string]::IsNullOrEmpty($Root)) {
        # The 64-bit Program Files, also from a 32-bit process (where ProgramFiles is the x86 one).
        $programFiles = $env:ProgramW6432
        if ([string]::IsNullOrEmpty($programFiles)) { $programFiles = $env:ProgramFiles }
        if ([string]::IsNullOrEmpty($programFiles)) { return $null }
        $Root = Join-Path $programFiles 'WindowsApps'
    }
    try { $folders = @(Get-ChildItem -LiteralPath $Root -Directory -Force -ErrorAction Stop) }
    catch { return $null }
    $pattern = '^Microsoft\.DesktopAppInstaller_([0-9]+(?:\.[0-9]+){1,3})_([A-Za-z0-9]+)__8wekyb3d8bbwe\z'
    $candidates = @()
    foreach ($folder in $folders) {
        if ($folder.Name -notmatch $pattern) { continue }
        if ($Matches[2] -ne $Architecture) { continue }
        $version = $null
        if (-not [version]::TryParse($Matches[1], [ref]$version)) { continue }
        $candidates += [pscustomobject]@{ Version = $version; Folder = $folder }
    }
    $link = [System.IO.FileAttributes]::ReparsePoint
    foreach ($candidate in @($candidates | Sort-Object -Property Version -Descending)) {
        if (($candidate.Folder.Attributes -band $link) -ne 0) { continue }
        $exe = Join-Path $candidate.Folder.FullName 'winget.exe'
        if (-not [System.IO.File]::Exists($exe)) { continue }
        if (([System.IO.File]::GetAttributes($exe) -band $link) -ne 0) { continue }
        return $exe
    }
    return $null
}

function Join-WingetArgument {
    # One command line from separate arguments, quoted the way programs split it again
    # (CommandLineToArgvW): what an argument holds never becomes another argument.
    param([string[]]$Arguments)
    $backslash = [char]92
    $parts = foreach ($argument in $Arguments) {
        $text = [string]$argument
        if ($text.Length -gt 0 -and $text -notmatch '[\s"]') { $text; continue }
        $builder = New-Object System.Text.StringBuilder
        [void]$builder.Append('"')
        $pending = 0
        foreach ($character in $text.ToCharArray()) {
            if ($character -eq $backslash) { $pending++; continue }
            if ($character -eq '"') {
                # Backslashes before a quote are doubled, and the quote is escaped.
                [void]$builder.Append($backslash, (2 * $pending) + 1)
                [void]$builder.Append('"')
            }
            else {
                [void]$builder.Append($backslash, $pending)
                [void]$builder.Append($character)
            }
            $pending = 0
        }
        # Backslashes before the closing quote are doubled.
        [void]$builder.Append($backslash, 2 * $pending)
        [void]$builder.Append('"')
        $builder.ToString()
    }
    return (@($parts) -join ' ')
}

function Split-WingetOutput {
    # The lines of what winget printed. Lines end with CRLF or LF; a lone CR (a spinner
    # drawing over itself) stays inside its line for ConvertTo-CleanLine.
    param([AllowEmptyString()][string]$Text)
    if ([string]::IsNullOrEmpty($Text)) { return }
    $lines = [regex]::Split($Text, '\r?\n')
    $count = $lines.Count
    if ($lines[$count - 1] -eq '') { $count-- }
    for ($i = 0; $i -lt $count; $i++) { $lines[$i] }
}

function Stop-WingetTree {
    # Ends a process and every process it started. taskkill is started directly and its
    # own messages are read here, so they never reach the output of the script.
    param([int]$ProcessId)
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = Join-Path $env:SystemRoot 'System32\taskkill.exe'
    $start.Arguments = '/T /F /PID ' + $ProcessId
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $killer = [System.Diagnostics.Process]::Start($start)
    try {
        $null = $killer.StandardOutput.ReadToEndAsync()
        $null = $killer.StandardError.ReadToEndAsync()
        $null = $killer.WaitForExit(10000)
    }
    finally { $killer.Dispose() }
}

function Invoke-Winget {
    # Runs winget and returns ExitCode (an int32: winget's own codes are negative, e.g.
    # 0x8A150001 is -1978335231), Lines (what it printed, as UTF-8) and TimedOut. Past the
    # time-out its process tree is ended, ExitCode is $null and TimedOut is $true.
    # Started directly, never through cmd: an argument is passed as it is written.
    # Throws when winget.exe is missing or cannot be started.
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [string[]]$Arguments = @(),
        [ValidateRange(1, 86400)][int]$TimeoutSeconds = 300
    )
    if (-not [System.IO.File]::Exists($Path)) { throw ('winget not found: ' + $Path) }
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $Path
    $start.Arguments = Join-WingetArgument -Arguments $Arguments
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = New-Object System.Text.UTF8Encoding($false)
    $start.StandardErrorEncoding = New-Object System.Text.UTF8Encoding($false)
    $process = [System.Diagnostics.Process]::Start($start)
    try {
        # Nothing to answer: a prompt reads the end of its input instead of waiting.
        $process.StandardInput.Close()
        # Both outputs are read while winget runs, so a full pipe never blocks it.
        $output = $process.StandardOutput.ReadToEndAsync()
        $null = $process.StandardError.ReadToEndAsync()
        $timedOut = -not $process.WaitForExit($TimeoutSeconds * 1000)
        $exitCode = $null
        if ($timedOut) {
            Stop-WingetTree -ProcessId $process.Id
            $null = $process.WaitForExit(5000)
        }
        else {
            $exitCode = $process.ExitCode
        }
        # The output ends when every process holding it has ended; a child left running
        # is not waited for more than a few seconds.
        $text = ''
        if ($output.Wait(5000)) { $text = $output.Result }
        return [pscustomobject]@{
            ExitCode = $exitCode
            Lines    = [string[]]@(Split-WingetOutput -Text $text)
            TimedOut = $timedOut
        }
    }
    finally { $process.Dispose() }
}

function ConvertTo-CleanLine {
    # Each line as a person saw it: the text after its last carriage return (a spinner or
    # a progress bar drawn over itself), without terminal escape codes (CSI colours and
    # cursor moves, OSC titles and progress), without trailing spaces.
    param([AllowEmptyString()][AllowEmptyCollection()][string[]]$Lines)
    foreach ($line in $Lines) {
        $text = [string]$line
        $cut = $text.LastIndexOf([char]13)
        if ($cut -ge 0) { $text = $text.Substring($cut + 1) }
        $text = [regex]::Replace($text, '\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)', '')
        $text.TrimEnd()
    }
}

function Get-WingetToken {
    # The words of a line, with their positions.
    param([AllowEmptyString()][string]$Line)
    return , ([regex]::Matches([string]$Line, '\S+'))
}

function Test-WingetSourceColumn {
    # Whether the rows carry a Source column: every one ends with the word winget.
    param([AllowEmptyCollection()][string[]]$Rows)
    if (@($Rows).Count -eq 0) { return $false }
    foreach ($row in $Rows) {
        $tokens = Get-WingetToken -Line $row
        if ($tokens.Count -eq 0 -or $tokens[$tokens.Count - 1].Value -ne 'winget') { return $false }
    }
    return $true
}

function ConvertFrom-UpgradeRow {
    # One row of "winget upgrade", read from the right whatever the display language:
    # [Source,] Available, Version, Id (no spaces, by winget's schema), and the rest is the
    # Name. $null when the line is not a row (a footer, a note, the header of another
    # table). Skip is set for a version winget only approximates ("< 1.2", "> 1.2") or
    # cut with an ellipsis; Truncated for an Id cut with an ellipsis (see Resolve-TruncatedId).
    param([AllowEmptyString()][string]$Line, [bool]$HasSource)
    $ellipsis = [string][char]0x2026
    $ordinal = [System.StringComparison]::Ordinal
    $tokens = Get-WingetToken -Line $Line
    $last = $tokens.Count - 1
    if ($HasSource) {
        if ($last -lt 0 -or $tokens[$last].Value -ne 'winget') { return $null }
        $last--
    }
    if ($last -lt 2) { return $null }
    $available = $tokens[$last].Value
    $installed = $tokens[$last - 1].Value
    $at = $last - 2
    # winget writes an approximate version as "< 1.2": two words.
    $before = $tokens[$at].Value
    if ($before -eq '<' -or $before -eq '>') {
        $installed = $before + ' ' + $installed
        $at--
    }
    if ($at -lt 0) { return $null }
    $skip = $false
    foreach ($version in @($installed, $available)) {
        if ($version.StartsWith('<', $ordinal) -or $version.StartsWith('>', $ordinal)) { $skip = $true }
        if ($version.EndsWith($ellipsis, $ordinal)) { $skip = $true }
    }
    $id = $tokens[$at].Value
    $truncated = $id.EndsWith($ellipsis, $ordinal)
    if ($truncated) {
        # Only the start is left: it must still be made of characters an Id may hold.
        if ($id.Substring(0, $id.Length - 1) -cnotmatch '^[^\s\\/:*?"<>|\x01-\x1f]+\z') { return $null }
    }
    elseif ($id -cnotmatch '^[^.\s\\/:*?"<>|\x01-\x1f]{1,32}(?:\.[^.\s\\/:*?"<>|\x01-\x1f]{1,32}){1,7}\z') {
        # winget's PackageIdentifier pattern, the same as winget.package_id on the server.
        return $null
    }
    return [pscustomobject]@{
        Id        = $id
        Installed = $installed
        Available = $available
        Name      = $Line.Substring(0, $tokens[$at].Index).Trim()
        Skip      = $skip
        Truncated = $truncated
    }
}

function Get-WingetTable {
    # The rows (text) of the first table: the lines after the first line of dashes, until
    # a blank line or a line that is not a row, which leaves out the footer, the notes and
    # the second table (packages that need explicit targeting). The header above the
    # dashes is never read: its words depend on the display language.
    # Lines: cleaned by ConvertTo-CleanLine.
    param([AllowEmptyCollection()][AllowEmptyString()][string[]]$Lines)
    $inTable = $false
    $first = $false
    $hasSource = $false
    foreach ($line in $Lines) {
        if (-not $inTable) {
            if ($line -match '^-{10,}$') { $inTable = $true; $first = $true }
            continue
        }
        if ([string]::IsNullOrWhiteSpace($line)) { return }
        # The first row says whether there is a Source column; every row must agree.
        if ($first) { $hasSource = Test-WingetSourceColumn -Rows @($line); $first = $false }
        if ($null -eq (ConvertFrom-UpgradeRow -Line $line -HasSource $hasSource)) { return }
        $line
    }
}

function ConvertFrom-WingetOutput {
    # The rows of "winget upgrade" as objects (see ConvertFrom-UpgradeRow), from the lines
    # Invoke-Winget returned. None when there is no table (nothing to update).
    param([AllowEmptyCollection()][AllowEmptyString()][string[]]$Lines)
    $rows = @(Get-WingetTable -Lines @(ConvertTo-CleanLine -Lines $Lines))
    $hasSource = Test-WingetSourceColumn -Rows $rows
    foreach ($row in $rows) { ConvertFrom-UpgradeRow -Line $row -HasSource $hasSource }
}

function Resolve-TruncatedId {
    # The PackageIdentifier of "winget export" (read with ConvertFrom-Json) that starts with
    # the cut Id, ignoring case; $null when none or several do.
    param([AllowEmptyString()][string]$Prefix, [object]$Export)
    $start = [string]$Prefix
    $ellipsis = [string][char]0x2026
    if ($start.EndsWith($ellipsis, [System.StringComparison]::Ordinal)) { $start = $start.Substring(0, $start.Length - 1) }
    if ($start.Length -eq 0 -or $null -eq $Export) { return $null }
    $found = @{}
    foreach ($source in @($Export.Sources)) {
        if ($null -eq $source) { continue }
        foreach ($package in @($source.Packages)) {
            if ($null -eq $package) { continue }
            $id = [string]$package.PackageIdentifier
            if (-not $id.StartsWith($start, [System.StringComparison]::OrdinalIgnoreCase)) { continue }
            $key = $id.ToLowerInvariant()
            if (-not $found.ContainsKey($key)) { $found[$key] = $id }
        }
    }
    if ($found.Count -ne 1) { return $null }
    return @($found.Values)[0]
}

function ConvertTo-WingetVersionPart {
    # One part of a version: its leading integer and the lower-case text after it,
    # "10-Beta" -> 10, "-beta". Only ASCII digits count; a number past 64 bits makes the
    # whole part text, as on the server.
    param([AllowEmptyString()][string]$Text)
    $part = ([string]$Text).Trim()
    $digits = 0
    while ($digits -lt $part.Length) {
        $code = [int]$part[$digits]
        if ($code -lt 48 -or $code -gt 57) { break }
        $digits++
    }
    [uint64]$number = 0
    if ($digits -gt 0) {
        $style = [System.Globalization.NumberStyles]::None
        $culture = [System.Globalization.CultureInfo]::InvariantCulture
        if (-not [uint64]::TryParse($part.Substring(0, $digits), $style, $culture, [ref]$number)) {
            return [pscustomobject]@{ Number = [uint64]0; Text = $part.ToLowerInvariant() }
        }
    }
    return [pscustomobject]@{ Number = $number; Text = $part.Substring($digits).ToLowerInvariant() }
}

function ConvertTo-WingetVersionPartList {
    # The parts of a version, without the trailing empty ones (1.0 equals 1). Leading
    # non-digits are dropped when a digit comes before the first dot ("v1.2", "Version 2.5").
    param([AllowEmptyString()][string]$Version)
    $text = ([string]$Version).Trim()
    $firstDigit = -1
    for ($i = 0; $i -lt $text.Length; $i++) {
        $code = [int]$text[$i]
        if ($code -ge 48 -and $code -le 57) { $firstDigit = $i; break }
    }
    $dot = $text.IndexOf([char]46)
    if ($firstDigit -ge 0 -and ($dot -lt 0 -or $firstDigit -lt $dot)) { $text = $text.Substring($firstDigit) }
    $parts = New-Object System.Collections.ArrayList
    if ($text.Length -gt 0) {
        foreach ($piece in $text.Split([char]46)) { [void]$parts.Add((ConvertTo-WingetVersionPart -Text $piece)) }
    }
    while ($parts.Count -gt 0) {
        $tail = $parts[$parts.Count - 1]
        if ($tail.Number -ne 0 -or $tail.Text.Length -ne 0) { break }
        $parts.RemoveAt($parts.Count - 1)
    }
    return , $parts.ToArray()
}

function Compare-WingetVersion {
    # -1, 0 or 1 as A is older than, equal to or newer than B, in winget's order: parts
    # split on dots, numbers compared as numbers, then the text after them, a part with
    # text ranking below the same part without ("1.0-beta" < "1.0"). Same rules and same
    # fixture as winget.compare_versions on the server.
    param([AllowEmptyString()][string]$A, [AllowEmptyString()][string]$B)
    $left = ConvertTo-WingetVersionPartList -Version $A
    $right = ConvertTo-WingetVersionPartList -Version $B
    $empty = [pscustomobject]@{ Number = [uint64]0; Text = '' }
    $count = [Math]::Max($left.Count, $right.Count)
    for ($i = 0; $i -lt $count; $i++) {
        $x = $empty
        $y = $empty
        if ($i -lt $left.Count) { $x = $left[$i] }
        if ($i -lt $right.Count) { $y = $right[$i] }
        if ($x.Number -ne $y.Number) {
            if ($x.Number -lt $y.Number) { return [int]-1 }
            return [int]1
        }
        $order = [string]::CompareOrdinal($x.Text, $y.Text)
        if ($order -eq 0) { continue }
        if ($x.Text.Length -eq 0) { return [int]1 }
        if ($y.Text.Length -eq 0) { return [int]-1 }
        if ($order -lt 0) { return [int]-1 }
        return [int]1
    }
    return [int]0
}
