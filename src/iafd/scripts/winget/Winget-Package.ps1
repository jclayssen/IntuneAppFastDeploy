# Functions shared by the scripts that act on one winget package on the device
# (Update-WingetPackage.ps1, Install-WingetPackage.ps1). Pasted by the tool in place of
# their include line (WINGET-PACKAGE), placed below the one of Winget-Common.ps1. They read
# these variables of the script: $Config (its settings: slug), $Mode, $LogPrefix (the
# start of the log file name), $MaxLogBytes and $QueryTimeoutSeconds.

function Test-OnlyTrustedCanAdd {
    # Whether only SYSTEM, the Administrators, TrustedInstaller and the account running
    # this script own this folder and can add files to it, delete them or change its
    # rights (rights that only apply to what will be created inside do not count).
    param([string]$Folder)
    $trusted = @('S-1-5-18', 'S-1-5-32-544', 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464',
        [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
    $acl = Get-Acl -LiteralPath $Folder
    if ($trusted -notcontains $acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value) { return $false }
    $rights = [System.Security.AccessControl.FileSystemRights]
    $mask = [long]($rights::WriteData -bor $rights::DeleteSubdirectoriesAndFiles -bor $rights::ChangePermissions -bor $rights::TakeOwnership)
    $mask = $mask -bor 0x10000000 -bor 0x40000000 # GENERIC_ALL, GENERIC_WRITE
    $inheritOnly = [System.Security.AccessControl.PropagationFlags]::InheritOnly
    foreach ($rule in $acl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -ne 'Allow') { continue }
        if (($rule.PropagationFlags -band $inheritOnly) -eq $inheritOnly) { continue }
        if ($trusted -contains $rule.IdentityReference.Value) { continue }
        if (([long]$rule.FileSystemRights -band $mask) -ne 0) { return $false }
    }
    return $true
}

function Get-PackageLogFile {
    # The log file: as SYSTEM only in the Intune log folder, and only when no standard
    # account can add a file there and the log is not a link; as the user only in the
    # user's own TEMP. '' when there is no such folder (no log). Never C:\Windows\Temp,
    # where a standard account could plant a link SYSTEM would follow.
    param([string]$Slug)
    $folder = $env:TEMP
    $system = Test-RunningAsSystem
    if ($system) {
        if ([string]::IsNullOrWhiteSpace($env:ProgramData)) { return '' }
        $folder = Join-Path $env:ProgramData 'Microsoft\IntuneManagementExtension\Logs'
    }
    if ([string]::IsNullOrWhiteSpace($folder) -or -not [System.IO.Path]::IsPathRooted($folder)) { return '' }
    if (-not (Test-Path -LiteralPath $folder -PathType Container)) { return '' }
    $file = Join-Path $folder ($LogPrefix + $Slug + '.log')
    if ($system) {
        try {
            if (-not (Test-OnlyTrustedCanAdd -Folder $folder)) { return '' }
            $reparse = [System.IO.FileAttributes]::ReparsePoint
            foreach ($path in @($folder, $file)) {
                $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
                if ($null -ne $item -and ($item.Attributes -band $reparse) -eq $reparse) { return '' }
            }
        }
        catch { return '' }   # rights that cannot be read: no log
    }
    return $file
}

function Write-Log {
    # One line in the log; logging never makes the script fail.
    param([string]$Message)
    try {
        $file = Get-PackageLogFile -Slug ([string]$Config.slug)
        if ($file -eq '') { return }
        $bits = [System.IntPtr]::Size * 8
        $line = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' [' + $Mode + ', ' + $bits + '-bit] ' + $Message
        $item = Get-Item -LiteralPath $file -ErrorAction SilentlyContinue
        if ($null -ne $item -and $item.Length -gt $MaxLogBytes) {
            Set-Content -LiteralPath $file -Value $line -ErrorAction Stop
            return
        }
        Add-Content -LiteralPath $file -Value $line -ErrorAction Stop
    }
    catch {
        $null = $_
    }
}

function Test-ScopeAllowed {
    # False for the user scope while running as SYSTEM: winget would update SYSTEM's own
    # profile, never the user's.
    param([string]$Scope)
    return -not ($Scope -eq 'user' -and (Test-RunningAsSystem))
}

function New-PackageResult {
    # What a mode ends with: the line to print ($null for none) and the exit code.
    param([object]$Output = $null, [int]$ExitCode = 0)
    return [pscustomobject]@{ Output = $Output; ExitCode = $ExitCode }
}

function Find-UsableWinget {
    # The path of a winget recent enough (Test-WingetSupported), or $null, logging why.
    param([string]$Scope)
    $path = Find-Winget -Scope $Scope
    if ($null -eq $path) { Write-Log ('winget not found for the ' + $Scope + ' scope'); return $null }
    try { $run = Invoke-Winget -Path $path -Arguments @('--version') -Scope $Scope -TimeoutSeconds $QueryTimeoutSeconds }
    catch { Write-Log ('winget could not start: ' + $_.Exception.Message); return $null }
    if ($run.TimedOut) { Write-Log 'winget --version did not answer'; return $null }
    $version = Read-WingetVersion -Lines $run.Lines
    if ($null -eq $version) {
        Write-Log ('winget version unreadable, exit code ' + (Format-ExitCode -Code ([int]$run.ExitCode)))
        return $null
    }
    if (-not (Test-WingetSupported -Version $version)) { Write-Log ('winget ' + $version + ' is too old'); return $null }
    Write-Log ('winget ' + $version + ': ' + $path)
    return $path
}

function Test-ListedId {
    # Whether a word of a row is the Id, ignoring case: the Id itself, or the Id cut by
    # winget with an ellipsis (U+2026), when the Id starts with the text before it.
    param([string]$Word, [string]$Id)
    if ($Word -ieq $Id) { return $true }
    $ellipsis = [string][char]0x2026
    if (-not $Word.EndsWith($ellipsis, [System.StringComparison]::Ordinal) -or $Word.Length -lt 2) { return $false }
    return $Id.StartsWith($Word.Substring(0, $Word.Length - 1), [System.StringComparison]::OrdinalIgnoreCase)
}

function Read-ListedVersion {
    # The installed version of a row of "winget list": the word after the Id (the last
    # word matching it: a name may hold the Id too, the Id column comes after it); '?'
    # when winget approximates it ("< 1.2") or cut it with an ellipsis; $null when no
    # word of the row is the Id.
    param([string]$Line, [string]$Id)
    $tokens = Get-WingetToken -Line $Line
    for ($t = $tokens.Count - 2; $t -ge 0; $t--) {
        if (-not (Test-ListedId -Word $tokens[$t].Value -Id $Id)) { continue }
        $version = $tokens[$t + 1].Value
        $ordinal = [System.StringComparison]::Ordinal
        if ($version.StartsWith('<', $ordinal) -or $version.StartsWith('>', $ordinal)) { return '?' }
        if ($version.EndsWith([string][char]0x2026, $ordinal)) { return '?' }
        return $version
    }
    return $null
}

function Select-HighestVersion {
    # The highest of the versions read (Compare-WingetVersion), side-by-side installs
    # giving several rows; '?' when every one is approximate or cut; $null for none.
    param([AllowEmptyCollection()][string[]]$Versions)
    $highest = $null
    foreach ($version in $Versions) {
        if ($version -eq '?') { continue }
        if ($null -eq $highest -or (Compare-WingetVersion -A $version -B $highest) -gt 0) { $highest = $version }
    }
    if ($null -eq $highest -and @($Versions).Count -gt 0) { return '?' }
    return $highest
}

function Get-InstalledVersion {
    # The installed version winget lists for the Id (Read-ListedVersion, the highest when
    # several rows hold it), '?' when it only approximates or cuts it, $null when no row
    # holds the Id. Rows are kept whatever the exit code; without one, an exit code other
    # than 0 or NO_APPLICATIONS_FOUND, or a time-out, throws.
    param(
        [Parameter(Mandatory = $true)][string]$WingetPath,
        [Parameter(Mandatory = $true)][string]$Id,
        [Parameter(Mandatory = $true)][ValidateSet('machine', 'user')][string]$Scope,
        [int]$TimeoutSeconds = $QueryTimeoutSeconds
    )
    $arguments = @('list', '--id', $Id, '--exact', '--scope', $Scope, '--source', 'winget', '--accept-source-agreements', '--disable-interactivity')
    $run = Invoke-Winget -Path $WingetPath -Arguments $arguments -Scope $Scope -TimeoutSeconds $TimeoutSeconds
    if ($run.TimedOut) { throw 'winget list did not finish in time' }
    $lines = @(ConvertTo-CleanLine -Lines $run.Lines)
    $layout = Get-WingetLayout -Lines $lines
    $versions = @()
    if ($null -ne $layout) {
        for ($i = $layout.First; $i -lt $lines.Count; $i++) {
            if ([string]::IsNullOrWhiteSpace($lines[$i])) { break }
            $version = Read-ListedVersion -Line $lines[$i] -Id $Id
            if ($null -ne $version) { $versions += $version }
        }
    }
    if ($versions.Count -gt 0) { return Select-HighestVersion -Versions $versions }
    # 0x8A150014 NO_APPLICATIONS_FOUND (winget-cli returnCodes.md): nothing installed.
    if ($run.ExitCode -eq 0 -or $run.ExitCode -eq 0x8A150014) { return $null }
    throw ('winget list failed: ' + (Format-ExitCode -Code ([int]$run.ExitCode)))
}

function Test-AtTarget {
    # Whether an installed version (Get-InstalledVersion) is the target or later; a version
    # winget only approximates or cuts ('?') is not, nor no version at all.
    param([AllowEmptyString()][string]$Version, [string]$Target)
    if ([string]::IsNullOrEmpty($Version) -or $Version -eq '?') { return $false }
    return ((Compare-WingetVersion -A $Version -B $Target) -ge 0)
}
