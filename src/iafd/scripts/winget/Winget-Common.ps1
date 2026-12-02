<#
  IntuneAppFastDeploy - functions shared by the scripts that run winget on the devices.

  Not a script of its own: its text is pasted into the scripts that use it when the tool
  renders them (the winget collector, the update script), and the Pester tests dot-source
  it. It only defines functions: nothing runs when it is loaded, and nothing in it depends
  on a variable of the script around it. Runs on Windows PowerShell 5.1 (the Intune
  Management Extension); ASCII only, as Windows PowerShell reads a file without BOM in
  the ANSI code page.

    Find-Winget              where winget.exe is, for the machine (as SYSTEM) or the user
    Find-WingetVCLibs        the VCLibs framework winget needs, for the machine
    Invoke-Winget            runs it without cmd, with a time-out that ends its process tree,
                             and as SYSTEM (whatever the scope) with a PATH and a current
                             folder only administrators can write to
    ConvertFrom-WingetOutput the rows of "winget upgrade", whatever the display language
    Resolve-TruncatedId      the full Id of a row cut with an ellipsis, from "winget export"
    Compare-WingetVersion    winget's version order, the same as the server's (winget.py)
    Test-WingetSupported     whether a winget version is recent enough for the scripts
    Read-WingetVersion       the version "winget --version" printed
    Format-ExitCode          an exit code as winget's documentation writes it (0x8A150014)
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

function Find-PackageFile {
    # A file of the highest version of a Microsoft package installed under WindowsApps for
    # the architecture of Windows, or $null. Only those package folders are read, which only
    # administrators and SYSTEM can change; a folder or a file that is a link is refused.
    # Root: the WindowsApps folder; by default the one of the 64-bit Program Files, also
    # from a 32-bit process (where ProgramFiles is the x86 one).
    param(
        [string]$Root = '',
        [Parameter(Mandatory = $true)][string]$Package,
        [string]$Architecture,
        [Parameter(Mandatory = $true)][string]$File
    )
    if ([string]::IsNullOrEmpty($Architecture)) { return $null }
    if ([string]::IsNullOrEmpty($Root)) {
        $programFiles = $env:ProgramW6432
        if ([string]::IsNullOrEmpty($programFiles)) { $programFiles = $env:ProgramFiles }
        if ([string]::IsNullOrEmpty($programFiles)) { return $null }
        $Root = Join-Path $programFiles 'WindowsApps'
    }
    try { $folders = @(Get-ChildItem -LiteralPath $Root -Directory -Force -ErrorAction Stop) }
    catch { return $null }
    $pattern = '^' + [regex]::Escape($Package) + '_([0-9]+(?:\.[0-9]+){1,3})_([A-Za-z0-9]+)__8wekyb3d8bbwe\z'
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
        $path = Join-Path $candidate.Folder.FullName $File
        if (-not [System.IO.File]::Exists($path)) { continue }
        if (([System.IO.File]::GetAttributes($path) -band $link) -ne 0) { continue }
        return $path
    }
    return $null
}

function Find-Winget {
    # The full path of winget.exe, or $null.
    # machine: only the App Installer package folders under WindowsApps (Find-PackageFile);
    #   never PATH, never a folder of the user (as SYSTEM, either would let a standard
    #   account choose what runs).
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
    return Find-PackageFile -Root $Root -Package 'Microsoft.DesktopAppInstaller' -Architecture $Architecture -File 'winget.exe'
}

function Find-WingetVCLibs {
    # The folder of the VCLibs framework package winget depends on (VCRUNTIME140.dll and
    # the other Visual C++ libraries), found like winget itself (Find-PackageFile), or $null.
    param(
        [string]$Root = '',
        [string]$Architecture = (Get-WingetArchitecture)
    )
    $dll = Find-PackageFile -Root $Root -Package 'Microsoft.VCLibs.140.00.UWPDesktop' -Architecture $Architecture -File 'vcruntime140.dll'
    if ($null -eq $dll) { return $null }
    return [System.IO.Path]::GetDirectoryName($dll)
}

function Get-WindowsFolder {
    # The Windows folder, from Windows itself rather than from an environment variable.
    return [Environment]::GetFolderPath([Environment+SpecialFolder]::Windows)
}

