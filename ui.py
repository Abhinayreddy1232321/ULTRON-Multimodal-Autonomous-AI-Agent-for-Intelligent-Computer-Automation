"""
ui.py — Headless ULTRON System Interface Bridge.

Completely eliminates the legacy PyQt6 desktop window.
Connects directly to the 3D Holographic Next.js / Three.js Ultron Interface.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Callable, Optional

BASE_DIR = Path(__file__).resolve().parent
CONFIG_DIR = BASE_DIR / "config"
API_FILE = CONFIG_DIR / "api_keys.json"


class UltronUI:
    """Headless UI Bridge for ULTRON."""

    def __init__(self, *args, **kwargs):
        self.muted: bool = False
        self.on_text_command: Optional[Callable[[str], None]] = None
        self.on_remote_clicked: Optional[Callable[[], None]] = None
        self.on_interrupt: Optional[Callable[[], None]] = None
        self.state: str = "STANDBY"
        self._win = self  # Compatibility stub for any legacy attribute lookups
        self._ready: bool = True

    def wait_for_api_key(self) -> None:
        """Non-blocking check; configuration is handled via Ultron 3D UI."""
        if not API_FILE.exists():
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            print("[ULTRON] ℹ️ Awaiting Gemini API key (configure in 3D Ultron UI or config/api_keys.json)")

    def toggle_mute(self) -> None:
        self.muted = not self.muted
        state_str = "MUTED" if self.muted else "LISTENING"
        print(f"[ULTRON] 🎙 Microphone: {'MUTED' if self.muted else 'ACTIVE'}")

    def set_state(self, state: str) -> None:
        self.state = state
        print(f"[ULTRON STATE] ◈ {state}")

    def write_log(self, message: str) -> None:
        print(f"[ULTRON] {message}")

    def show_content(self, title: str, text: str) -> None:
        print(f"\n[ULTRON INTEL: {title}]\n{text}\n")

    def stop_camera_stream(self) -> None:
        pass

    def notify_phone_connected(self) -> None:
        print("[ULTRON] 📱 Mobile device connected.")


# Backward compatibility alias
JarvisUI = UltronUI