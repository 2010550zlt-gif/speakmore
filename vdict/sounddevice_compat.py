"""sounddevice 0.5.x ships a finished callback that deletes buffers it never got.

`_CallbackContext.finished_callback` runs `del self.data; del self.out`, but only
the playback path ever assigns `self.data` and only the recording path ever
assigns `self.out`. The missing attribute therefore raises inside the cffi
callback, Python reports it as "Exception ignored from cffi callback", and on
Windows a process without a console shows a modal "Python-CFI error" dialog.
The patched callback releases whichever buffers actually exist.
"""
from __future__ import annotations

_PATCH_FLAG = "_voicedict_tolerant_finished_callback"


def _tolerant_finished_callback(self):
    self.event.set()
    for name in ("data", "out"):
        self.__dict__.pop(name, None)
    stream = getattr(self, "stream", None)
    if stream is not None:
        stream._callback = None
        stream._finished_callback = None


def patch(module=None) -> bool:
    """Install the tolerant finished callback; False when sounddevice is unavailable."""
    if module is None:
        try:
            import sounddevice as module
        except Exception:
            return False
    context = getattr(module, "_CallbackContext", None)
    if context is None:
        return False
    if getattr(context, _PATCH_FLAG, False):
        return True
    context.finished_callback = _tolerant_finished_callback
    setattr(context, _PATCH_FLAG, True)
    return True


def load():
    """Import sounddevice with the tolerant finished callback already installed."""
    import sounddevice as sd

    patch(sd)
    return sd