function Get-WingetSearchPath {
    # The PATH winget is started with as SYSTEM. Started by its path, winget runs without
    # package identity, so Windows does not look for its DLLs (VCRUNTIME140.dll and the
    # others) in the VCLibs framework but in the current folder and every PATH folder: a
    # folder of PATH a user can write to would let that user run code as SYSTEM. Only the
    # VCLibs folder (when found), winget's own folder, System32 and Windows are kept, never
    # the PATH inherited.
    param(
        [Parameter(Mandatory = $true)][string]$WingetPath,
        [string]$Root = '',
        [string]$Architecture = (Get-WingetArchitecture)
    )
    $windows = Get-WindowsFolder
    $folders = @()
    $vclibs = Find-WingetVCLibs -Root $Root -Architecture $Architecture
    if ($null -ne $vclibs) { $folders += $vclibs }
    $folders += [System.IO.Path]::GetDirectoryName($WingetPath)
    $folders += (Join-Path $windows 'System32')
    $folders += $windows
    return ($folders -join ';')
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
    # own messages are read here, so they never reach the output of the script. When
    # taskkill cannot start, does not end within 10 seconds or fails, the process itself is
    # killed (without its children); an error then is ignored: the process may be gone.
    param([int]$ProcessId)
    $ended = $false
    try {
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
            $exited = $killer.WaitForExit(10000)
            # A taskkill that hangs is not left behind.
            if (-not $exited) { try { $killer.Kill() } catch { $null = $_ } }
            $ended = $exited -and $killer.ExitCode -eq 0
        }
        finally { $killer.Dispose() }
    }
    catch { $ended = $false }
    if ($ended) { return }
    try {
        $process = [System.Diagnostics.Process]::GetProcessById($ProcessId)
        try { $process.Kill() } finally { $process.Dispose() }
    }
    catch { $null = $_ }
}

function Test-RunningAsSystem {
    # Whether this process runs as SYSTEM (a function, so the tests can pretend it does).
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
    try { return [bool]$identity.IsSystem } finally { $identity.Dispose() }
}

function New-PrivateFolder {
    # A new folder with a random name in the temp folder, that only SYSTEM, the
    # Administrators and the account running this script can open: a standard account can
    # neither read nor change what is put in it. Returns its path; throws when it cannot be
    # made so.
    param([Parameter(Mandatory = $true)][string]$Prefix)
    $folder = Join-Path ([System.IO.Path]::GetTempPath()) ($Prefix + [guid]::NewGuid().ToString('N'))
    if ([System.IO.Directory]::Exists($folder)) { throw ('already there: ' + $folder) }
    $me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $allowed = @(@('S-1-5-18', 'S-1-5-32-544', $me) | Select-Object -Unique)
    $security = New-Object System.Security.AccessControl.DirectorySecurity
    $security.SetAccessRuleProtection($true, $false)
    $inherit = [System.Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    foreach ($sid in $allowed) {
        $identity = New-Object System.Security.Principal.SecurityIdentifier($sid)
        $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($identity, 'FullControl', $inherit, 'None', 'Allow')
        $security.AddAccessRule($rule)
    }
    $created = [System.IO.Directory]::CreateDirectory($folder, $security)
    # CreateDirectory also hands back a folder that was already there: check what is there.
    $acl = $created.GetAccessControl()
    $owner = $acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value
    $rules = @($acl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]))
    $strangers = @($rules | Where-Object { $allowed -notcontains $_.IdentityReference.Value })
    if (-not $acl.AreAccessRulesProtected -or $allowed -notcontains $owner -or $strangers.Count -gt 0) {
        throw ('not private: ' + $folder)
    }
    return $folder
}

