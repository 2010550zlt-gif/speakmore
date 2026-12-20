"""Test-only launcher: run the real product with synthetic hotkey acceptance.

Only the in-memory constant LLKHF_INJECTED is cleared so keybd_event-generated
hotkeys reach the low-level hook (same approach as validation/acceptance_cli.py).
Real microphone, real ASR, real paste path; product file is not modified.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import voicedict  # noqa: E402

voicedict.LLKHF_INJECTED = 0
raise SystemExit(voicedict.main())
