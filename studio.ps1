# In-house Studio: the part that runs without Python and without a download.
#   check    reads this PC and the licence list, changes nothing
#   setup    shows what would be installed, starts only with --yes
#   remove   shows what would be deleted, deletes only with --yes and only in this folder
# Everything else is done by studio/cli.py with the Python that comes with ComfyUI.
# Works with the PowerShell 5.1 of Windows. The licence verdict is made here, from studio/models.json.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Root = if ($env:STUDIO_HOME) { [IO.Path]::GetFullPath($env:STUDIO_HOME) } else { $PSScriptRoot }
$Code = Join-Path $PSScriptRoot 'studio'
$Data = Join-Path $Root 'data'
$OnWindows = $env:OS -eq 'Windows_NT'
$WIDTH = 90
$LOW_DISK_GB = 40                       # below this the studio runs in its low-disk mode
$WORK_GB = @{ pictures = 10; clips = 20 }   # Windows needs this much space while an engine is working
$USES = [ordered]@{ private = 'Private'; own_business = 'Own business'; client_work = 'Client work' }
$REVENUES = @{ under_5m = 5000000; under_10m = 10000000; more = [double]::PositiveInfinity }

function Read-Json($path) { if (Test-Path -LiteralPath $path) { [IO.File]::ReadAllText($path) | ConvertFrom-Json } }
function Stop-With($text, $code = 1) { Write-Output-Wrapped $text; exit $code }

$modelsFile = if ($env:STUDIO_MODELS) { $env:STUDIO_MODELS } else { Join-Path $Code 'models.json' }
$Models = Read-Json $modelsFile
$Profile_ = Read-Json (Join-Path $Root 'profile.json')

# ------------------------------------------------------------------ Text

function Split-Text([string]$text, [int]$width) {
    $lines = @(); $line = ''
    foreach ($word in $text -split ' ') {
        if ($line -and ($line.Length + 1 + $word.Length) -gt $width) { $lines += $line; $line = $word }
        elseif ($line) { $line = "$line $word" } else { $line = $word }
    }
    return , @($lines + $line)
}
function Write-Output-Wrapped([string]$text, [string]$indent = '') {
    foreach ($l in (Split-Text $text ($WIDTH - $indent.Length))) { Write-Host ($indent + $l) }
}
function Write-Row($cells, $widths) {
    # one table row, long cells continue on the next line
    $parts = for ($i = 0; $i -lt $cells.Count; $i++) { , (Split-Text ([string]$cells[$i]) ($widths[$i] - 2)) }
    $height = ($parts | ForEach-Object { $_.Count } | Measure-Object -Maximum).Maximum
    for ($n = 0; $n -lt $height; $n++) {
        $out = ''
        for ($i = 0; $i -lt $cells.Count; $i++) { $t = if ($n -lt $parts[$i].Count) { $parts[$i][$n] } else { '' }; $out += $t.PadRight($widths[$i]) }
        Write-Host $out.TrimEnd()
    }
}

# ------------------------------------------------------------------ This PC

function Get-Card {
    try {
        $ErrorActionPreference = 'Continue'
        $lines = & nvidia-smi '--query-gpu=name,memory.total,memory.used,driver_version,utilization.gpu' '--format=csv,noheader,nounits' 2>$null
    } catch { return $null }
    $cards = foreach ($l in @($lines)) {
        $f = ([string]$l) -split ',\s*'
        if ($f.Count -ge 5 -and $f[1] -match '^\d+$') {
            [pscustomobject]@{ name = $f[0]; memory_mib = [int]$f[1]; used_mib = [int]($f[2] -replace '\D', ''); driver = $f[3]; busy_percent = [int]('0' + ($f[4] -replace '\D', '')) }
        }
    }
    return $cards | Sort-Object memory_mib -Descending | Select-Object -First 1
}
function Get-Pc {
    if ($env:STUDIO_TEST_PC) { return Read-Json $env:STUDIO_TEST_PC }          # made-up PCs for the tests
    $pc = [pscustomobject]@{ system = ''; memory_gb = 0.0; disk_free_gb = 0.0; on_battery = $false; card = Get-Card }
    if ($OnWindows) {
        $os = Get-CimInstance Win32_OperatingSystem
        $pc.system = if ([int]$os.BuildNumber -ge 22000) { 'Windows 11' } elseif ([int]$os.BuildNumber -ge 10240) { 'Windows 10' } else { 'older Windows' }
        $pc.memory_gb = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1)
        try { $pc.on_battery = [bool](Get-CimInstance -Namespace root\wmi -ClassName BatteryStatus -ErrorAction Stop | Where-Object { $_.Active -and -not $_.PowerOnline }) } catch { }
    } else {
        $pc.system = 'no Windows'
        $m = Select-String -Path /proc/meminfo -Pattern 'MemTotal:\s+(\d+)' -ErrorAction SilentlyContinue
        if ($m) { $pc.memory_gb = [math]::Round([double]$m.Matches[0].Groups[1].Value / 1MB, 1) }
    }
    try { $pc.disk_free_gb = [math]::Round((New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($Root))).AvailableFreeSpace / 1e9, 1) } catch { }
    return $pc
}