function Invoke-Winget {
    # Runs winget and returns ExitCode (an int32: winget's own codes are negative, e.g.
    # 0x8A150001 is -1978335231), Lines (what it printed, as UTF-8) and TimedOut. Past the
    # time-out its process tree is ended, ExitCode is $null and TimedOut is $true.
    # Started directly, never through cmd: an argument is passed as it is written.
    # machine, or any scope while running as SYSTEM: with the PATH of Get-WingetSearchPath,
    # in winget's own folder, so no DLL is ever loaded as SYSTEM from a folder a user can
    # write to, and with a TEMP of its own (New-PrivateFolder), removed afterwards: SYSTEM's
    # is C:\Windows\Temp, where a standard account could reach what winget downloads there
    # before it starts it. user as the user (who gains nothing): the PATH and TEMP
    # inherited, in System32.
    # Throws when winget.exe is missing or cannot be started, or its TEMP cannot be made.
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [string[]]$Arguments = @(),
        [Parameter(Mandatory = $true)][ValidateSet('machine', 'user')][string]$Scope,
        [ValidateRange(1, 86400)][int]$TimeoutSeconds = 300
    )
    if (-not [System.IO.File]::Exists($Path)) { throw ('winget not found: ' + $Path) }
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $Path
    $start.Arguments = Join-WingetArgument -Arguments $Arguments
    $restricted = $Scope -eq 'machine' -or (Test-RunningAsSystem)
    if ($restricted) {
        $start.EnvironmentVariables['PATH'] = Get-WingetSearchPath -WingetPath $Path
        $start.WorkingDirectory = [System.IO.Path]::GetDirectoryName($Path)
    }
    else {
        $start.WorkingDirectory = Join-Path (Get-WindowsFolder) 'System32'
    }
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardErrorEncoding = New-Object System.Text.UTF8Encoding($false)
    $temp = $null
    try {
        if ($restricted) {
            $temp = New-PrivateFolder -Prefix 'iafd-winget-temp-'
            $start.EnvironmentVariables['TEMP'] = $temp
            $start.EnvironmentVariables['TMP'] = $temp
        }
        $process = [System.Diagnostics.Process]::Start($start)
    }
    catch {
        if ($null -ne $temp) { Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue }
        throw
    }
    try {
        # Nothing to answer: a prompt reads the end of its input instead of waiting.
        $process.StandardInput.Close()
        # Both outputs are read while winget runs, so a full pipe never blocks it. The
        # standard output is copied as bytes, so what came before a wait that gave up is
        # still there to decode.
        $buffer = New-Object System.IO.MemoryStream
        $copy = $process.StandardOutput.BaseStream.CopyToAsync($buffer)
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
        # is not waited for more than a few seconds, and what was copied until then is
        # kept; a copy that failed keeps what it copied too. The copy may still be
        # writing while it is read: its length is taken first, then only that many bytes
        # of its buffer are decoded (a growing buffer keeps the bytes before that length),
        # so at worst the last bytes, or half of a character, are missing (a race accepted).
        try { $null = $copy.Wait(5000) } catch { $null = $_ }
        $length = [int]$buffer.Length
        $text = (New-Object System.Text.UTF8Encoding($false)).GetString($buffer.GetBuffer(), 0, $length)
        $text = $text.TrimStart([char]0xFEFF).TrimEnd([char]0)
        return [pscustomobject]@{
            ExitCode = $exitCode
            Lines    = [string[]]@(Split-WingetOutput -Text $text)
            TimedOut = $timedOut
        }
    }
    finally {
        $process.Dispose()
        if ($null -ne $temp) { Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue }
    }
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

function Test-WingetWide {
    # Whether a line holds a character winget may draw two columns wide: anything from
    # U+1100 on, apart from the ellipsis winget itself adds when it cuts a value (one
    # column). winget pads its columns by display width, so character positions only
    # match the header's for a line without such characters.
    param([AllowEmptyString()][string]$Text)
    return ([string]$Text -cmatch '[\u1100-\u2025\u2027-\uffff]')
}

function Get-WingetColumn {
    # Where each column of a table starts, read from its header (the line above the
    # dashes): a column starts at 0 and wherever a word follows a space. Only a header of
    # 4 columns (Name, Id, Version, Available) or 5 (and Source) is used; $null otherwise,
    # or when the header starts with a space or holds a wide character.
    param([AllowEmptyString()][string]$Header)
    $text = [string]$Header
    if (Test-WingetWide -Text $text) { return $null }
    $starts = New-Object System.Collections.Generic.List[int]
    for ($i = 0; $i -lt $text.Length; $i++) {
        if ([char]::IsWhiteSpace($text, $i)) { continue }
        if ($i -eq 0 -or [char]::IsWhiteSpace($text, $i - 1)) { $starts.Add($i) }
    }
    if ($starts.Count -lt 4 -or $starts.Count -gt 5 -or $starts[0] -ne 0) { return $null }
    return , $starts.ToArray()
}

