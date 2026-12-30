"""Computer-use output: Ayaka acting on the desktop.

Windows-first implementation with graceful degradation elsewhere:

  computer.status       — list open application windows
  computer.app          — launch or focus an application by name
  computer.type         — type text into the focused window
  computer.key          — press a key/chord (e.g. 'win', 'ctrl+v')
  computer.click        — click an absolute screen position
  computer.clipboard    — read/write the clipboard
  computer.screenshot   — capture the screen for vision input

Safety model: these tools act as the logged-in user, exactly like the
human would. The reasoning loop gates them behind the persona's tool
specification; nothing here escalates privileges.
"""

from __future__ import annotations

import asyncio
import platform
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

COMPUTER_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "computer.status",
        "description": "List open application windows (title + pid).",
        "parameters": {"type": "object", "properties": {}},
        "handler": "status",
    },
    {
        "name": "computer.app",
        "description": "Launch or focus an application, e.g. 'notepad', 'chrome'.",
        "parameters": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        "handler": "app",
    },
    {
        "name": "computer.type",
        "description": "Type text into the currently focused window.",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        "handler": "type",
    },
    {
        "name": "computer.key",
        "description": "Press a key or chord, e.g. 'enter', 'ctrl+v', 'win'.",
        "parameters": {
            "type": "object",
            "properties": {"keys": {"type": "string"}},
            "required": ["keys"],
        },
        "handler": "key",
    },
    {
        "name": "computer.click",
        "description": "Click an absolute screen position.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"}, "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right"]},
            },
            "required": ["x", "y"],
        },
        "handler": "click",
    },
    {
        "name": "computer.clipboard",
        "description": "Read ('action': 'read') or write ('action': 'write', 'text': ...) the clipboard.",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["read", "write"]},
                "text": {"type": "string"},
            },
            "required": ["action"],
        },
        "handler": "clipboard",
    },
    {
        "name": "computer.screenshot",
        "description": "Capture the screen to data/last_screenshot.png for vision input.",
        "parameters": {"type": "object", "properties": {}},
        "handler": "screenshot",
    },
]


async def run_computer_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    handler = _HANDLERS.get(name)
    if handler is None:
        return {"ok": False, "error": f"unknown computer tool: {name}"}
    try:
        return await handler(args)
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ----------------------------------------------------------------------
# shared Windows helpers
# ----------------------------------------------------------------------

def _is_windows() -> bool:
    return platform.system() == "Windows"


def _user32():
    import ctypes

    return ctypes.windll.user32


