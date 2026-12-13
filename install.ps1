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
    $python = Join-Path $app '.venv\Scripts\python.exe'
    $pythonw = Join-Path $app '.venv\Scripts\pythonw.exe'
    $uvVersion = '0.13.15'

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
        # Replace the program but keep .venv, so an update does not download everything again.
        Get-ChildItem $app -Force | Where-Object Name -ne '.venv' | Remove-Item -Recurse -Force
        Get-ChildItem $new -Force | Copy-Item -Destination $app -Recurse -Force

        Step '2/5  Getting uv, which installs Python just for Nodoff'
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
    $saved = $env:UV_PYTHON_INSTALL_DIR
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $base 'python'
    try {
        $extra = if ($gpu) { @('--extra', 'gpu') } else { @() }
        Invoke-Checked 'Installing libraries' {
            & $uv sync --project $app --frozen --no-dev --managed-python --link-mode copy @extra
        }
    }
    finally { $env:UV_PYTHON_INSTALL_DIR = $saved }

    Step '4/5  Downloading the speech model (up to 1.6 GB the first time)'
    Push-Location $app
    try { Invoke-Checked 'Downloading the speech model' { & $python -m nodoff --download } }
    finally { Pop-Location }

    Step '5/5  Starting Nodoff'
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
    Start-Process $pythonw '-m', 'nodoff' -WorkingDirectory $app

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
