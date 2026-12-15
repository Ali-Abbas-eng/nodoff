"""Nodoff: asks if you are still watching, and shuts the PC down if you are not."""

import sys
import types

# faster-whisper imports PyAV to read audio files. Nodoff only hands it sound from memory,
# so PyAV is not installed (see pyproject.toml) and an empty stand-in satisfies the import.
sys.modules.setdefault("av", types.ModuleType("av"))

__version__ = "1.0.0"