function Test-WingetId {
    # winget's PackageIdentifier pattern (the same as winget.package_id on the server), or,
    # for an Id cut with an ellipsis, a start made of characters an Id may hold.
    param([AllowEmptyString()][string]$Id)
    $text = [string]$Id
    # winget would read an Id starting with a dash as an option.
    if ($text.StartsWith('-', [System.StringComparison]::Ordinal)) { return $false }
    if ($text.EndsWith([string][char]0x2026, [System.StringComparison]::Ordinal)) {
        return ($text.Substring(0, $text.Length - 1) -cmatch '^[^\s\\/:*?"<>|\x01-\x1f]+\z')
    }
    return ($text -cmatch '^[^.\s\\/:*?"<>|\x01-\x1f]{1,32}(?:\.[^.\s\\/:*?"<>|\x01-\x1f]{1,32}){1,7}\z')
}

function ConvertTo-WingetRow {
    # A row object. Skip is set when the row cannot be trusted or acted on: a version
    # winget only approximates ("< 1.2", "> 1.2"), cut with an ellipsis or without any
    # digit, or an Id made of numbers only (a version read in the place of the Id).
    # Truncated is set for an Id cut with an ellipsis (see Resolve-TruncatedId).
    param([string]$Id, [string]$Installed, [string]$Available, [string]$Name)
    $ellipsis = [string][char]0x2026
    $ordinal = [System.StringComparison]::Ordinal
    $skip = $Id -match '^[0-9]+(?:\.[0-9]+)+\z'
    foreach ($version in @($Installed, $Available)) {
        if ($version -notmatch '[0-9]') { $skip = $true }
        if ($version.StartsWith('<', $ordinal) -or $version.StartsWith('>', $ordinal)) { $skip = $true }
        if ($version.EndsWith($ellipsis, $ordinal)) { $skip = $true }
    }
    return [pscustomobject]@{
        Id        = $Id
        Installed = $Installed
        Available = $Available
        Name      = $Name
        Skip      = $skip
        Truncated = $Id.EndsWith($ellipsis, $ordinal)
    }
}

function Read-WingetColumnRow {
    # A row cut at the column positions of the header, so a version holding a space
    # ("5.17.11 (34827)") stays whole. $null when the line does not fit those columns: a
    # value not starting at its column, a missing column, an Id that is not one, a version
    # without a digit, a source other than winget.
    param([string]$Line, [int[]]$Columns)
    $count = $Columns.Count
    if ($Line.Length -le $Columns[$count - 1]) { return $null }
    for ($c = 1; $c -lt $count; $c++) {
        $at = $Columns[$c]
        if (-not [char]::IsWhiteSpace($Line, $at - 1) -or [char]::IsWhiteSpace($Line, $at)) { return $null }
    }
    $cells = @()
    for ($c = 0; $c -lt $count; $c++) {
        $end = $Line.Length
        if ($c + 1 -lt $count) { $end = $Columns[$c + 1] }
        $cells += $Line.Substring($Columns[$c], $end - $Columns[$c]).Trim()
    }
    if ($count -eq 5 -and $cells[4] -ne 'winget') { return $null }
    if (-not (Test-WingetId -Id $cells[1])) { return $null }
    if ($cells[2] -notmatch '[0-9]' -or $cells[3] -notmatch '[0-9]') { return $null }
    return ConvertTo-WingetRow -Id $cells[1] -Installed $cells[2] -Available $cells[3] -Name $cells[0]
}

function ConvertFrom-UpgradeRow {
    # One row of "winget upgrade", whatever the display language, or $null when the line
    # is not a row (a footer, a note, the header of another table).
    # With Columns (from Get-WingetLayout) and no wide character, the row is cut at those
    # positions first. Otherwise, or when it does not fit them, it is read as words from
    # the right: [Source,] Available, Version, Id (no spaces, by winget's schema), and the
    # rest is the Name; a version holding a space then lands in the wrong place, which
    # ConvertTo-WingetRow marks Skip. Refused only when the word in the place of the Id
    # cannot be an Id: that is what ends the table at a footer.
    param([AllowEmptyString()][string]$Line, [bool]$HasSource, [int[]]$Columns = $null)
    if ($null -ne $Columns -and ($Columns.Count -eq 4 -or $Columns.Count -eq 5) -and -not (Test-WingetWide -Text $Line)) {
        $row = Read-WingetColumnRow -Line $Line -Columns $Columns
        if ($null -ne $row) { return $row }
    }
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
    $id = $tokens[$at].Value
    if (-not (Test-WingetId -Id $id)) { return $null }
    return ConvertTo-WingetRow -Id $id -Installed $installed -Available $available -Name $Line.Substring(0, $tokens[$at].Index).Trim()
}

