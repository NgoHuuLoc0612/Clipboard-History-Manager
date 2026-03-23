"""
Clipboard Monitor — cross-platform daemon that polls the system clipboard
and pushes new entries to all connected WebSocket clients.
"""

import asyncio
import logging
import platform
import subprocess
import time
from typing import Callable, Optional

logger = logging.getLogger("clipboard_monitor")

# ── platform detection ────────────────────────────────────────────────────────

_SYSTEM = platform.system()


def _read_clipboard_text() -> Optional[str]:
    """Read current clipboard text. Returns None on error or empty."""
    try:
        if _SYSTEM == "Darwin":
            return subprocess.check_output(["pbpaste"], timeout=1).decode("utf-8", errors="ignore")

        elif _SYSTEM == "Linux":
            for cmd in [["xclip", "-selection", "clipboard", "-o"],
                        ["xsel", "--clipboard", "--output"],
                        ["wl-paste", "--no-newline"]]:
                try:
                    return subprocess.check_output(cmd, timeout=1,
                                                   stderr=subprocess.DEVNULL
                                                   ).decode("utf-8", errors="ignore")
                except (FileNotFoundError, subprocess.CalledProcessError):
                    continue
            return None

        elif _SYSTEM == "Windows":
            # Dùng pyperclip — xử lý Windows clipboard chuẩn và ổn định hơn ctypes thô
            try:
                import pyperclip
                return pyperclip.paste()
            except Exception:
                pass

            # Fallback: ctypes với return type đúng (fix lỗi 64-bit pointer truncation)
            import ctypes
            import ctypes.wintypes as wt

            CF_UNICODETEXT = 13
            kernel32 = ctypes.windll.kernel32
            user32 = ctypes.windll.user32

            # Phải set restype để tránh truncate pointer 64-bit
            user32.GetClipboardData.restype = wt.HANDLE
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [wt.HANDLE]

            if not user32.OpenClipboard(None):
                return None
            try:
                h = user32.GetClipboardData(CF_UNICODETEXT)
                if not h:
                    return None
                ptr = kernel32.GlobalLock(h)
                if not ptr:
                    return None
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(h)
            finally:
                user32.CloseClipboard()

        return None
    except Exception as e:
        logger.debug(f"Clipboard read error: {e}")
        return None


def _get_active_app() -> Optional[str]:
    """Best-effort: return the active application name."""
    try:
        if _SYSTEM == "Darwin":
            script = 'tell application "System Events" to get name of first application process whose frontmost is true'
            return subprocess.check_output(["osascript", "-e", script],
                                           timeout=1).decode().strip()
        elif _SYSTEM == "Linux":
            wid = subprocess.check_output(["xdotool", "getactivewindow"],
                                          timeout=1, stderr=subprocess.DEVNULL).decode().strip()
            name = subprocess.check_output(["xdotool", "getwindowname", wid],
                                           timeout=1).decode().strip()
            return name[:64]
        elif _SYSTEM == "Windows":
            import ctypes
            import ctypes.wintypes as wt

            user32 = ctypes.windll.user32
            # Set return types đúng
            user32.GetForegroundWindow.restype = wt.HWND
            user32.GetWindowTextLengthW.argtypes = [wt.HWND]
            user32.GetWindowTextW.argtypes = [wt.HWND, ctypes.c_wchar_p, ctypes.c_int]

            hwnd = user32.GetForegroundWindow()
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return None
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value[:64]
    except Exception:
        pass
    return None


# ── async monitor ─────────────────────────────────────────────────────────────

class ClipboardMonitor:
    """
    Polls the clipboard every `interval` seconds.
    Calls `on_new_clip(content, source_app)` for each new unique entry.
    """

    def __init__(self, interval: float = 0.8):
        self.interval = interval
        self._last: Optional[str] = None
        self._running = False
        self._callbacks: list[Callable] = []
        self._stats = {"polls": 0, "captures": 0, "errors": 0, "started_at": None}

    def add_callback(self, fn: Callable):
        self._callbacks.append(fn)

    def remove_callback(self, fn: Callable):
        self._callbacks.remove(fn)

    @property
    def stats(self) -> dict:
        return dict(self._stats)

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self):
        if self._running:
            return
        self._running = True
        self._stats["started_at"] = time.time()
        logger.info(f"ClipboardMonitor started (platform={_SYSTEM}, interval={self.interval}s)")
        await self._loop()

    async def stop(self):
        self._running = False
        logger.info("ClipboardMonitor stopped")

    async def _loop(self):
        while self._running:
            try:
                self._stats["polls"] += 1
                text = await asyncio.get_event_loop().run_in_executor(None, _read_clipboard_text)

                if text and text != self._last and len(text.strip()) > 0:
                    self._last = text
                    self._stats["captures"] += 1
                    source = await asyncio.get_event_loop().run_in_executor(None, _get_active_app)
                    for cb in list(self._callbacks):
                        try:
                            if asyncio.iscoroutinefunction(cb):
                                await cb(text, source)
                            else:
                                cb(text, source)
                        except Exception as e:
                            logger.warning(f"Callback error: {e}")
            except Exception as e:
                self._stats["errors"] += 1
                logger.debug(f"Monitor loop error: {e}")

            await asyncio.sleep(self.interval)


# Singleton
monitor = ClipboardMonitor(interval=0.8)
