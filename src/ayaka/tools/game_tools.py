"""Gaming capabilities output: Ayaka interacting with games.

v1 is deliberately generic and OS-level — no per-game memory reading
(that's a later phase with specific integrations). What ships now:

  game.status      — which game-like windows are running
  game.press       — send a key/chord to a game window (background-safe
                     where the OS allows)
  game.click       — click at a position in a game window
  game.screenshot  — capture a game window for vision input

These are exposed both as internal tools (Ayaka's reasoning loop can
call them while thinking) and through the MCP server (external
clients drive the same capabilities). Windows is the primary target
(PyWin32 SendInput via pyautogui fallback); other OSes degrade to
no-ops with clear errors.
"""

from __future__ import annotations

import asyncio
import platform
from typing import Any, Callable, Dict, List, Optional

GAME_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "game.status",
        "description": "List windows that look like running games (by title). Returns titles + process names.",
        "parameters": {"type": "object", "properties": {}},
        "handler": "status",
    },
    {
        "name": "game.press",
        "description": "Press a key or chord (e.g. 'w', 'space', 'ctrl+d') in a game window. Focuses the window first.",
        "parameters": {
            "type": "object",
            "properties": {
                "keys": {"type": "string", "description": "Key or chord, e.g. 'w' or 'ctrl+shift+m'."},
                "window": {"type": "string", "description": "Part of the game window title to target."},
                "repeat": {"type": "integer", "description": "Times to press (default 1)."},
            },
            "required": ["keys"],
        },
        "handler": "press",
    },
    {
        "name": "game.click",
        "description": "Click at a position inside a game window.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"}, "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "window": {"type": "string", "description": "Part of the game window title to target."},
            },
            "required": ["x", "y"],
        },
        "handler": "click",
    },
    {
        "name": "game.screenshot",
        "description": "Capture a game window screenshot to data/last_game_screenshot.png for vision input.",
        "parameters": {
            "type": "object",
            "properties": {"window": {"type": "string"}},
        },
        "handler": "screenshot",
    },
]


async def run_game_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Dispatch a game tool call. Returns a JSON-serializable dict."""
    handler = _HANDLERS.get(name)
    if handler is None:
        return {"ok": False, "error": f"unknown game tool: {name}"}
    try:
        return await handler(args)
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ----------------------------------------------------------------------
# window enumeration (Windows via ctypes; other OSes report unsupported)
# ----------------------------------------------------------------------

def _enum_windows() -> List[Dict[str, str]]:
    if platform.system() != "Windows":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    result: List[Dict[str, str]] = []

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


def _find_window(query: Optional[str]) -> Optional[Dict[str, str]]:
    windows = _enum_windows()
    if not windows:
        return None
    if not query:
        return windows[0]
    q = query.lower()
    for w in windows:
        if q in w["title"].lower():
            return w
    return None


async def _tool_status(_args: Dict[str, Any]) -> Dict[str, Any]:
    windows = _enum_windows()
    if windows == []:
        return {"ok": True, "windows": [], "note": "no visible windows enumerated"}
    return {"ok": True, "windows": [{"title": w["title"], "pid": w["pid"]} for w in windows[:30]]}


async def _tool_press(args: Dict[str, Any]) -> Dict[str, Any]:
    if platform.system() != "Windows":
        return {"ok": False, "error": f"game.press not supported on {platform.system()}"}
    window = _find_window(args.get("window"))
    if window is None:
        return {"ok": False, "error": "target game window not found"}
    import ctypes

    user32 = ctypes.windll.user32
    user32.SetForegroundWindow(window["hwnd"])
    await asyncio.sleep(0.15)
    keys: str = args["keys"]
    repeat: int = int(args.get("repeat", 1))
    # map common key names to virtual key codes
    vk_map = {
        "space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09,
        "esc": 0x1B, "escape": 0x1B, "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
        "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    }

    for _ in range(max(1, repeat)):
        parts = [p for p in keys.lower().split("+") if p]
        held = []
        for p in parts[:-1]:
            vk = vk_map.get(p, ord(p.upper()) if len(p) == 1 else None)
            if vk:
                user32.keybd_event(vk, 0, 0, 0)
                held.append(vk)
        main = parts[-1] if parts else None
        vk = vk_map.get(main, ord(main.upper()) if main and len(main) == 1 else 0x20)
        user32.keybd_event(vk, 0, 0, 0)
        await asyncio.sleep(0.02)
        user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP
        for hvk in reversed(held):
            user32.keybd_event(hvk, 0, 2, 0)
        await asyncio.sleep(0.05)
    return {"ok": True, "pressed": keys, "window": window["title"], "repeat": repeat}


async def _tool_click(args: Dict[str, Any]) -> Dict[str, Any]:
    if platform.system() != "Windows":
        return {"ok": False, "error": f"game.click not supported on {platform.system()}"}
    window = _find_window(args.get("window"))
    if window is None:
        return {"ok": False, "error": "target game window not found"}
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    rect = wintypes.RECT()
    user32.GetWindowRect(window["hwnd"], ctypes.byref(rect))
    x = rect.left + int(args["x"])
    y = rect.top + int(args["y"])
    button = args.get("button", "left")
    down, up = (0x0002, 0x0004) if button == "right" else ((0x20, 0x40) if button == "middle" else (0, 0))
    user32.SetCursorPos(x, y)
    if down:
        user32.mouse_event(down, 0, 0, 0, 0)
        user32.mouse_event(up, 0, 0, 0, 0)
    else:
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
    return {"ok": True, "clicked": [x, y], "button": button, "window": window["title"]}


async def _tool_screenshot(args: Dict[str, Any]) -> Dict[str, Any]:
    window = _find_window(args.get("window"))
    if window is None:
        return {"ok": False, "error": "target game window not found"}
    try:
        from pathlib import Path

        import mss

        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        rect = wintypes.RECT()
        user32.GetWindowRect(window["hwnd"], ctypes.byref(rect))
        out = Path("data") / "last_game_screenshot.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        with mss.mss() as sct:
            region = {"left": rect.left, "top": rect.top,
                      "width": rect.right - rect.left, "height": rect.bottom - rect.top}
            sct.shot(mon=-1, output=str(out), region=region)
        return {"ok": True, "saved": str(out), "window": window["title"]}
    except ImportError:
        return {"ok": False, "error": "mss not installed (pip install mss)"}


_HANDLERS: Dict[str, Callable[[Dict[str, Any]], Any]] = {
    "game.status": _tool_status,
    "game.press": _tool_press,
    "game.click": _tool_click,
    "game.screenshot": _tool_screenshot,
}
