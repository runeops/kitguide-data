# Waypoint T-011 source-health collector for Nathan's PC (Windows PowerShell 5.1 or 7).
# Read-only: opens only $env:LOCALAPPDATA\io.addonwell.desktop\changes\<job>.json (never *.brief.json)
# and <ACCOUNT>\<realm>\<Name-Surname>\SavedVariables\Wayscribe.lua for TRACKED characters only
# (the $Characters list; other character folders are never listed or opened). Prints ONE line of
# ASCII-only JSON (format waypoint-source-health-pc v1) to stdout and writes nothing. No paths in
# the output: Addonwell job ids, timestamps, addon names and versions, tracked character names and
# Wayscribe meta fields only. Release notes, URLs and *.brief.json are never read into the output.
#
# Get this script with $Characters filled from config/tracked_characters.json by running, on the box:
#     python3 -m waypoint.source_health --print-collector
# then set $WowAccount on the PC (placeholders here; never commit the real path):
$WowAccount = '<WOW>\_forever_\WTF\Account\<ACCOUNT>'
$Characters = @('<Name>-<Surname>')
#
# Saving the output: capture stdout as text and save it ON THE BOX as UTF-8, e.g.
#     /workspace/waypoint/cache/pc/source-health-<date>.json
# Never redirect to a file on the PC (no PC writes). The output is pure ASCII (non-ASCII is \uXXXX),
# so any capture encoding round-trips; a Windows PowerShell 5.1 `>` copy is UTF-16 with a BOM, which
# waypoint.source_health also accepts.
# Credential deny rule (docs/credential-deny.md, R6): $WowAccount or the changes folder denied exits 2;
# a denied changes file, realm or tracked-character path is passed over unread and reported after the
# output as ONE stderr JSON line {"skipped":[...]} (no path or name), exit 0.
Set-StrictMode -Off
$ErrorActionPreference = 'Stop'
function Fail([string]$Message) { [Console]::Error.WriteLine("source-health-collect: $Message"); exit 2 }
function Has($Object, [string]$Key) { ($null -ne $Object) -and (@($Object.PSObject.Properties.Name) -contains $Key) }

# BEGIN GENERATED DENY RULE: the $Deny lines come from waypoint/path_deny.py (python3 tests/test_ps_collector_deny.py --write-deny-block)
$DenyNames = @('.codex', '.sandbox-secrets', 'auth.json', 'cap_sid', 'config-cache.wtf', 'config.wtf', 'credentials.json')
$DenyWords = @('token', 'secret', 'credential')
$DenyTrees = @('interface/addons', 'wtf/account')
$DenyCode = 'CREDENTIAL_PATH_DENIED'
$DenyUnresolved = 'the full path could not be resolved'
# Get-DenyRule ports path_deny.path_rule: split on / and \, casefolded; listed names anywhere (each ':'
# segment, as written and without trailing dots/spaces); words except after WTF\Account or Interface\AddOns
# (a '..'-like part ends that). No I/O. Get-PathDenial = rule_for (then the resolved full path), Get-SafeRule = safe_rule.
function Get-DenyRule([string]$Path) {
    $parts = @($Path -split '[\\/]+' | Where-Object { $_ })
    $inTree = $false
    for ($i = 0; $i -lt $parts.Count; $i++) {
        $f = $parts[$i].ToUpperInvariant().ToLowerInvariant()
        foreach ($seg in $f.Split(':')) { foreach ($form in @($seg, $seg.TrimEnd(' ', '.'))) { if ($DenyNames -ccontains $form) { return "a path component equals $form" } } }
        if (-not $inTree) { foreach ($w in $DenyWords) { if ($f.Contains($w)) { return "a path component contains $w" } } }
        if ($parts[$i] -ne '.' -and -not $parts[$i].TrimEnd(' ', '.')) { $inTree = $false }
        elseif ($i + 1 -lt $parts.Count -and $DenyTrees -ccontains ($f + '/' + $parts[$i + 1].ToUpperInvariant().ToLowerInvariant())) { $inTree = $true }
    }
    $null
}
function Get-SafeRule([string]$Rule) {
    if ($Rule -ceq $DenyUnresolved) { return $Rule }
    if ($Rule -clike 'a path component equals *') { return 'a path component equals a denied name' }
    if ($Rule -clike 'a path component contains *') { return 'a path component contains a denied word' }
    'a path component is denied'
}
# Like os.path.realpath: the full path with every existing symlink or junction on it followed (40 hops at most).
function Resolve-FullPath([string]$Path) {
    $full = [IO.Path]::GetFullPath($Path)
    for ($hop = 0; $hop -lt 40; $hop++) {
        $cur = [IO.Path]::GetPathRoot($full)
        $next = $null
        foreach ($part in @($full.Substring($cur.Length).Split([IO.Path]::DirectorySeparatorChar) | Where-Object { $_ })) {
            $cur = [IO.Path]::Combine($cur, $part)
            if ($null -ne $next) { $next = [IO.Path]::Combine($next, $part); continue }
            $item = Get-Item -LiteralPath $cur -Force -ErrorAction SilentlyContinue
            if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                $target = @($item.Target)[0]
                if (-not $target) { throw 'unresolved' }
                $next = [IO.Path]::Combine([IO.Path]::GetDirectoryName($cur), $target)
            }
        }
        if ($null -eq $next) { return $full }
        $full = [IO.Path]::GetFullPath($next)
    }
    throw 'unresolved'
}
function Get-PathDenial([string]$Path) {
    $rule = Get-DenyRule $Path
    if ($rule) { return $rule }
    try { $full = Resolve-FullPath $Path } catch { return $DenyUnresolved }
    Get-DenyRule $full
}
# END GENERATED DENY RULE
$Skipped = New-Object System.Collections.ArrayList
function Test-Skipped([string]$Path, [string]$Kind) {  # a denied scan child: never touched, reported on stderr
    $rule = Get-PathDenial $Path
    if ($rule) { [void]$Skipped.Add([ordered]@{ reason = $DenyCode; rule = (Get-SafeRule $rule); kind = $Kind; scan = 'source_health_collect' }) }
    [bool]$rule
}