function Get-WingetLayout {
    # Where the first table is: the index of the line after its first line of dashes
    # (First), the column starts read from the header above the dashes (Columns, $null when
    # unusable), and whether there is a Source column (HasSource: the first row ends with
    # the word winget). When the header and the first row disagree on the Source column,
    # the positions are not used. $null when there is no line of dashes.
    param([AllowEmptyCollection()][AllowEmptyString()][string[]]$Lines)
    $dashes = -1
    for ($i = 0; $i -lt $Lines.Count; $i++) {
        if ($Lines[$i] -match '^-{10,}$') { $dashes = $i; break }
    }
    if ($dashes -lt 0) { return $null }
    $columns = $null
    if ($dashes -gt 0) { $columns = Get-WingetColumn -Header $Lines[$dashes - 1] }
    $hasSource = $false
    if ($dashes + 1 -lt $Lines.Count) { $hasSource = Test-WingetSourceColumn -Rows @($Lines[$dashes + 1]) }
    if ($null -ne $columns -and (($columns.Count -eq 5) -ne $hasSource)) { $columns = $null }
    return [pscustomobject]@{ First = $dashes + 1; Columns = $columns; HasSource = $hasSource }
}

function Get-WingetTable {
    # The rows (text) of the first table: the lines after the first line of dashes, until
    # a blank line or a line that is not a row, which leaves out the footer, the notes and
    # the second table (packages that need explicit targeting). The words of the header
    # are never read (they depend on the display language), only where they start.
    # Lines: cleaned by ConvertTo-CleanLine.
    param([AllowEmptyCollection()][AllowEmptyString()][string[]]$Lines)
    $layout = Get-WingetLayout -Lines $Lines
    if ($null -eq $layout) { return }
    for ($i = $layout.First; $i -lt $Lines.Count; $i++) {
        $line = $Lines[$i]
        if ([string]::IsNullOrWhiteSpace($line)) { return }
        if ($null -eq (ConvertFrom-UpgradeRow -Line $line -HasSource $layout.HasSource -Columns $layout.Columns)) { return }
        $line
    }
}

function ConvertFrom-WingetOutput {
    # The rows of "winget upgrade" as objects (see ConvertTo-WingetRow), from the lines
    # Invoke-Winget returned. None when there is no table (nothing to update).
    param([AllowEmptyCollection()][AllowEmptyString()][string[]]$Lines)
    $clean = @(ConvertTo-CleanLine -Lines $Lines)
    $layout = Get-WingetLayout -Lines $clean
    if ($null -eq $layout) { return }
    foreach ($row in @(Get-WingetTable -Lines $clean)) {
        ConvertFrom-UpgradeRow -Line $row -HasSource $layout.HasSource -Columns $layout.Columns
    }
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

function Test-WingetSupported {
    # Whether this winget version has --disable-interactivity, which the scripts always
    # pass. The first winget-cli release with it is v1.4.3132-preview (2022-11-15): the
    # argument is absent from src/AppInstallerCLICore/Argument.cpp at the tag
    # v1.4.2161-preview and present at v1.4.3132-preview (the release notes do not name
    # it). A preview build prints "-preview" after its version, which ranks below the same
    # version without it, hence the suffix here.
    param([AllowEmptyString()][string]$Version)
    return ((Compare-WingetVersion -A $Version -B '1.4.3132-preview') -ge 0)
}

function Read-WingetVersion {
    # The version "winget --version" printed ("v1.29.380" gives 1.29.380), or $null.
    param([AllowEmptyCollection()][AllowEmptyString()][string[]]$Lines)
    foreach ($line in @(ConvertTo-CleanLine -Lines $Lines)) {
        $text = $line.Trim()
        if ($text.Length -eq 0) { continue }
        if ($text -cmatch '^[vV]?([0-9]+(?:\.[0-9]+){1,3}(?:-[0-9A-Za-z]+)?)\z') { return $Matches[1] }
        return $null
    }
    return $null
}

function Format-ExitCode {
    # An exit code or a Windows error as winget's documentation writes them: 0x and the
    # eight hexadecimal digits of the int32 (-1978335217 is 0x8A15000F).
    param([int]$Code)
    return '0x' + $Code.ToString('X8', [System.Globalization.CultureInfo]::InvariantCulture)
}