# ------------------------------------------------------------------ Engines and licences

function Get-Files($engine) { foreach ($k in $engine.files) { $Models.files.$k } }
function Get-DownloadGb($engine) { ((Get-Files $engine) | Measure-Object -Property bytes -Sum).Sum / 1e9 }
function Get-FileSize($path) { if (Test-Path -LiteralPath $path) { (Get-Item -LiteralPath $path).Length } else { 0 } }
function Get-OpenFiles($engines) {
    # The files that are not here yet. A file of two engines counts once.
    $checked = Read-Json (Join-Path $Data 'checked.json')
    foreach ($k in @($engines | ForEach-Object { $_.files } | Select-Object -Unique)) {
        $f = $Models.files.$k
        if (-not $checked -or -not $checked.$k -or -not (Test-Path -LiteralPath (Join-Path $Data "models/$($f.folder)/$($f.name)"))) { $k }
    }
}
function Get-OpenGb($engines) {
    # Still to download, without what an interrupted download already has.
    $sum = 0.0
    foreach ($k in @(Get-OpenFiles $engines)) { $sum += $Models.files.$k.bytes - (Get-FileSize (Join-Path $Data "download/$k.part")) }
    return $sum / 1e9
}
function Test-NeedsProgram { return -not $Profile_.comfyui -and -not (Test-Path -LiteralPath (Join-Path $Root 'comfyui')) }
function Get-NeededGb($engines) {
    # Disk space for the rest of the download, for working afterwards, and for ComfyUI if it is not here yet.
    $need = (Get-OpenGb $engines) + ($engines | ForEach-Object { $WORK_GB[$_.kind] } | Measure-Object -Maximum).Maximum
    if (Test-NeedsProgram) { $need += ($Models.program.bytes - (Get-FileSize (Join-Path $Data 'download/comfyui.part')) + $Models.program.unpacked_bytes_about) / 1e9 }
    return $need
}
function Test-Installed($engine) { return -not @(Get-OpenFiles @($engine)).Count }
function Find-Country([string]$text) {
    # English, German or own name, or two letters. Returns the code and the English name.
    $t = $text.Trim().ToLowerInvariant()
    if (-not $t) { return $null }
    $also = @{ uk = 'GB'; 'great britain' = 'GB'; england = 'GB'; usa = 'US'; america = 'US'; 'united states of america' = 'US'; 'czech republic' = 'CZ'; czechia = 'CZ'; turkey = 'TR'
        'south korea' = 'KR'; 'north korea' = 'KP'; cuba = 'CU'; iran = 'IR'; syria = 'SY'; russia = 'RU'; belarus = 'BY'; holland = 'NL' }
    $want = $also[$t]
    if (-not $want -and $t -match '^[a-z]{2}$') { $want = $t.ToUpperInvariant() }
    $seen = @{}
    foreach ($c in [Globalization.CultureInfo]::GetCultures([Globalization.CultureTypes]::SpecificCultures)) {
        try { $r = New-Object Globalization.RegionInfo $c.Name } catch { continue }
        $code = $r.TwoLetterISORegionName
        if ($code -notmatch '^[A-Z]{2}$') { continue }
        if ($want) { if ($code -eq $want) { return [pscustomobject]@{ code = $code; name = $r.EnglishName } } }
        elseif (@($r.EnglishName, $r.NativeName, $r.DisplayName) -contains $t) { return [pscustomobject]@{ code = $code; name = $r.EnglishName } }
        $seen[$code] = 1
    }
    if ($want -and $also.ContainsValue($want)) { return [pscustomobject]@{ code = $want; name = (Get-Culture).TextInfo.ToTitleCase($t) } }
    # German names, also on a PC that speaks another language
    $german = @{ deutschland = 'DE'; schweiz = 'CH'; frankreich = 'FR'; italien = 'IT'; spanien = 'ES'; niederlande = 'NL'; polen = 'PL'; ungarn = 'HU'; tschechien = 'CZ'; slowenien = 'SI'; kroatien = 'HR' }
    if (-not $want -and $t -match '^(oe|.)sterreich$') { return Find-Country 'AT' }
    if (-not $want -and $german[$t]) { return Find-Country $german[$t] }
    return $null
}
function Get-Verdict($engine, $who) {
    # The only place where a licence becomes a verdict. In doubt: unclear.
    $l = $Models.licences.($engine.licence)
    if (-not $l) { return 'unclear' }
    if (-not $who.complete) { return 'tell me country, use and revenue' }
    foreach ($f in Get-Files $engine) { if ($f.licence -ne $engine.licence -and $f.licence -ne 'apache-2.0') { return 'unclear' } }
    if (@($l.excluded_countries) -contains $who.code) { return 'no' }
    if (@($l.unclear_countries) -contains $who.code) { return 'unclear' }
    if ($who.use -ne 'private' -and $l.revenue_limit_usd -and $REVENUES[$who.revenue] -gt $l.revenue_limit_usd) { return 'paid licence needed' }
    if ($l.verdict -eq 'yes' -and (@($l.conditions).Count -or $l.revenue_limit_usd)) { return 'unclear' }
    if ($l.verdict -notin 'yes', 'with conditions', 'no') { return 'unclear' }
    return $l.verdict
}
function Get-Fit($engine, $pc, $installed) {
    $vram = if ($pc.card) { [math]::Round($pc.card.memory_mib / 1024) } else { 0 }
    if ($pc.system -notlike 'Windows 1*' -or $vram -lt 8 -or $pc.memory_gb -lt 15) { return 'no' }
    if (-not $installed) {
        $need = Get-NeededGb @($engine)
        if ($pc.disk_free_gb -lt $need) { return "needs $([math]::Ceiling($need - $pc.disk_free_gb)) GB more disk space" }
    }
    if ($vram -ge 12 -and $pc.memory_gb -ge 30 -and $pc.system -eq 'Windows 11' -and $engine.measured) { return 'measured' }
    return 'not tested'
}
function Get-Time($engine) {
    if (-not $engine.measured) { return 'not tested' }
    if ($engine.kind -eq 'pictures') { return "$($engine.measured.seconds) s/picture" }
    return [string]::Format([Globalization.CultureInfo]::InvariantCulture, '{0:0.0} min', $engine.measured.seconds / 60)
}
function Get-Who($opt) {
    $saved = $Profile_.you
    $country = if ($opt.country) { $opt.country } else { $saved.country }
    $use = if ($opt.use) { $opt.use } else { $saved.use }
    $revenue = if ($opt.revenue) { $opt.revenue } else { $saved.revenue }
    if ($use -and $USES.Keys -notcontains $use) { Stop-With "--use must be one of: $($USES.Keys -join ', ')" }
    if ($revenue -and -not $REVENUES.ContainsKey([string]$revenue)) { Stop-With '--revenue must be one of: under_5m, under_10m, more (US dollars a year, all your companies together)' }
    $c = if ($country) { Find-Country $country }
    $unknown = if ($country -and -not $c) { $country }
    return [pscustomobject]@{ code = $c.code; country = $c.name; use = $use; revenue = $revenue; unknown = $unknown
        complete = [bool]($c -and $use -and ($revenue -or $use -eq 'private')) }          # the revenue limits only count for paid work
}
function Get-Check($opt) {
    $pc = Get-Pc; $who = Get-Who $opt
    $rows = foreach ($p in $Models.engines.PSObject.Properties) {
        $e = $p.Value; $installed = Test-Installed $e
        $l = $Models.licences.($e.licence); $v = Get-Verdict $e $who
        [pscustomobject]@{ id = $p.Name; name = $e.name; gives = $e.gives; download_gb = [math]::Round((Get-DownloadGb $e), 1); fits = Get-Fit $e $pc $installed
            time = Get-Time $e; licence = $v; licence_name = $l.name; installed = $installed
            conditions = @($l.conditions | Where-Object { -not $who.use -or @($_.applies) -contains $who.use } | ForEach-Object { $_.text }) }
    }
    return [pscustomobject]@{ pc = $pc; you = $who; engines = @($rows); licences_read_on = $Models.licences_read_on }
}