if ($WowAccount.Contains('<') -or @($Characters | Where-Object { $_ -match '[<>]' }).Count -gt 0) { Fail 'set $WowAccount and $Characters first' }
if (Get-PathDenial $WowAccount) { Fail 'refused: credential/config path' }
foreach ($c in $Characters) { if ($c -notmatch '^[^\\/.\s-]+-[^\\/.\s-]+$') { Fail 'refused: bad character name' } }
$MaxBytes = 2MB
$Reparse = [IO.FileAttributes]::ReparsePoint
$MetaField = @{ clientBuild = '"(\d{1,9})"'; interface = '(\d{1,6})'; addonVersion = '"([^"\\]{1,40})"' }

try {
    $aw = [ordered]@{ status = 'missing'; files = @() }
    $changesDir = Join-Path $env:LOCALAPPDATA 'io.addonwell.desktop\changes'
    if (Get-PathDenial $changesDir) { Fail 'refused: credential/config path' }
    if (Test-Path -LiteralPath $changesDir -PathType Container) {
        if ((Get-Item -LiteralPath $changesDir).Attributes -band $Reparse) { Fail 'refused: changes folder is a junction/symlink' }
        $aw.status = 'ok'
        $list = @(Get-ChildItem -LiteralPath $changesDir -File -Filter '*.json' -Name |
            Where-Object { $_ -notlike '*.brief.json' } | Sort-Object)
        $files = New-Object System.Collections.ArrayList
        foreach ($n in $list) {
            if (Test-Skipped (Join-Path $changesDir $n) 'file') { continue }
            $rec = [ordered]@{ job = [IO.Path]::GetFileNameWithoutExtension($n); created = $null; unreadable = $false; entries = @() }
            try {
                $f = Get-Item -LiteralPath (Join-Path $changesDir $n) -Force
                # A symlinked or oversized changes file is reported as unreadable, so the box fails closed.
                if (($f.Attributes -band $Reparse) -or $f.Length -gt $MaxBytes) { throw 'skip' }
                $raw = [IO.File]::ReadAllText($f.FullName, [Text.Encoding]::UTF8)
                $j = $raw | ConvertFrom-Json
                if (-not (Has $j 'created') -or -not (Has $j 'entries')) { throw 'missing key' }
                $c = $j.created
                if ($c -isnot [string]) {  # PowerShell 7 turns ISO strings into DateTime; keep the original text
                    $m = [regex]::Match($raw, '"created"\s*:\s*"([^"\\]*)"')
                    $c = if ($m.Success) { $m.Groups[1].Value } else { $null }
                }
                if ($j.entries -isnot [array]) { throw 'no entries list' }
                $entries = New-Object System.Collections.ArrayList
                foreach ($e in $j.entries) {
                    foreach ($k in @('name', 'from_version', 'to_version')) { if (-not (Has $e $k)) { throw 'missing key' } }
                    $id = if (Has $e 'id') { $e.id } else { $null }
                    [void]$entries.Add([ordered]@{ id = $id; name = $e.name; from_version = $e.from_version; to_version = $e.to_version })
                }
                $rec.created = $c
                $rec.entries = $entries.ToArray()
            } catch {
                $rec.unreadable = $true
                $rec.created = $null
                $rec.entries = @()
            }
            [void]$files.Add($rec)
        }
        $aw.files = $files.ToArray()
    }

    $ws = [ordered]@{ status = 'missing'; saves = @() }
    if (Test-Path -LiteralPath $WowAccount -PathType Container) {
        if ((Get-Item -LiteralPath $WowAccount).Attributes -band $Reparse) { Fail 'refused: account folder is a junction/symlink' }
        $ws.status = 'ok'
        $saves = New-Object System.Collections.ArrayList
        foreach ($rn in @(Get-ChildItem -LiteralPath $WowAccount -Directory -Name | Sort-Object)) {
            if ($rn -ieq 'SavedVariables' -or (Test-Skipped (Join-Path $WowAccount $rn) 'dir')) { continue }
            $realm = Get-Item -LiteralPath (Join-Path $WowAccount $rn) -Force -ErrorAction SilentlyContinue
            if (-not $realm -or ($realm.Attributes -band $Reparse)) { continue }
            foreach ($name in $Characters) {
                $charDir = Join-Path $realm.FullName $name
                $svDir = Join-Path $charDir 'SavedVariables'
                $path = Join-Path $svDir 'Wayscribe.lua'
                if ((Test-Skipped $charDir 'dir') -or (Test-Skipped $svDir 'dir') -or (Test-Skipped $path 'file')) { continue }
                if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
                $rec = [ordered]@{ character = $name; clientBuild = $null; interface = $null; addonVersion = $null; unreadable = $false }
                try {
                    foreach ($p in @($charDir, $svDir, $path)) { if ((Get-Item -LiteralPath $p).Attributes -band $Reparse) { throw 'skip' } }
                    if ((Get-Item -LiteralPath $path).Length -gt 16MB) { throw 'skip' }
                    $text = [IO.File]::ReadAllText($path, [Text.Encoding]::UTF8)
                    # Exactly one ["meta"] table, flat (no nested table), each field at most once.
                    if ([regex]::Matches($text, '\["meta"\]\s*=').Count -ne 1) { throw 'meta count' }
                    $meta = [regex]::Match($text, '\["meta"\]\s*=\s*\{([^{}]*)\}')
                    if (-not $meta.Success) { throw 'meta not flat' }
                    $body = $meta.Groups[1].Value
                    foreach ($k in @('clientBuild', 'interface', 'addonVersion')) {
                        $hits = [regex]::Matches($body, '\["' + $k + '"\]\s*=\s*' + $MetaField[$k] + '\s*,')
                        if ($hits.Count -gt 1) { throw 'duplicate field' }
                        if ($hits.Count -eq 1) {
                            $v = $hits[0].Groups[1].Value
                            if ($k -eq 'interface') { $rec[$k] = [int]$v } else { $rec[$k] = $v }
                        }
                    }
                    if ($null -eq $rec.clientBuild -or $null -eq $rec.addonVersion) { throw 'missing field' }
                } catch {
                    $rec.clientBuild = $null; $rec.interface = $null; $rec.addonVersion = $null
                    $rec.unreadable = $true
                }
                [void]$saves.Add($rec)
            }
        }
        $ws.saves = $saves.ToArray()
    }

    $json = [ordered]@{ format = 'waypoint-source-health-pc'; schema_version = 1; addonwell = $aw; wayscribe = $ws } |
        ConvertTo-Json -Depth 6 -Compress
} catch {
    Fail 'read error (details withheld: they can name PC paths)'
}
# ASCII only: escape anything outside 0x00-0x7F as \uXXXX (valid JSON, encoding-proof).
[regex]::Replace($json, '[^\x00-\x7F]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
# Denied children passed over: ONE JSON line on stderr, the last write, after the document.
if ($Skipped.Count) { [Console]::Error.WriteLine((ConvertTo-Json -InputObject ([ordered]@{ skipped = $Skipped.ToArray() }) -Compress -Depth 4)) }
