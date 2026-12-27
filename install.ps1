# Installs Drowse for the current user. No administrator rights needed.
# The command to run is in the README. Run it again at any time to update: settings, sign-ins,
# history and what Drowse has learned about your sleep are kept. If Nodoff is installed, Drowse
# replaces it and brings its settings and history along.
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'  # downloads are many times faster without the bar
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072
    Add-Type -AssemblyName System.IO.Compression.FileSystem

    $source = if ($env:DROWSE_SOURCE) { $env:DROWSE_SOURCE } else { 'https://github.com/Ali-Abbas-eng/drowse/archive/refs/heads/main.zip' }
    # DROWSE_INSTALL puts a test copy in a folder of its own: no shortcuts, nothing started, Nodoff
    # left alone (unless DROWSE_NODOFF names a stand-in for it).
    $trial = [bool]$env:DROWSE_INSTALL
    $base = [IO.Path]::GetFullPath($(if ($trial) { $env:DROWSE_INSTALL } else { Join-Path $env:LOCALAPPDATA 'Drowse' })).TrimEnd('\')
    $nodoff = if ($env:DROWSE_NODOFF) { [IO.Path]::GetFullPath($env:DROWSE_NODOFF).TrimEnd('\') } elseif (-not $trial) { Join-Path $env:LOCALAPPDATA 'Nodoff' }
    $app = Join-Path $base 'app'
    $bin = Join-Path $base 'bin'
    $downloads = Join-Path $base 'downloads'
    $uv = Join-Path $bin 'uv.exe'
    $runtime = Join-Path $base 'runtime'
    $python = Join-Path $runtime 'python.exe'
    $electron = Join-Path $base 'electron\electron.exe'
    $programs = if ($trial) { $base } else { [Environment]::GetFolderPath('Programs') }
    $startup = [Environment]::GetFolderPath('Startup')

    # Every download is checked against the publisher's checksum before it is used.
    $uvVersion = '0.13.15'
    # Python from python.org is signed. Smart App Control blocks builds that are not.
    $pythonVersion = '3.12.10'
    $pythonHash = '8649692de846c56a7189d6dae5c322ab20deb1b5908b6f39426b62a36f39415d'
    # castLabs' Electron: Chromium with Widevine, so Netflix plays, and without Chrome's Google account and reporting.
    $electronVersion = 'v45.5.0+wvcus'
    $electronHash = '395da63f026e8327dee5dde28f493290ffd8ef6fa7b428dc46fbcd5ab9913dc5'
    $rcloneVersion = 'v1.76.1'  # streams from Proton Drive
    $rcloneHash = 'dd427474e0cdb8bf1461c742340c893f153ec7bede92e5c1c80659248ec1dfa8'
    $wireproxyVersion = 'v1.1.3'  # takes only the download browser through Proton VPN
    $wireproxyHash = 'bce041ea9fe0f8a3351301dcbe29cdf6a523bb25cf9c62f17ebb5699a8051d0f'
    $sevenZipVersion = '26.06'  # unpacks downloads, when 7-Zip is not on the PC already
    $sevenZipHash = '6dc822569e777d9a3ecd5ffcbc22b55600af87e6c5d9810a64e8566cf5a4af9f'
    $ollamaVersion = 'v0.40.26'  # the local AI that watches the download browser; NVIDIA only
    $ollamaHash = '29af00634c3e9122d0c48bc4973b96b5a1fd62ce359b0a25043c36c522bfc891'

    function Step($text) { Write-Host "`n$text" -ForegroundColor Yellow }
    function Invoke-Checked($what, [scriptblock]$command) {
        # Programs report progress on stderr, which must not count as a failure here.
        $ErrorActionPreference = 'Continue'
        & $command
        if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)." }
    }
    function Stop-Running($folder) {
        # Everything that runs from the folder: the app, its service and the tools it started.
        $running = @(Get-CimInstance Win32_Process | Where-Object {
            $_.ExecutablePath -and $_.ExecutablePath.StartsWith("$folder\", [StringComparison]::OrdinalIgnoreCase) })
        foreach ($process in $running) { Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue }
        if ($running) { Start-Sleep 1 }  # so Windows lets go of their files
    }
    function Remove-Link($path) {
        # Removes a folder link itself, never the folder it leads to.
        $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        if ($item -and $item.LinkType) { $item.Delete() }
    }
    function Get-File($url, $out) {
        $curl = Join-Path $env:SystemRoot 'System32\curl.exe'
        if (-not (Test-Path $curl)) { Invoke-WebRequest $url -OutFile $out -UseBasicParsing; return }
        $ErrorActionPreference = 'Continue'
        # Picks up where an interrupted install stopped.
        & $curl --fail --location --silent --show-error --retry 5 --retry-delay 3 --continue-at - --output $out $url
        if ($LASTEXITCODE -ne 0) {
            Remove-Item -LiteralPath $out -ErrorAction SilentlyContinue
            throw "Downloading $url failed (curl exit code $LASTEXITCODE). Check the connection, then run the installer again."
        }
    }
    function Get-Download($name, $url, $hash) {
        # An intact copy already on this PC saves the download: one left by an interrupted
        # install, or one in a folder that DROWSE_DOWNLOADS lists.
        $places = @($downloads, $bin) + @("$env:DROWSE_DOWNLOADS".Split(';') | Where-Object { $_ })
        foreach ($folder in $places) {
            $file = Join-Path $folder $name
            if ((Test-Path -LiteralPath $file -PathType Leaf) -and (Get-FileHash -LiteralPath $file).Hash -eq $hash) { return $file }
        }
        New-Item -ItemType Directory -Force $downloads | Out-Null
        $file = Join-Path $downloads $name
        Get-File $url "$file.part"
        if ((Get-FileHash -LiteralPath "$file.part").Hash -ne $hash) {
            Remove-Item -LiteralPath "$file.part"
            throw "$name was damaged while downloading. Please run the installer again."
        }
        Move-Item -LiteralPath "$file.part" -Destination $file -Force
        return $file
    }
    function Remove-Download($file) {
        # Only Drowse's own copy: never one from a folder of DROWSE_DOWNLOADS.
        if ($file.StartsWith("$base\", [StringComparison]::OrdinalIgnoreCase)) { Remove-Item -LiteralPath $file -Force }
    }
    function Expand-Download($file, $folder) {
        if (Test-Path -LiteralPath $folder) { Remove-Item -LiteralPath $folder -Recurse -Force }
        if ($file -like '*.zip') { [IO.Compression.ZipFile]::ExtractToDirectory($file, $folder); return }
        New-Item -ItemType Directory $folder | Out-Null
        Invoke-Checked "Unpacking $(Split-Path $file -Leaf)" { & (Join-Path $env:SystemRoot 'System32\tar.exe') -xzf $file -C $folder }
    }
    # Notes which version of a tool is installed, so the next run skips what is already there.
    function Get-Marker($tool, $version) { Join-Path $bin "$tool-$version.txt" }
    function Test-Tool($tool, $version, $exe) { (Test-Path -LiteralPath (Get-Marker $tool $version)) -and (Test-Path -LiteralPath $exe) }
    function Set-Marker($tool, $version) {
        Get-ChildItem -LiteralPath $bin -Filter "$tool-*.txt" | Remove-Item
        Set-Content -LiteralPath (Get-Marker $tool $version) 'Installed by Drowse'
    }

    if ([Environment]::OSVersion.Version.Build -lt 17763 -or -not [Environment]::Is64BitOperatingSystem) {
        throw 'Drowse needs 64-bit Windows 10 or 11.'
    }
    $gpu = [bool](Get-CimInstance Win32_VideoController | Where-Object Name -match 'NVIDIA')
    $ai = $gpu -and -not $env:DROWSE_NO_AI
    # Nodoff's own files, as opposed to the folder this installer leaves behind for its extension.
    $hasNodoff = $nodoff -and ((Test-Path "$nodoff\runtime") -or (Test-Path "$nodoff\settings.json") -or (Test-Path "$nodoff\app\nodoff"))
    New-Item -ItemType Directory -Force $base, $bin | Out-Null
    $temp = Join-Path ([IO.Path]::GetTempPath()) "drowse-$([guid]::NewGuid().ToString('N'))"
    $savedHome = $env:DROWSE_HOME

    try {
        New-Item -ItemType Directory $temp | Out-Null
        $env:DROWSE_HOME = $base  # where the speech model goes
        Step '1/7  Downloading Drowse'
        if (Test-Path $source -PathType Leaf) { Copy-Item $source "$temp\drowse.zip" }
        else { Get-File $source "$temp\drowse.zip" }
        Expand-Download "$temp\drowse.zip" "$temp\x"
        $new = Get-ChildItem "$temp\x" -Recurse -Filter pyproject.toml | Select-Object -First 1 -Expand DirectoryName
        if (-not $new) { throw 'The download does not contain Drowse.' }
        Stop-Running $base
        if ($hasNodoff) {
            # Only now that Drowse has downloaded: a failed download must leave Nodoff as it was.
            Write-Host '     Replacing Nodoff: your settings and history come along'
            Stop-Running $nodoff
            foreach ($name in 'settings.json', 'history.json', 'bookmarks.json', 'welcomed') {
                $from = Join-Path $nodoff $name
                if ((Test-Path $from) -and -not (Test-Path (Join-Path $base $name))) { Copy-Item $from $base }
            }
            # The speech model and Python are the ones Drowse uses: moved, not downloaded again.
            New-Item -ItemType Directory -Force "$base\models" | Out-Null
            if ((Test-Path "$nodoff\models\large-v3-turbo\model.bin") -and -not (Test-Path "$base\models\large-v3-turbo")) {
                Move-Item "$nodoff\models\large-v3-turbo" "$base\models\"
            }
            if ((Test-Path "$nodoff\runtime\$pythonVersion.txt") -and -not (Test-Path $runtime)) { Move-Item "$nodoff\runtime" $base }
            if (-not $trial) {
                foreach ($link in "$startup\Nodoff.lnk", "$programs\Nodoff.lnk") { Remove-Item $link -ErrorAction SilentlyContinue }
            }
        }
        New-Item -ItemType Directory -Force $app | Out-Null
        Get-ChildItem $app -Force | Remove-Item -Recurse -Force
        Get-ChildItem $new -Force | Copy-Item -Destination $app -Recurse -Force

        Step '2/7  Getting Python, just for Drowse'
        $old = Join-Path $base 'python'  # an unsigned build, used by the first version
        if (Test-Path $old) { Remove-Item $old -Recurse -Force }
        if (-not (Test-Path "$runtime\$pythonVersion.txt")) {
            $name = "python-$pythonVersion-amd64.zip"
            $zip = Get-Download $name "https://www.python.org/ftp/python/$pythonVersion/$name" $pythonHash
            Expand-Download $zip $runtime
            Set-Content "$runtime\$pythonVersion.txt" 'Installed by Drowse'
            Remove-Download $zip
        }
        if (-not (Test-Path $uv)) {
            $name = 'uv-x86_64-pc-windows-msvc.zip'
            $url = "https://github.com/astral-sh/uv/releases/download/$uvVersion/$name"
            $sum = Invoke-WebRequest "$url.sha256" -UseBasicParsing
            $text = if ($sum.Content -is [byte[]]) { [Text.Encoding]::ASCII.GetString($sum.Content) } else { $sum.Content }
            $zip = Get-Download $name $url $text.Trim().Split(' ')[0]
            Expand-Download $zip "$temp\uv"
            Get-ChildItem "$temp\uv" -Recurse -Filter *.exe | Copy-Item -Destination $bin -Force
            Remove-Download $zip
        }

        Step ('3/7  Installing libraries' + $(if ($gpu) { ', with NVIDIA support (over 1 GB the first time)' }))
        $extra = if ($gpu) { @('--extra', 'gpu') } else { @() }
        $list = Join-Path $base 'requirements.txt'
        Invoke-Checked 'Reading the list of libraries' {
            & $uv export --project $app --python $python --frozen --no-dev --no-emit-project --quiet --output-file $list @extra
        }
        Invoke-Checked 'Installing libraries' {
            & $uv pip sync --python $python --break-system-packages --require-hashes --link-mode copy $list
        }

        Step '4/7  Downloading the speech model (up to 1.6 GB the first time)'
        Push-Location $app
        try { Invoke-Checked 'Downloading the speech model' { & $python -m drowse --download } }
        finally { Pop-Location }

        Step '5/7  Getting the app window (160 MB the first time)'
        if (-not (Test-Tool 'electron' $electronVersion $electron)) {
            $name = "electron-$electronVersion-win32-x64.zip"
            $url = "https://github.com/castlabs/electron-releases/releases/download/$([uri]::EscapeDataString($electronVersion))/$name"
            $zip = Get-Download $name $url $electronHash
            Expand-Download $zip (Join-Path $base 'electron')
            Set-Marker 'electron' $electronVersion
            Remove-Download $zip
        }

        Step ('6/7  Getting the tools for Proton Drive, Proton VPN and unpacking' + $(if ($ai) { ', and the local AI (1.8 GB the first time)' }))
        if (-not (Test-Tool 'rclone' $rcloneVersion "$bin\rclone.exe")) {
            $name = "rclone-$rcloneVersion-windows-amd64.zip"
            $zip = Get-Download $name "https://downloads.rclone.org/$rcloneVersion/$name" $rcloneHash
            Expand-Download $zip "$temp\rclone"
            Get-ChildItem "$temp\rclone" -Recurse -Filter rclone.exe | Copy-Item -Destination $bin -Force
            Set-Marker 'rclone' $rcloneVersion
            Remove-Download $zip
        }
        if (-not (Test-Tool 'wireproxy' $wireproxyVersion "$bin\wireproxy.exe")) {
            $name = 'wireproxy_windows_amd64.tar.gz'
            $zip = Get-Download $name "https://github.com/windtf/wireproxy/releases/download/$wireproxyVersion/$name" $wireproxyHash
            Expand-Download $zip "$temp\wireproxy"
            Get-ChildItem "$temp\wireproxy" -Recurse -Filter wireproxy.exe | Copy-Item -Destination $bin -Force
            Set-Marker 'wireproxy' $wireproxyVersion
            Remove-Download $zip
        }
        $sevenZip = @("$env:ProgramFiles\7-Zip\7z.exe", "${env:ProgramFiles(x86)}\7-Zip\7z.exe") | Where-Object { Test-Path $_ }
        if (-not $sevenZip -and -not (Test-Tool '7-zip' $sevenZipVersion "$bin\7-Zip\7z.exe")) {
            $name = "7z$($sevenZipVersion -replace '\.')-x64.msi"
            $msi = Get-Download $name "https://github.com/ip7z/7zip/releases/download/$sevenZipVersion/$name" $sevenZipHash
            # An administrative install only unpacks the files into a folder: nothing is installed in Windows.
            $unpack = Start-Process msiexec.exe -ArgumentList '/a', "`"$msi`"", '/qn', "TARGETDIR=`"$temp\7z`"" -Wait -PassThru
            $exe = Get-ChildItem "$temp\7z" -Recurse -Filter 7z.exe -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($unpack.ExitCode -ne 0 -or -not $exe) { throw "Unpacking 7-Zip failed (exit code $($unpack.ExitCode))." }
            if (Test-Path "$bin\7-Zip") { Remove-Item "$bin\7-Zip" -Recurse -Force }
            Copy-Item $exe.DirectoryName "$bin\7-Zip" -Recurse
            Set-Marker '7-zip' $sevenZipVersion
            Remove-Download $msi
        }
        if ($ai -and -not (Test-Tool 'ollama' $ollamaVersion "$bin\ollama\ollama.exe")) {
            $name = 'ollama-windows-amd64.zip'
            $zip = Get-Download $name "https://github.com/ollama/ollama/releases/download/$ollamaVersion/$name" $ollamaHash
            Expand-Download $zip "$bin\ollama"
            Set-Marker 'ollama' $ollamaVersion
            Remove-Download $zip
        }

        if ($hasNodoff) {
            # Last, once Drowse is complete, what is left of Nodoff goes. A file a browser still holds
            # can stay behind; that must not stop the install.
            Remove-Link "$nodoff\app\extension"
            Remove-Item $nodoff -Recurse -Force -ErrorAction SilentlyContinue
            if (-not (Test-Path "$nodoff\app\extension")) {
                # A browser that loaded Nodoff's extension from Nodoff's folder still finds it there:
                # the folder now leads to Drowse's extension, which has the same id.
                New-Item -ItemType Directory -Force "$nodoff\app" | Out-Null
                New-Item -ItemType Junction -Path "$nodoff\app\extension" -Target "$app\extension" | Out-Null
            }
        }
    }
    finally {
        Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue
        if ((Test-Path $downloads) -and -not (Get-ChildItem $downloads -Force)) { Remove-Item $downloads }
        $env:DROWSE_HOME = $savedHome
    }

    Step '7/7  Finishing'
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut((Join-Path $programs 'Drowse.lnk'))
    $link.TargetPath = $electron
    $link.Arguments = "`"$app\app`""
    $link.WorkingDirectory = "$app\app"
    $link.IconLocation = Join-Path $app 'drowse\drowse.ico'
    $link.Description = 'Netflix, YouTube and your own shows, and it notices when you fall asleep'
    $link.Save()
    if ($trial) {
        Write-Host "`nA test copy of Drowse is in $base" -ForegroundColor Green
        return
    }
    # Drowse never starts with Windows, and Nodoff is gone.
    foreach ($old in "$startup\Drowse.lnk", "$startup\Nodoff.lnk", "$programs\Nodoff.lnk") { Remove-Item $old -ErrorAction SilentlyContinue }

    try { Start-Process $electron "`"$app\app`"" -WorkingDirectory "$app\app" }
    catch { throw "Windows would not start the Drowse window: $($_.Exception.Message)" }
    $running = $false
    foreach ($try in 1..90) {
        try {
            $state = Invoke-RestMethod 'http://127.0.0.1:47615/api/state' -TimeoutSec 2 -UseBasicParsing
            if ("$($state.folder)".TrimEnd('\') -eq $base) { $running = $true; break }
        }
        catch {}
        Start-Sleep 1
    }
    if (-not $running) {
        Push-Location $app
        try { Invoke-Checked 'Starting Drowse' { & $python -c 'import drowse.app' } }
        finally { Pop-Location }
        throw "Drowse did not start. See $base\drowse.log and $base\main-errors.log"
    }

    Write-Host "`nDrowse is installed, and its window is open. It is in the Start menu too." -ForegroundColor Green
    Write-Host @"

Netflix and YouTube in your browser can offer to switch to the app. For that, the window walks you
through adding the extension to your browsers. The extension folder is:
     $app\extension
"@
    if ($hasNodoff) {
        Write-Host @"
Nodoff's extension is now Drowse's. Click its reload button on your browser's extensions page, or
restart the browser.
"@
    }
    if (-not (Test-Path "$base\electron\electron.exe.sig")) {
        Write-Host @"

Netflix needs one more step, once: castLabs signs Drowse's copy of Chromium so that Netflix plays
in it. It is free. See "Netflix" in the README: https://github.com/Ali-Abbas-eng/drowse#netflix
"@
    }
}
