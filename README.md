# Nodoff

For people who fall asleep to Netflix.

At night, Nodoff quietly asks "Still watching?" in a thin strip along the bottom of the screen. The show keeps playing. Say **yes** and it leaves you alone for a while. If the bar crosses the screen and you haven't answered, you're asleep, so it shuts the PC down. The next time you open that show, it continues from the moment it asked.

> [!WARNING]
> Nodoff shuts Windows down by force. **Unsaved work in other programs is lost.** Turn on practice mode in the settings to try everything without a shutdown.

## Install

You need Windows 10 or 11, and Vivaldi, Chrome, Edge or Brave. Paste this into PowerShell:

```powershell
irm https://raw.githubusercontent.com/Ali-Abbas-eng/nodoff/main/install.ps1 | iex
```

With an NVIDIA graphics card it takes about 4 GB of disk space. Without one it uses a smaller speech model on the processor.

Browsers don't let installers add extensions, so there is one step to do by hand, once:

1. Open `vivaldi://extensions` (or `chrome://extensions`) and turn on **Developer mode**.
2. Click **Load unpacked**, paste the folder the installer put on your clipboard, and press **Select Folder**.
3. Reload any Netflix tab that was already open.

To see it work, right-click the moon next to the clock and choose **Show me a practice check**.

Run the same command again to update, then press the reload button on the extension's card. To remove everything:

```powershell
irm https://raw.githubusercontent.com/Ali-Abbas-eng/nodoff/main/uninstall.ps1 | iex
```

## Turn it off

Right-click the moon and choose **Turn off completely**. Nodoff stops at once and no longer starts with Windows. Updating doesn't turn it back on. To use it again, open Nodoff from the Start menu and tick **Start with Windows** in the same menu.

## What you can say

| Say | What happens |
| --- | --- |
| "Yes", "I'm still here", "I'm awake" | Asks again in 20 minutes |
| "Give me 30 more minutes" | Asks again after that long |
| "After this episode" | Shuts down when the episode ends |
| "Stop asking tonight" | Leaves you alone until the next night |
| "No", "good night" | Shuts down after 10 seconds |
| "Shut down now" | The same, and works at any time while Nodoff is on duty |
| "Stop", "wait" | Cancels a 10-second countdown |

Any key or a mouse movement also counts as yes. If it hears you but can't make out the words, you get one extra minute, once per check.

## When it asks

- Between 9 pm and 6 am, while Netflix plays: first after 30 minutes, then every 20. You have 2 minutes to answer.
- Using the mouse or keyboard restarts the wait.
- If you pause, the clock stops. If Netflix stops by itself, the clock keeps going, so Netflix's own "Are you still watching?" can't leave the PC on all night.
- **If no microphone works, the PC shuts down on time without showing the message.** Moving the mouse or pressing a key still counts as being awake. You can change this in the settings. If only speech recognition fails, it still asks, and you answer with a key or the mouse.

Double-click the moon to change any of this and to see when you fell asleep on past nights.

## Privacy

Everything runs on your computer. Speech is recognised by [Whisper](https://github.com/openai/whisper) large-v3-turbo through [faster-whisper](https://github.com/SYSTRAN/faster-whisper). Nodoff uses the internet only to install.

The microphone is on only while Nodoff is on duty. Sound stays in memory for a few seconds and is never saved, and neither are the words it hears. Nodoff also listens to what the PC itself is playing, so it can tell an actor's "yes" from yours.

## How it works

| Part | Job |
| --- | --- |
| [extension/](extension) | Reads what Netflix is playing, seeks, and lowers the volume during a check |
| [engine.py](nodoff/engine.py) | Decides when to ask and when to shut down |
| [audio.py](nodoff/audio.py) | Picks the microphone and removes the show's sound from it |
| [speech.py](nodoff/speech.py), [intents.py](nodoff/intents.py) | Turn speech into an answer |
| [overlay.py](nodoff/overlay.py) | Draws the strip |

The extension talks to the app at `127.0.0.1:47615`, which only accepts that extension and its own settings page.

To work on it, install [uv](https://docs.astral.sh/uv/) and run:

```powershell
uv sync --extra gpu
uv run pytest
$env:NODOFF_NO_SHUTDOWN = 1; uv run python -m nodoff
```

Nodoff is not affiliated with Netflix. It relies on parts of Netflix's website that can change without notice.

## License

[MIT](LICENSE)