def _enum_windows() -> List[Dict[str, Any]]:
    if not _is_windows():
        return []
    import ctypes
    from ctypes import wintypes

    user32 = _user32()
    result: List[Dict[str, Any]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        result.append({"hwnd": hwnd, "title": buf.value, "pid": pid.value})
        return True

    user32.EnumWindows(callback, 0)
    return result


def _find_window(query: str) -> Optional[Dict[str, Any]]:
    q = query.lower()
    for w in _enum_windows():
        if q in w["title"].lower():
            return w
    return None


# ----------------------------------------------------------------------
# tool implementations
# ----------------------------------------------------------------------

async def _tool_status(_args: Dict[str, Any]) -> Dict[str, Any]:
    windows = _enum_windows()
    if not windows:
        return {"ok": True, "windows": [], "note": f"window enumeration unsupported or empty on {platform.system()}"}
    return {"ok": True, "windows": [{"title": w["title"], "pid": w["pid"]} for w in windows[:40]]}


async def _tool_app(args: Dict[str, Any]) -> Dict[str, Any]:
    name: str = args["name"]
    if _find_window(name):
        w = _find_window(name)
        _user32().SetForegroundWindow(w["hwnd"])
        return {"ok": True, "focused": w["title"]}
    # not running -> launch via start (Windows) / open (mac) / xdg-open
    cmd = f"start {name}" if _is_windows() else (f"open {name}" if platform.system() == "Darwin" else name)
    proc = subprocess.Popen(cmd, shell=True)
    await asyncio.sleep(1.0)
    return {"ok": True, "launched": name, "pid": proc.pid}


async def _tool_type(args: Dict[str, Any]) -> Dict[str, Any]:
    if not _is_windows():
        return {"ok": False, "error": f"computer.type not supported on {platform.system()}"}
    text: str = args["text"]
    # send WM_CHAR to the focused window via SendInput is complex; clipboard paste is the robust route
    clip_ok = await _tool_clipboard({"action": "write", "text": text})
    if not clip_ok.get("ok"):
        return clip_ok
    await _send_chord("ctrl")
    _press_vk(0x11, True)   # ctrl
    _press_vk(0x56, True)   # v
    _press_vk(0x56, False)
    _press_vk(0x11, False)
    return {"ok": True, "typed": text[:60], "method": "clipboard-paste"}


async def _send_chord(_s: str) -> None:
    await asyncio.sleep(0.05)


def _press_vk(vk: int, down: bool) -> None:
    _user32().keybd_event(vk, 0, 0 if down else 2, 0)


async def _tool_key(args: Dict[str, Any]) -> Dict[str, Any]:
    if not _is_windows():
        return {"ok": False, "error": f"computer.key not supported on {platform.system()}"}
    keys: str = args["keys"]
    vk_map = {
        "space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09,
        "esc": 0x1B, "escape": 0x1B, "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
        "win": 0x5B, "super": 0x5B, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
        "backspace": 0x08, "delete": 0x2E, "home": 0x24, "end": 0x23,
    }
    parts = [p for p in keys.lower().split("+") if p]
    held = []
    for p in parts[:-1] if len(parts) > 1 else []:
        vk = vk_map.get(p, ord(p.upper()) if len(p) == 1 else None)
        if vk:
            _press_vk(vk, True)
            held.append(vk)
    main = parts[-1] if parts else None
    vk = vk_map.get(main, ord(main.upper()) if main and len(main) == 1 else 0x0D)
    _press_vk(vk, True)
    await asyncio.sleep(0.02)
    _press_vk(vk, False)
    for hvk in reversed(held):
        _press_vk(hvk, False)
    return {"ok": True, "pressed": keys}


async def _tool_click(args: Dict[str, Any]) -> Dict[str, Any]:
    if not _is_windows():
        return {"ok": False, "error": f"computer.click not supported on {platform.system()}"}
    user32 = _user32()
    x, y = int(args["x"]), int(args["y"])
    user32.SetCursorPos(x, y)
    if args.get("button") == "right":
        user32.mouse_event(0x0008, 0, 0, 0, 0)  # RIGHTDOWN
        user32.mouse_event(0x0010, 0, 0, 0, 0)  # RIGHTUP
    else:
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
    return {"ok": True, "clicked": [x, y]}


async def _tool_clipboard(args: Dict[str, Any]) -> Dict[str, Any]:
    action = args.get("action", "read")
    try:
        if action == "read":
            proc = await asyncio.create_subprocess_exec(
                "powershell", "-c", "Get-Clipboard",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, _ = await proc.communicate()
            return {"ok": True, "text": out.decode("utf-8", errors="replace").strip()}
        text = args.get("text", "")
        proc = await asyncio.create_subprocess_exec(
            "powershell", "-c", f"Set-Clipboard -Value '{text.replace(chr(39), chr(39)*2)}'")
        await proc.communicate()
        return {"ok": True, "written": text[:60]}
    except FileNotFoundError:
        return {"ok": False, "error": "powershell not available"}


async def _tool_screenshot(_args: Dict[str, Any]) -> Dict[str, Any]:
    try:
        import mss

        out = Path("data") / "last_screenshot.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        with mss.mss() as sct:
            sct.shot(mon=1, output=str(out))
        return {"ok": True, "saved": str(out)}
    except ImportError:
        return {"ok": False, "error": "mss not installed (pip install mss)"}


_HANDLERS: Dict[str, Callable[[Dict[str, Any]], Any]] = {
    "computer.status": _tool_status,
    "computer.app": _tool_app,
    "computer.type": _tool_type,
    "computer.key": _tool_key,
    "computer.click": _tool_click,
    "computer.clipboard": _tool_clipboard,
    "computer.screenshot": _tool_screenshot,
}
