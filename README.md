# Drowse

A streaming app for people who fall asleep watching.

Netflix, YouTube and your own films and shows on Proton Drive play in one window. At night, Drowse learns when you tend to drift off. When you have probably fallen asleep, it asks "Still watching?" in a thin strip along the bottom of the screen. The show keeps playing. Say **yes** and it leaves you alone. If the bar crosses the screen with no answer, it shuts the PC down. The next time you open that show, it picks up from just before you fell asleep.

> [!WARNING]
> Drowse shuts Windows down by force. **Unsaved work in other programs is lost.** Turn on practice mode in Settings to try everything without a shutdown.

## Install

You need 64-bit Windows 10 or 11. Paste this into PowerShell:

```powershell
irm https://raw.githubusercontent.com/Ali-Abbas-eng/drowse/main/install.ps1 | iex
```

It needs no administrator rights. Everything goes in `%LOCALAPPDATA%\Drowse`, apart from a Start-menu shortcut and, so the extension can open the app, a registry entry for each browser. Each download is checked against its publisher's checksum:

| What | Why |
| --- | --- |
| [castLabs Electron](https://github.com/castlabs/electron-releases) | The window: Chromium with Widevine, so Netflix plays. No Google account, no sync, no usage reports |
| Python 3.12 from python.org, with its libraries | Listening, timing and shutting down |
| Whisper large-v3-turbo (small.en without an NVIDIA card) | Speech recognition, on this PC |
| [rclone](https://rclone.org) | Streams from and uploads to Proton Drive |
| [wireproxy](https://github.com/windtf/wireproxy) | Sends the download browser, and only it, through Proton VPN |
| [7-Zip](https://www.7-zip.org), only if it isn't on the PC | Unpacks downloads |
| [Ollama](https://ollama.com), NVIDIA cards only | The local AI behind search and downloads |

That's about 7 GB with an NVIDIA graphics card and about 1.5 GB without one. The local AI downloads its model (about 6 GB) the first time search or a download needs it.

When it finishes, the Drowse window opens and walks you through a short setup. Drowse doesn't start with Windows: open it from the Start menu.

If Nodoff is installed, Drowse replaces it. Your settings, nights and resume points come along, Nodoff's speech model and Python are reused, and its shortcuts go.

Run the same command again to update. Your sign-ins, settings, nights and what Drowse has learned are kept. To remove everything, including those:

```powershell
irm https://raw.githubusercontent.com/Ali-Abbas-eng/drowse/main/uninstall.ps1 | iex
```

## Setting up

These need you, once each.

- **Sign in** to Netflix and YouTube in the Drowse window. The sign-ins stay on this PC, in Drowse's folder.
- **Netflix** needs castLabs to sign Drowse's copy of Chromium. See [Netflix](#netflix) below.
- **Proton Drive:** connect it on the Proton Drive page. Drowse plays the videos in your Drive's `Library` folder: films in `Library/Movies`, shows in `Library/TV Shows`, anything else in `Library/Other`.
- **Posters and details** come from The Movie Database. Make a free account at themoviedb.org, then copy the API key from Settings → API into Drowse's Search page.
- **Downloads** go through Proton VPN. Sign in at account.protonvpn.com, go to Downloads → WireGuard configuration, download a `.conf` file and choose it on Drowse's Downloads page.
- **"Switch to the app?"** On the Browsers page, Drowse finds your Chromium browsers (Vivaldi, Chrome, Edge, Brave, Opera, Chromium) and walks you through adding its extension. Browsers don't let installers add extensions themselves. Firefox isn't supported.

Your Proton sign-in, the VPN file and the TMDB key are kept only on this PC, encrypted with a key Windows holds for your account.

### Netflix

Netflix only plays in apps whose Widevine module is signed. castLabs signs Drowse's copy of Chromium for free once you have an account with their EVS service. castLabs' own instructions are written for Linux and macOS. On Windows, once Drowse is installed, paste this into PowerShell:

```powershell
$drowse = "$env:LOCALAPPDATA\Drowse"
& "$drowse\bin\uv.exe" pip install --python "$drowse\runtime\python.exe" --break-system-packages castlabs-evs
& "$drowse\runtime\python.exe" -m castlabs_evs.account signup
& "$drowse\runtime\python.exe" -m castlabs_evs.vmp sign-pkg "$drowse\electron"
```

`signup` asks for your details and e-mails you a code. If the installer ever mentions this step again after an update, the window's Chromium changed: run the last line again.

## Watching

- **Overview:** what you were watching, across Netflix, YouTube and your Library, then your films, shows and other videos.
- **Netflix:** what you've watched, read from your viewing activity, and Netflix search. Nothing Netflix suggests.
- **YouTube:** videos you started and haven't finished, and YouTube search.
- **Search:** describe what you want, even vaguely. The local AI guesses what you mean, TMDB says what it is, and Drowse shows where you can watch it: your Library, Netflix or YouTube.

Drowse presses Netflix's own buttons for you, day or night: "Are you still watching?" (so Drowse is the only one asking), **Skip Intro**, **Skip Recap** and **Next Episode**. Each has its own switch in Settings.

## Finding what you don't have

When something isn't anywhere you can watch it, Search offers **Find it**. That opens a small browser that only works through Proton VPN, and stops loading anything if the tunnel drops. Nothing else on the PC goes through the tunnel. In it you can either stream the film or download a file.

### Streaming it

Find a site that streams it and start it playing. When Drowse sees the video, the toolbar shows **Watch in Drowse**; for a show, check the season and episode it guessed from the page. Click it and the small browser closes. The film then plays in Drowse's own player, with sleep mode, just like Netflix.

From then on it's in your library: search for it, or look in Overview or Library, and it says **In your library, streaming**. It still plays from the site, through the VPN, so it needs the internet. If the site moves it, the player offers **Find the stream again**.

**Download to your library** saves it in the background, with nothing playing: the whole film, then into your Proton Drive Library like any other download. After that it plays from your Library.

Drowse only uses streams that aren't protected. A site that uses DRM or encrypts its stream gets a message saying so, and you can try another site.

### Downloading a file

You find the file and click through to it yourself. Drowse doesn't solve CAPTCHAs or click for you. It notes the steps, so next time it can start you in the right place, but it never records passwords, card numbers, e-mail addresses or any other personal field.

When the download starts, the window hides. Drowse then:

1. unpacks it, archives inside archives included, trying the passwords saved for that site first, then asking you;
2. works out which film or episodes it is, with the local AI's help for odd file names;
3. uploads it to your Library on Proton Drive, per episode or per season, with the details from TMDB.

## Sleep mode

Sleep mode is on during the hours you set (9 pm to 6 am at first). The switch in the window turns it on or off for tonight only. So does saying "sleep mode on" or "sleep mode off" while something plays. After tonight, the hours decide again.

While it's on, Drowse estimates, minute by minute, the chance that you've fallen asleep. It learns that from your own nights: the time, how long you've been watching, and whether you napped earlier. It adds what it notices right now: the mouse and keyboard, sounds in the room, and your answers.

It asks when there's a fair chance you've been asleep longer than you chose on the Timing page:

| Catch | Asks when you may have been asleep for |
| --- | --- |
| Fast | about 5 minutes |
| Balanced | about 10 minutes |
| Gentle | about 20 minutes |

It never goes more than 45 minutes without a sign that you're awake. When it asks, you have 2 minutes to answer, **and only your voice answers**. The mouse or keyboard tells Drowse you're awake, but they don't answer a check. If it hears you but can't make out the words, you get one extra minute.

If no microphone works, Drowse can't hear an answer, so by default it shuts down on time without asking. Settings can make it accept a key or the mouse instead, or skip the checks.

**Your nights** shows when you fell asleep each night, the curve Drowse has learned with its uncertainty, a table and a CSV download.

## What you can say

| Say | What happens |
| --- | --- |
| "Yes", "I'm still here", "I'm awake" | Leaves you alone until you might be asleep again |
| "Give me 30 more minutes" | Asks again after that long |
| "After this episode" | Shuts down when the episode ends |
| "Sleep mode off", "stop asking tonight", "no limits" | Sleep mode off for tonight |
| "Sleep mode on" | Sleep mode on for tonight, even outside your hours |
| "No", "good night" | Shuts down after 10 seconds |
| "Shut down now" | The same, at any time while sleep mode is on |
| "Stop", "wait" | Cancels the 10-second countdown |

## "Switch to the app?"

On Netflix or YouTube in your usual browser, the extension shows a small card in the corner offering to switch to Drowse. Choose **Switch to the app** and the same video opens in Drowse, where you left it, and the browser tab closes. Otherwise the card goes away by itself after 15 seconds.

Once you've clicked **Switch to the app** in 7 of your last 10 visits to a site, switching becomes the default there. The card then counts down 15 seconds and switches, unless you click **No, Stay Here**.

## Privacy

Speech is recognised on this PC by [Whisper](https://github.com/openai/whisper) through [faster-whisper](https://github.com/SYSTRAN/faster-whisper), and the local AI runs on this PC too. There's no webcam use.

The microphone is on while sleep mode is on and something plays. While sleep mode is off, it listens for "sleep mode on" while something plays, unless you turn that off in Settings. Sound stays in memory for a few seconds and is never saved, and neither are the words it hears. Drowse also listens to what the PC itself plays and ignores those words, so an actor's "yes" doesn't count as yours. To learn your nights, it keeps a few numbers per minute, never sound or words.

Drowse connects only to the sites you open, Proton (Drive and VPN), TMDB (what you search for, and posters), castLabs (once, for the signature) and Google's update service. That last one supplies the Widevine module Netflix needs, the same way Chrome gets it.

## How it works

| Part | Job |
| --- | --- |
| [app/main.js](app/main.js) | The window, the sites, and starting the service |
| [netflix.js](app/netflix.js), [youtube.js](app/youtube.js) | Your Netflix and YouTube, without suggestions |
| [drive.js](app/drive.js) | Proton Drive through rclone: sign-in, the Library, streaming and uploads |
| [search.js](app/search.js) | What you mean (local AI), what it is (TMDB), where to watch it |
| [fetcher.js](app/fetcher.js), [vpn.js](app/vpn.js), [unpack.js](app/unpack.js) | The download browser, its VPN, and unpacking |
| [streams.js](app/streams.js) | Streams found in the download browser: playing them, and downloading them later |
| [ai.js](app/ai.js) | The local AI, loaded only while needed |
| [engine.py](drowse/engine.py) | Decides when to ask and when to shut down |
| [sleep.py](drowse/sleep.py), [diary.py](drowse/diary.py) | Learn when you tend to fall asleep, and keep the numbers it learns from |
| [audio.py](drowse/audio.py) | Picks the microphone and captures what the PC is playing |
| [speech.py](drowse/speech.py), [intents.py](drowse/intents.py) | Turn speech into an answer |
| [overlay.py](drowse/overlay.py) | Draws the strip |
| [ui/](drowse/ui) | The sleep pages of the window |
| [extension/](extension) | Netflix's buttons, and the "switch to the app?" card in your browser |
| [native.py](drowse/native.py) | Lets the extension open the app. The browser starts it only when you switch |

The extension and the window talk to the service at `127.0.0.1:47615`, which accepts only them.

To work on it, install [uv](https://docs.astral.sh/uv/) and Node.js, then run:

```powershell
uv sync --extra gpu
uv run pytest
cd app; npm install
$env:DROWSE_PYTHON = "$PWD\..\.venv\Scripts\pythonw.exe"; $env:DROWSE_NO_SHUTDOWN = 1; npm start
```

Drowse is not affiliated with Netflix, YouTube, Proton or castLabs. It relies on parts of their websites that can change without notice.

## License

[MIT](LICENSE). [flow.js](extension/flow.js) uses code from [EndlessFlix](https://github.com/jeed2424/EndlessFlix), also under the [MIT License](extension/ENDLESSFLIX-LICENSE.txt).
