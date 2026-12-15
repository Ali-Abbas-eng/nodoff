# Installs Nodoff for the current user. No administrator rights needed.
# The command to run is in the README. Run it again at any time to update;
# settings and history are kept.
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'  # downloads are many times faster without the bar
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072

    $source = if ($env:NODOFF_SOURCE) { $env:NODOFF_SOURCE } else { 'https://github.com/Ali-Abbas-eng/nodoff/archive/refs/heads/main.zip' }
    $base = Join-Path $env:LOCALAPPDATA 'Nodoff'
    $app = Join-Path $base 'app'
    $uv = Join-Path $base 'bin\uv.exe'
    $runtime = Join-Path $base 'runtime'
    $python = Join-Path $runtime 'python.exe'
    $pythonw = Join-Path $runtime 'pythonw.exe'
    $uvVersion = '0.13.15'
    # Python from python.org is signed. Smart App Control blocks builds that are not.
    $pythonVersion = '3.12.10'
    $pythonHash = '8649692de846c56a7189d6dae5c322ab20deb1b5908b6f39426b62a36f39415d'

    function Step($text) { Write-Host "`n$text" -ForegroundColor Yellow }
    function Invoke-Checked($what, [scriptblock]$command) {
        # Programs report progress on stderr, which must not count as a failure here.
        $ErrorActionPreference = 'Continue'
        & $command
        if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)." }
    }
    function Stop-Nodoff {
        Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
            Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf("$base\", [StringComparison]::OrdinalIgnoreCase) -ge 0 } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    }

    if ([Environment]::OSVersion.Version.Build -lt 17763 -or -not [Environment]::Is64BitOperatingSystem) {
        throw 'Nodoff needs 64-bit Windows 10 or 11.'
    }
    $gpu = [bool](Get-CimInstance Win32_VideoController | Where-Object Name -match 'NVIDIA')
    New-Item -ItemType Directory -Force $base | Out-Null
    $startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'Nodoff.lnk'
    $turnedOff = (Test-Path $app) -and -not (Test-Path $startup)  # an update must not turn it back on
    $temp = Join-Path ([IO.Path]::GetTempPath()) "nodoff-$([guid]::NewGuid().ToString('N'))"
    New-Item -ItemType Directory $temp | Out-Null

    try {
        Step '1/5  Downloading Nodoff'
        if (Test-Path $source -PathType Leaf) { Copy-Item $source "$temp\nodoff.zip" }
        else { Invoke-WebRequest $source -OutFile "$temp\nodoff.zip" -UseBasicParsing }
        Expand-Archive "$temp\nodoff.zip" "$temp\x"
        $new = Get-ChildItem "$temp\x" -Recurse -Filter pyproject.toml | Select-Object -First 1 -Expand DirectoryName
        if (-not $new) { throw 'The download does not contain Nodoff.' }

        Stop-Nodoff
        New-Item -ItemType Directory -Force $app | Out-Null
        Get-ChildItem $app -Force | Remove-Item -Recurse -Force
        Get-ChildItem $new -Force | Copy-Item -Destination $app -Recurse -Force

        Step '2/5  Getting Python, just for Nodoff'
        $old = Join-Path $base 'python'  # an unsigned build, used by the first version
        if (Test-Path $old) { Remove-Item $old -Recurse -Force }
        if (-not (Test-Path "$runtime\$pythonVersion.txt")) {
            $url = "https://www.python.org/ftp/python/$pythonVersion/python-$pythonVersion-amd64.zip"
            Invoke-WebRequest $url -OutFile "$temp\python.zip" -UseBasicParsing
            if ((Get-FileHash "$temp\python.zip").Hash -ne $pythonHash) { throw 'Python was damaged while downloading. Please try again.' }
            if (Test-Path $runtime) { Remove-Item $runtime -Recurse -Force }
            Expand-Archive "$temp\python.zip" $runtime
            Set-Content "$runtime\$pythonVersion.txt" 'Installed by Nodoff'
        }
        if (-not (Test-Path $uv)) {
            $url = "https://github.com/astral-sh/uv/releases/download/$uvVersion/uv-x86_64-pc-windows-msvc.zip"
            Invoke-WebRequest $url -OutFile "$temp\uv.zip" -UseBasicParsing
            $sum = Invoke-WebRequest "$url.sha256" -UseBasicParsing
            $text = if ($sum.Content -is [byte[]]) { [Text.Encoding]::ASCII.GetString($sum.Content) } else { $sum.Content }
            if ((Get-FileHash "$temp\uv.zip").Hash -ne $text.Trim().Split(' ')[0]) { throw 'uv was damaged while downloading. Please try again.' }
            Expand-Archive "$temp\uv.zip" (Split-Path $uv) -Force
        }
    }
    finally { Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue }

    Step ('3/5  Installing libraries' + $(if ($gpu) { ', with NVIDIA support (over 1 GB the first time)' }))
    $extra = if ($gpu) { @('--extra', 'gpu') } else { @() }
    $list = Join-Path $base 'requirements.txt'
    Invoke-Checked 'Reading the list of libraries' {
        & $uv export --project $app --python $python --frozen --no-dev --no-emit-project --quiet --output-file $list @extra
    }
    Invoke-Checked 'Installing libraries' {
        & $uv pip sync --python $python --break-system-packages --require-hashes --link-mode copy $list
    }

    Step '4/5  Downloading the speech model (up to 1.6 GB the first time)'
    Push-Location $app
    try { Invoke-Checked 'Downloading the speech model' { & $python -m nodoff --download } }
    finally { Pop-Location }

    Step '5/5  Finishing'
    $shell = New-Object -ComObject WScript.Shell
    foreach ($folder in 'Startup', 'Programs') {
        $link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath($folder)) 'Nodoff.lnk'))
        $link.TargetPath = $pythonw
        $link.Arguments = '-m nodoff'
        $link.WorkingDirectory = $app
        $link.IconLocation = Join-Path $app 'nodoff\nodoff.ico'
        $link.Description = 'Asks if you are still watching'
        $link.Save()
    }
    if ($turnedOff) {
        Remove-Item $startup
        Write-Host "`nNodoff is updated, and still turned off. Open it from the Start menu to turn it on." -ForegroundColor Green
        return
    }
    Start-Process $pythonw '-m', 'nodoff' -WorkingDirectory $app
    $running = $false
    foreach ($try in 1..60) {
        try { $null = Invoke-WebRequest 'http://127.0.0.1:47615/api/state' -UseBasicParsing -TimeoutSec 2; $running = $true; break }
        catch { Start-Sleep 1 }
    }
    if (-not $running) {
        Push-Location $app
        try { Invoke-Checked 'Starting Nodoff' { & $python -c 'import nodoff.app' } }
        finally { Pop-Location }
        throw "Nodoff did not start. See $base\nodoff.log"
    }

    $extension = Join-Path $app 'extension'
    Set-Clipboard $extension
    Write-Host "`nNodoff is installed. Look for the moon next to the clock." -ForegroundColor Green
    Write-Host @"

The first time only, add the extension to your browser by hand:
  1. Open  vivaldi://extensions  (or chrome://extensions)
  2. Turn on "Developer mode"
  3. Click "Load unpacked"
  4. Paste this folder (it is on your clipboard) and press "Select Folder":
     $extension
  5. Reload any Netflix tab that is already open
"@
}