# ------------------------------------------------------------------ check

function Show-Conditions($row, $who) {
    $l = $Models.licences.($Models.engines.($row.id).licence)
    if (-not @($l.conditions).Count) { return }
    Write-Host ''
    Write-Output-Wrapped "$($row.name): $($row.licence -replace '^tell me.*', 'with conditions') ($($l.name), $($l.version))"
    if ($row.licence -eq 'unclear') { Write-Output-Wrapped "- unclear for $($who.country): the licence $($l.unclear_why)" '  ' }
    if ($row.licence -eq 'paid licence needed') { Write-Output-Wrapped "- your revenue is above the limit, ask for a paid licence: $($l.paid_licence)" '  ' }
    foreach ($c in $row.conditions) { Write-Output-Wrapped "- $c" '  ' }
    Write-Host "  $($l.short_link)"
}
function Show-Check($r) {
    $pc = $r.pc; $who = $r.you; $card = $pc.card
    $vram = if ($card) { [math]::Round($card.memory_mib / 1024) } else { 0 }
    $cardText = if ($card) { "$($card.name -replace '^NVIDIA ', '' -replace '^GeForce ', '' -replace ' GPU$', ''), $vram GB" } else { 'no NVIDIA card found' }
    Write-Host ''
    $line = 'Your PC   ' + $cardText
    foreach ($part in "$([math]::Round($pc.memory_gb)) GB memory", "$([math]::Round($pc.disk_free_gb)) GB disk space left", $pc.system) {
        if (($line + '  |  ' + $part).Length -gt $WIDTH) { Write-Host $line; $line = '          ' + $part } else { $line += '  |  ' + $part }
    }
    Write-Host $line; Write-Host ''
    $last = if ($who.complete) { "$($USES[[string]$who.use]), $($who.country)" } else { 'Licence' }
    $w = 15, 23, 10, 12, 14, 18
    Write-Row @('Engine', 'You get', 'Download', 'Fits', '5 s clip', $last) $w
    foreach ($e in $r.engines) {
        $time = if ($e.fits -eq 'no') { '-' } else { $e.time }
        Write-Row @($e.name, $e.gives, "$([math]::Round($e.download_gb)) GB".PadLeft(6), $e.fits, $time, $e.licence) $w
    }
    Write-Host ''
    Write-Output-Wrapped "Measured on our laptop with an RTX 4080 and 12 GB, your times will differ. Not legal advice. Licences read on $(([datetime]$r.licences_read_on).ToString('d MMM yyyy', [Globalization.CultureInfo]::InvariantCulture))."

    $notes = @()
    $fits = @($r.engines | Where-Object { $_.fits -ne 'no' }).Count
    if ($who.unknown) { $notes += "I don't know the country `"$($who.unknown)`". Use its English name or two letters, like AT." }
    if (-not $who.complete) { $notes += 'For the licences: studio check --country Austria --use private|own_business|client_work --revenue under_5m|under_10m|more' }
    if (-not $card) { $notes += 'The engines need an NVIDIA card, so they would not run on this PC. The two checks for licences and files work on any computer: node tools/cli.mjs --help' }
    elseif ($pc.system -notlike 'Windows 1*') { $notes += 'The studio needs Windows. The two checks for licences and files work on any computer: node tools/cli.mjs --help' }
    elseif (-not $fits) { $notes += 'The engines need at least 8 GB of graphics memory and 16 GB of memory, so they would not run well enough here.' }
    elseif ($vram -lt 12 -or $pc.memory_gb -lt 30 -or $pc.system -ne 'Windows 11') { $notes += 'We measured on Windows 11 with 12 GB of graphics memory and 32 GB of memory. Nobody has tested a smaller PC yet.' }
    if ($fits) {
        $installed = @($r.engines | Where-Object { $_.installed } | ForEach-Object { $_.name })
        if ($installed.Count) { $notes += "Already installed: $($installed -join ', ')." }
        if ($pc.disk_free_gb -lt $LOW_DISK_GB) { $notes += "Less than $LOW_DISK_GB GB of disk space left. The studio then works in its low-disk mode, which can be slower." }
        if ($card.used_mib -gt 3584 -or $card.busy_percent -gt 40) { $notes += "The graphics card is busy ($([math]::Round($card.used_mib / 1024, 1).ToString([Globalization.CultureInfo]::InvariantCulture)) GB in use, $($card.busy_percent)% load). Close games and other AI programs first." }
        if ($pc.on_battery) { $notes += 'Running on battery. Plug in the power supply, the card is much slower without it.' }
        if ("$($card.driver)" -match '^(\d+)' -and [int]$Matches[1] -lt 580) { $notes += "The graphics driver $($card.driver) is older than 580 and may be too old for ComfyUI $($Models.program.version). Get a new one from nvidia.com." }
    }
    foreach ($n in $notes) { Write-Host ''; Write-Output-Wrapped $n }
    if ($fits -and $who.complete) { foreach ($e in $r.engines) { if ($e.licence -ne 'yes') { Show-Conditions $e $who } } }
    Write-Host ''
}

# ------------------------------------------------------------------ setup

function Save-Profile($changes) {
    $p = Read-Json (Join-Path $Root 'profile.json')
    if (-not $p) { $p = [pscustomobject]@{} }
    foreach ($k in $changes.Keys) { $p | Add-Member -NotePropertyName $k -NotePropertyValue $changes[$k] -Force }
    [IO.File]::WriteAllText((Join-Path $Root 'profile.json'), ($p | ConvertTo-Json -Depth 8))
}
function Get-Sha256($file) {
    # Not Get-FileHash: PowerShell 5.1 doesn't find it when it was started from PowerShell 7.
    if (-not $OnWindows) { return (& sha256sum $file).Split(' ')[0] }
    return (& (Join-Path $env:SystemRoot 'System32\certutil.exe') -hashfile $file SHA256)[1] -replace ' '
}
function Get-Lock {
    # Windows gives it back by itself when this window is closed. Nothing if another setup has it.
    try { return [IO.File]::Open((Join-Path $Data 'setup.lock'), 'OpenOrCreate', 'ReadWrite', 'None') } catch [IO.IOException] { return $null }
}
function Get-Program {
    # Single connection, continues where it stopped, compared with its checksum before it is used.
    $p = $Models.program; $part = Join-Path $Data 'download/comfyui.part'
    New-Item -ItemType Directory -Force (Split-Path $part) | Out-Null
    $script:Lock = Get-Lock
    if (-not $script:Lock) { Stop-With 'Another setup is downloading ComfyUI right now. Wait for it, then start the same command again.' }
    $curl = if ($OnWindows) { Join-Path $env:SystemRoot 'System32\curl.exe' } else { 'curl' }
    $size = { Get-FileSize $part }
    for ($try = 1; (& $size) -lt $p.bytes; $try++) {
        if ($try -gt 5) { Stop-With 'The download of ComfyUI stopped five times. Start the same command again later, it continues at the same place.' }
        if ((Get-Pc).disk_free_gb -lt ($p.bytes - (& $size) + $p.unpacked_bytes_about) / 1e9 + 2) { Stop-With 'Not enough disk space for ComfyUI.' }
        Write-Host "Downloading ComfyUI $($p.version) ($([math]::Round($p.bytes / 1e9, 1)) GB), $([math]::Floor(100 * (& $size) / $p.bytes))% already here"
        & $curl --location --fail --silent --show-error --connect-timeout 30 --speed-limit 1000 --speed-time 60 --continue-at - --output $part $p.url
        if ($LASTEXITCODE -eq 33) { [IO.File]::Delete($part) }      # this server can't continue a file, so from the beginning
        if ($LASTEXITCODE -and (& $size) -lt $p.bytes) { Start-Sleep -Seconds $(if ($env:STUDIO_TEST_PC) { 0 } else { 5 * $try }) }
    }
    Write-Host 'Comparing the checksum ...'
    if ((Get-Item -LiteralPath $part).Length -ne $p.bytes -or (Get-Sha256 $part) -ne $p.sha256) {
        [IO.File]::Delete($part); Stop-With 'ComfyUI: the checksum is wrong. The file was deleted and not used. Start the same command again.'
    }
    Write-Host 'Unpacking, this takes a few minutes ...'
    $to = Join-Path $Data 'unpack'
    if (Test-Path -LiteralPath $to) { Remove-Tree $to }
    New-Item -ItemType Directory -Force $to | Out-Null
    $tar = if ($OnWindows) { Join-Path $env:SystemRoot 'System32\tar.exe' } else { 'tar' }
    & $tar -xf $part -C $to
    if ($LASTEXITCODE) { Stop-With 'Windows could not unpack ComfyUI. Check the disk space and start the same command again.' }
    for ($try = 1; ; $try++) {                      # the virus scanner sometimes still holds fresh files
        try { [IO.Directory]::Move((Join-Path $to $p.top_folder), (Join-Path $Root 'comfyui')); break } catch { if ($try -ge 10) { throw }; Start-Sleep 3 }
    }
    Remove-Tree $to; [IO.File]::Delete($part)
    $script:Lock.Dispose()
    Write-Host "ComfyUI $($p.version) is ready."
}
function Find-Python {
    $base = if ($Profile_.comfyui) { $Profile_.comfyui } else { Join-Path $Root 'comfyui' }
    $py = Join-Path $base 'python_embeded\python.exe'
    if (Test-Path -LiteralPath $py) { return $py }
}
function Invoke-Setup($opt, $words) {
    if ($opt.stop) { $words = @('--stop') }
    if ($words.Count -and $words[0] -in 'sign-in', 'access', '--stop') {
        $py = Find-Python
        if (-not $py) { Stop-With 'ComfyUI is not here yet. First: studio setup --engines ... --yes' }
        & $py -s -B (Join-Path $Code 'cli.py') setup $words[0]; exit $LASTEXITCODE
    }
    if ($words.Count) { Stop-With "I don't know `"$($words -join ' ')`". Several engines go together with commas: --engines zimage,flux. Nothing was changed." }
    $r = Get-Check $opt
    if (-not $opt.'no-table') { Show-Check $r }
    $ids = @($r.engines | ForEach-Object { $_.id })
    if (-not $opt.engines) { Write-Output-Wrapped "Nothing was changed. Choose what you want: studio setup --engines $($ids -join ',')"; exit 0 }
    $want = @($opt.engines -split '[,\s]+' | Where-Object { $_ -and $_ -ne 'none' })
    foreach ($w in $want) { if ($ids -notcontains $w) { Stop-With "There is no engine called `"$w`". Choose from: $($ids -join ', ')" } }
    $chosen = @($r.engines | Where-Object { $want -contains $_.id })
    $program = -not $opt.comfyui -and (Test-NeedsProgram)
    $open = @($chosen | Where-Object { -not $_.installed } | ForEach-Object { $Models.engines.($_.id) })

    Write-Output-Wrapped "Setup in $Root"
    if ($program) { Write-Host "  ComfyUI $($Models.program.version): $([math]::Round($Models.program.bytes / 1e9, 1)) GB to download, $([math]::Round($Models.program.unpacked_bytes_about / 1e9, 1)) GB unpacked" }
    foreach ($e in $chosen) { Write-Host "  $($e.name): $(if ($e.installed) { 'already installed' } else { "$($e.download_gb) GB" })" }
    if ($open.Count) { Write-Host "  Still to download for the engines: $([math]::Round((Get-OpenGb $open), 1)) GB" }
    if ($opt.'models-from') { Write-Output-Wrapped "Files with the right checksum in $($opt.'models-from' -join ', ') are linked instead of downloaded." '  ' }
    Write-Host "  Free disk space now: $([math]::Round($r.pc.disk_free_gb)) GB"
    foreach ($e in $chosen) { if ($e.licence -ne 'yes' -and -not $r.you.complete) { Show-Conditions $e $r.you } }
    foreach ($e in $chosen) {
        if ($e.fits -eq 'no') { Stop-With "$($e.name) would not run on this PC. Nothing was changed." }
        if ($e.licence -in 'no', 'paid licence needed') { Stop-With "$($e.name): $($e.licence) for your answers. Leave it out, or ask its maker. Nothing was changed." }
        if ($e.fits -like 'needs*' -and -not $opt.'models-from') { Stop-With "$($e.name) $($e.fits). Nothing was changed." }
    }
    if ($open.Count -and -not $opt.'models-from') {                  # linked files need no space, so then cli.py looks after linking
        $missing = [math]::Ceiling((Get-NeededGb $open) - $r.pc.disk_free_gb)
        if ($missing -gt 0) { Stop-With "Together these engines need $missing GB more disk space. Choose fewer, or make space first. Nothing was changed." }
    }
    Write-Host ''
    if (-not $opt.yes) { Write-Output-Wrapped 'Nothing was changed. The same command with --yes starts it.'; exit 0 }

    New-Item -ItemType Directory -Force $Data | Out-Null
    $save = @{}
    if ($r.you.complete) { $save.you = @{ country = $r.you.code; use = $r.you.use; revenue = $r.you.revenue } }
    if ($opt.comfyui) {
        $c = [IO.Path]::GetFullPath($opt.comfyui)
        if (-not (Test-Path (Join-Path $c 'python_embeded\python.exe')) -or -not (Test-Path (Join-Path $c 'ComfyUI\main.py'))) { Stop-With "$c is not a portable ComfyUI (python_embeded and ComfyUI must be inside)." }
        $v = if ([IO.File]::ReadAllText((Join-Path $c 'ComfyUI\comfyui_version.py')) -match '__version__ = "([^"]+)"') { $Matches[1] }
        if ($v -ne $Models.program.version) { Stop-With "This ComfyUI is version $v. The studio is made for $($Models.program.version)." }
        $save.comfyui = $c
    }
    if ($save.Count) { Save-Profile $save; $script:Profile_ = Read-Json (Join-Path $Root 'profile.json') }
    if ($program) { Get-Program }
    $py = Find-Python
    # studio.cmd finds the own ComfyUI by itself. Another one is written down here, as a shortcut: if the path can't be read, this script finds it in the profile.
    if ($py -and $OnWindows -and $Profile_.comfyui) { [IO.File]::WriteAllText((Join-Path $Data 'python.path'), $py, [Text.Encoding]::GetEncoding([Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage)) }
    if ($opt.'only-program') { exit 0 }
    if (-not $py) { Stop-With 'The Python of ComfyUI is missing. Delete only the folder "comfyui" here and start the same command again. The models stay.' }
    if (-not $want.Count) { exit 0 }
    $pass = @('setup', '--engines', ($want -join ','))
    foreach ($m in @($opt.'models-from')) { if ($m) { $pass += '--models-from', ([IO.Path]::GetFullPath($m)) } }
    if ($opt.background) { $pass += '--background' }
    if ($opt.'no-comfyui') { $pass += '--no-comfyui' }
    & $py -s -B (Join-Path $Code 'cli.py') @pass
    exit $LASTEXITCODE
}

# ------------------------------------------------------------------ remove

function Remove-Tree($path) {
    # Deletes a folder of the studio. Links to other places are taken away, what they point to stays.
    $full = [IO.Path]::GetFullPath($path)
    if (-not $full.StartsWith($Root.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar)) { throw "Outside of the studio folder: $full" }
    $long = if ($OnWindows) { '\\?\' + $full } else { $full }
    if ((New-Object IO.DirectoryInfo $full).Attributes -band [IO.FileAttributes]::ReparsePoint) { [IO.Directory]::Delete($full, $false); return }
    # Read-only files can't be deleted, Git keeps some like that. Never walk through a link into another folder.
    $todo = New-Object Collections.Generic.Stack[string]; $todo.Push($long)
    while ($todo.Count) {
        $d = New-Object IO.DirectoryInfo $todo.Pop()
        foreach ($s in $d.GetDirectories()) { if (-not ($s.Attributes -band [IO.FileAttributes]::ReparsePoint)) { $todo.Push($s.FullName) } }
        foreach ($f in $d.GetFiles()) {
            if (-not ($f.Attributes -band [IO.FileAttributes]::ReadOnly)) { continue }
            $other = if ($OnWindows -and $f.Extension -eq '.safetensors') { Get-OtherName $f.FullName }
            [IO.File]::SetAttributes($f.FullName, [IO.FileAttributes]::Normal)
            if ($other) { [IO.File]::Delete($f.FullName); [IO.File]::SetAttributes($other, $f.Attributes) }      # the original shares this setting, so it gets it back
        }
    }
    [IO.Directory]::Delete($long, $true)
}
function Get-OtherName($file) {
    # Another place of a linked file, outside of this folder.
    $file = $file -replace '^\\\\\?\\'; $drive = [IO.Path]::GetPathRoot($file).TrimEnd('\')
    $names = @(& (Join-Path $env:SystemRoot 'System32\fsutil.exe') hardlink list $file) | ForEach-Object { $drive + $_ }
    return $names | Where-Object { -not $_.StartsWith($Root.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
}
function Get-SizeGb($path) {
    $sum = [long]0
    if (Test-Path -LiteralPath $path -PathType Leaf) { return (Get-Item -LiteralPath $path).Length / 1e9 }
    $todo = New-Object Collections.Generic.Stack[string]; $todo.Push($path)
    while ($todo.Count) {
        $d = New-Object IO.DirectoryInfo $todo.Pop()
        foreach ($f in $d.EnumerateFiles()) { $sum += $f.Length }
        foreach ($s in $d.EnumerateDirectories()) { if (-not ($s.Attributes -band [IO.FileAttributes]::ReparsePoint)) { $todo.Push($s.FullName) } }
    }
    return $sum / 1e9
}
function Invoke-Remove($opt, $words) {
    if ($words.Count) { Stop-With "I don't know `"$($words -join ' ')`". Nothing was deleted." }
    $list = [ordered]@{ comfyui = 'ComfyUI with its Python'; data = 'models, caches and the sign-in of the studio'; logs = 'logs'; 'profile.json' = 'settings' }
    if ($opt.'with-projects') { $list.projects = 'YOUR PICTURES AND CLIPS' }
    $here = @($list.Keys | Where-Object { Test-Path -LiteralPath (Join-Path $Root $_) })
    if (-not $here.Count) { Write-Host 'There is nothing to remove.'; exit 0 }
    Write-Host ''; Write-Host "In $Root"
    foreach ($k in $here) { Write-Host ('  {0,-14}{1,9} GB   {2}' -f $k, (Get-SizeGb (Join-Path $Root $k)).ToString('0.00', [Globalization.CultureInfo]::InvariantCulture), $list[$k]) }
    Write-Host ''
    if ($here -contains 'data') { Write-Output-Wrapped 'Model files that were linked from another folder stay there untouched. Removing their links frees no space.' }
    if (-not $opt.'with-projects' -and (Test-Path (Join-Path $Root 'projects'))) { Write-Output-Wrapped 'Your pictures and clips in "projects" stay. Add --with-projects to delete them too.' }
    if (-not $opt.yes) { Write-Output-Wrapped 'Nothing was deleted. The same command with --yes deletes this list for good.'; exit 0 }
    $py = Find-Python
    if ($py) { foreach ($c in @('setup', '--stop'), @('night', '--stop'), @('measure', '--stop'), @('off')) { & $py -s -B (Join-Path $Code 'cli.py') @c | Out-Null } }
    if (Test-Path -LiteralPath $Data) {
        $lock = Get-Lock
        if (-not $lock) { Stop-With 'A setup is downloading ComfyUI right now. Close its window first. Nothing was deleted.' }
        $lock.Dispose()
    }
    foreach ($k in $here) {
        $p = Join-Path $Root $k
        if (Test-Path -LiteralPath $p -PathType Leaf) { [IO.File]::Delete($p) }
        else { for ($try = 1; ; $try++) { try { Remove-Tree $p; break } catch { if ($try -ge 5) { throw }; Start-Sleep 2 } } }
        Write-Host "Deleted: $k"
    }
    Write-Output-Wrapped 'Done. What is left here is the program text of the studio. You can delete this folder in Explorer.'
    exit 0
}

# ------------------------------------------------------------------ Start

$command = if ($args.Count) { [string]$args[0] } else { 'help' }
if ($command -notin 'check', 'setup', 'remove', 'help') {
    # Normally studio.cmd goes straight to cli.py. This is the way for paths it can't read.
    $py = Find-Python
    if (-not $py) { Stop-With 'The studio is not set up yet. Start with: studio check' }
    $pass = $args
    if ($PSVersionTable.PSVersion.Major -lt 6) { $pass = @($args | ForEach-Object { ([string]$_) -replace '(\\*)"', '$1$1\"' }) }      # PowerShell 5.1 loses quotes inside a text
    & $py -s -B (Join-Path $Code 'cli.py') @pass
    exit $LASTEXITCODE
}
$opt = @{}; $words = @(); $flags = 'yes', 'json', 'background', 'stop', 'with-projects', 'only-program', 'no-table', 'no-comfyui', 'help'
for ($i = 1; $i -lt $args.Count; $i++) {
    $a = @($args[$i]) -join ','
    if ($a -in '-h', '-?', '/?') { $a = '--help' }
    if ($a -match '^--([a-z-]+)(?:=(.*))?$') {
        $k = $Matches[1]; $v = $Matches[2]
        if ($k -notin $flags + 'country', 'use', 'revenue', 'engines', 'models-from', 'comfyui') { Stop-With "Unknown option --$k. studio help shows all commands." }
        if ($flags -contains $k) { $opt[$k] = $true; continue }
        if ($null -eq $v) { $i++; if ($i -ge $args.Count) { Stop-With "--$k needs a value." }; $v = @($args[$i]) -join ',' }
        if ($k -eq 'models-from') { $opt[$k] = @($opt[$k]) + $v | Where-Object { $_ } } else { $opt[$k] = $v }
    } else { $words += $a }
}
if ($opt.help) { $command = 'help' }
switch ($command) {
    'check' { if ($words.Count) { Stop-With "I don't know `"$($words -join ' ')`". Names with a space need quotes: --country `"United Kingdom`"" }
        $r = Get-Check $opt; if ($opt.json) { $r | ConvertTo-Json -Depth 6 } else { Show-Check $r }; exit 0 }
    'setup' { Invoke-Setup $opt $words }
    'remove' { Invoke-Remove $opt $words }
    'help' {
        Write-Host @'

In-house Studio

  studio check     what fits this PC and what the licences say, changes nothing
                   --country Austria --use private|own_business|client_work
                   --revenue under_5m|under_10m|more   (--json for scripts)
  studio setup     install, starts only with --yes
                   --engines zimage,flux,ltx,wan,pan2
                   --models-from <folder>   link model files you already have
                   --comfyui <folder>       use a portable ComfyUI you already have
  studio setup sign-in | access   Hugging Face, only for LTX-2.5 and FLUX.3 Klein
  studio remove    shows the list, deletes only with --yes
'@
        $py = Find-Python
        if ($py) { & $py -s -B (Join-Path $Code 'cli.py') help } else { Write-Host ''; Write-Host '  More commands after the setup.'; Write-Host '' }
        exit 0
    }
}
