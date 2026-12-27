# Drowse

For people who fall asleep to Netflix (or YouTube).

At night, Drowse quietly asks "Still watching?" in a thin strip along the bottom of the screen. The show keeps playing. Say **yes** and it leaves you alone for a while. If the bar crosses the screen and you haven't answered, you're asleep, so it shuts the PC down. The next time you open that show, it continues from the moment it asked.

> [!WARNING]
> Drowse shuts Windows down by force. **Unsaved work in other programs is lost.** Turn on practice mode in the settings to try everything without a shutdown.

## Install

You need Windows 10 or 11, and a Chromium browser: Vivaldi, Chrome, Edge, Brave, Opera or Chromium. Firefox isn't supported. Paste this into PowerShell:

```powershell
irm https://raw.githubusercontent.com/Ali-Abbas-eng/drowse/main/install.ps1 | iex
```

With an NVIDIA graphics card it takes about 4 GB of disk space. Without one it uses a smaller speech model on the processor.

When it finishes, the Drowse window opens. It finds every browser on the PC and, for each one, opens its extensions page and walks you through the three clicks browsers require (they don't let installers add extensions by themselves). Each card turns green once the extension is in. Then it lets you test the microphone and set the timing.

To see it work, right-click the moon next to the clock and choose **Show me a practice check**.

Run the same command again to update. The extension reloads itself when the app changes. To remove everything:

```powershell
irm https://raw.githubusercontent.com/Ali-Abbas-eng/drowse/main/uninstall.ps1 | iex
```

## Turn it on and off

The Drowse window opens on one big switch, with a line below it saying what will happen tonight. The Start menu and the moon next to the clock open the same window, and the moon's right-click menu has the same switch.

- **On:** Drowse works every night during the hours you set, and starts with Windows.
- **Off:** it doesn't ask, listen, press Netflix's buttons or shut the PC down. It stays off through restarts and updates until you switch it on.

To skip a single night, say "stop asking tonight" when it asks.

## What you can say

| Say | What happens |
| --- | --- |
| "Yes", "I'm still here", "I'm awake" | Asks again in 20 minutes |
| "Give me 30 more minutes" | Asks again after that long |
| "After this episode" | Shuts down when the episode ends |
| "Stop asking tonight" | Leaves you alone until the next night |
| "No", "good night" | Shuts down after 10 seconds |
| "Shut down now" | The same, and works at any time while Drowse is on duty |
| "Stop", "wait" | Cancels a 10-second countdown |

Any key or a mouse movement also counts as yes. If it hears you but can't make out the words, you get one extra minute, once per check.

## When it asks

- Between 9 pm and 6 am, while Netflix or YouTube plays: first after 30 minutes, then every 20. You have 2 minutes to answer. Adverts on YouTube don't count.
- **It learns when you fall asleep.** After three nights, the first check moves to the median of the nights so far, recent nights counting more. Half the time you'll still be awake to answer it, and each night sharpens the guess. You can turn this off and set it by hand.
- Using the mouse or keyboard restarts the wait.
- If you pause, the clock stops. If Netflix stops by itself, the clock keeps going, so Netflix's own "Are you still watching?" can't leave the PC on all night.
- **If no microphone works, the PC shuts down on time without showing the message.** Moving the mouse or pressing a key still counts as being awake. You can change this in the settings. If only speech recognition fails, it still asks, and you answer with a key or the mouse.

- Optionally, the volume slowly fades to a third once you've shown no sign of life for 10 minutes.

Double-click the moon to open the window. It has dials for every timing, a ring for the on-duty hours, a chart of when you fell asleep each night (also as a table and a CSV download), a microphone test, and the browser setup.

## Keeping Netflix going

While Drowse is on, day or night, the extension presses Netflix's own buttons for you:

- "Are you still watching?": it answers yes, so Drowse is the only one asking.
- **Skip Intro** and **Skip Recap**.
- **Next Episode**, as soon as the end credits offer it.

Each has its own switch in the settings. If Drowse is off, it presses nothing, because then nothing would turn the PC off after you fall asleep.

## Privacy

Everything runs on your computer. Speech is recognised by [Whisper](https://github.com/openai/whisper) large-v3-turbo through [faster-whisper](https://github.com/SYSTRAN/faster-whisper). Drowse uses the internet only to install.

The microphone is on only while Drowse is on duty. Sound stays in memory for a few seconds and is never saved, and neither are the words it hears. Drowse also listens to what the PC itself is playing and ignores those words, so an actor's "yes" doesn't count as yours.

## How it works

| Part | Job |
| --- | --- |
| [extension/](extension) | Reads what Netflix is playing, seeks, lowers the volume during a check, and offers to switch to the app |
| [native.py](drowse/native.py) | Lets the extension open the app: the browser starts it only when you choose to switch |
| [engine.py](drowse/engine.py) | Decides when to ask and when to shut down |
| [audio.py](drowse/audio.py) | Picks the microphone and captures what the PC is playing |
| [speech.py](drowse/speech.py), [intents.py](drowse/intents.py) | Turn speech into an answer |
| [overlay.py](drowse/overlay.py) | Draws the strip |
| [sleep.py](drowse/sleep.py), [diary.py](drowse/diary.py) | Learn when you tend to fall asleep, and keep the numbers it learns from |
| [browsers.py](drowse/browsers.py) | Finds browsers and whether the extension is in them |
| [ui/](drowse/ui) | The Drowse window |

The extension talks to the app at `127.0.0.1:47615`, which only accepts that extension and its own window.

To work on it, install [uv](https://docs.astral.sh/uv/) and run:

```powershell
uv sync --extra gpu
uv run pytest
$env:DROWSE_NO_SHUTDOWN = 1; uv run python -m drowse
```

Drowse is not affiliated with Netflix or YouTube. It relies on parts of their websites that can change without notice.

## License

[MIT](LICENSE). [flow.js](extension/flow.js) uses code from [EndlessFlix](https://github.com/jeed2424/EndlessFlix), also under the [MIT License](extension/ENDLESSFLIX-LICENSE.txt).
