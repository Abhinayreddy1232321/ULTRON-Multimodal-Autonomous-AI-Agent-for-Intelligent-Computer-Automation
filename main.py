import platform as _platform
import subprocess as _subprocess

# ── Nuclear: force CREATE_NO_WINDOW on EVERY subprocess call on Windows ───────
# This patches Popen itself, so no per-file flag is needed anywhere.
if _platform.system() == "Windows":
    _OrigPopen = _subprocess.Popen

    class _Popen(_OrigPopen):
        def __init__(self, args, **kw):
            kw["creationflags"] = kw.get("creationflags", 0) | _subprocess.CREATE_NO_WINDOW
            kw.pop("startupinfo", None)   # drop any stale/shared STARTUPINFO
            super().__init__(args, **kw)

    _subprocess.Popen = _Popen
# ─────────────────────────────────────────────────────────────────────────────

import asyncio
import base64
import io
import json
import numpy as np
import os
import re
import shutil
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import sounddevice as sd
from google import genai
from google.genai import types
from ui import JarvisUI, UltronUI
from core.ultron_bridge import UltronUIBridge
from memory.memory_manager import (
    load_memory, update_memory, format_memory_for_prompt,
    save_session_summary, pop_last_session,
)

from actions.file_processor import file_processor
from actions.flight_finder     import flight_finder
from actions.open_app          import open_app
from actions.weather_report    import weather_action
from actions.send_message      import send_message
from actions.reminder          import reminder
from actions.computer_settings import computer_settings
from actions.screen_processor  import _capture_camera, _capture_screen
from actions.youtube_video     import youtube_video
from actions.desktop           import desktop_control
from actions.browser_control   import browser_control
from actions.file_controller   import file_controller
from actions.code_helper       import code_helper
from actions.dev_agent         import dev_agent
from actions.web_search        import web_search as web_search_action
from actions.computer_control  import computer_control
from actions.game_updater      import game_updater
from actions.system_monitor    import SystemMonitor, get_system_status
from actions.proactive         import ProactiveEngine
from actions.background_monitor import (
    add_monitor, remove_monitor, list_monitors, check_all as monitor_check_all,
)
from actions.web_search        import _news as _fetch_news_sync
from actions.windows_advanced  import windows_advanced
from actions.in_app_automation import in_app_automation
from actions.mobile_control    import mobile_control
from actions.pc_manager        import pc_manager
from actions.context_awareness import context_awareness
from actions.deal_hunter       import deal_hunter
from actions.app_installer     import app_installer
from actions.world_monitor     import world_monitor
from actions.email_manager     import email_manager
from actions.telegram_control  import telegram_control
from actions.laptop_control    import laptop_control
from actions.visual_agent      import visual_agent
from actions.social_media      import social_media
from actions.smart_home        import smart_home
from actions.language_manager  import language_manager, get_current_language
from actions.camera_vision     import camera_vision
from actions.website_builder   import website_builder
from actions.office_builder    import office_builder
from actions.docx_tools        import docx_tools
from actions.pdf_tools         import pdf_tools
from actions.meeting_assistant import MeetingAssistant
from actions.attention_monitor import AttentionMonitor
from agent.planner             import create_plan
from memory.config_manager     import get_brief_enabled

# Global singleton handles for background meeting assistant & toast notification sentinel
_MEETING_ASSISTANT_INSTANCE = None
_ATTENTION_MONITOR_INSTANCE = None



def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent


BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"
LIVE_MODEL          = "models/gemini-2.5-flash-native-audio-preview-12-2025"
CHANNELS            = 1
CHUNK_SIZE          = 1024
SEND_SAMPLE_RATE    = 16000
RECEIVE_SAMPLE_RATE = 24000
def _detect_audio_devices() -> tuple[int | None, int | None]:
    try:
        devices = sd.query_devices()
        in_idx, out_idx = None, None
        try:
            def_in, def_out = sd.default.device
            if def_in >= 0 and devices[def_in]["max_input_channels"] > 0:
                in_idx = def_in
            if def_out >= 0 and devices[def_out]["max_output_channels"] > 0:
                out_idx = def_out
        except Exception:
            pass

        if in_idx is None:
            for i, d in enumerate(devices):
                if d["max_input_channels"] > 0:
                    in_idx = i
                    break

        if out_idx is None:
            for i, d in enumerate(devices):
                if d["max_output_channels"] > 0:
                    out_idx = i
                    break
        return in_idx, out_idx
    except Exception:
        return None, None


def _get_api_key() -> str:
    try:
        if API_CONFIG_PATH.exists():
            with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
                return json.load(f).get("gemini_api_key", "").strip()
    except Exception:
        pass
    return ""


async def _get_api_key_async() -> str:
    while True:
        try:
            key = _get_api_key()
            if key and len(key) > 10:
                return key
        except Exception:
            pass
        print("[ULTRON] 🔑 Awaiting Gemini API key (enter in 3D UI or config/api_keys.json)...")
        await asyncio.sleep(1.5)


def _load_system_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are JARVIS, Tony Stark's AI assistant. "
            "Be concise, direct, and always use the provided tools to complete tasks. "
            "Never simulate or guess results — always call the appropriate tool."
        )

_CTRL_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)

def _clean_transcript(text: str) -> str:    
    text = _CTRL_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    return text.strip()

TOOL_DECLARATIONS = [
    {
        "name": "open_app",
        "description": (
            "Opens, controls, or inspects applications on the computer (e.g. 'VLC', 'Spotify', 'Chrome', 'WhatsApp', 'VS Code', 'Discord', 'Steam', 'Notepad'). "
            "Supports: opening any app, opening apps with a target file or URL, closing running apps, or analyzing and listing all installed system software."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app_name": {
                    "type": "STRING",
                    "description": "Exact or partial name of the application (e.g. 'WhatsApp', 'Chrome', 'Spotify', 'VLC', 'Notepad')"
                },
                "action": {
                    "type": "STRING",
                    "description": "open (default) | close | list_installed"
                },
                "target": {
                    "type": "STRING",
                    "description": "Optional file path, document, or URL to load inside the application"
                }
            },
            "required": ["app_name"]
        }
    },
    {
        "name": "web_search",
        "description": (
            "Searches the web. Use for ANY question about current facts, events, prices, "
            "or topics — always prefer this over guessing. "
            "Modes: 'search' (default), 'news' (latest headlines on a topic), "
            "'research' (deep comprehensive answer), 'price' (product cost lookup), "
            "'compare' (side-by-side comparison of items)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query":  {"type": "STRING", "description": "Search query or topic"},
                "mode":   {"type": "STRING", "description": "search | news | research | price | compare"},
                "items":  {"type": "ARRAY",  "items": {"type": "STRING"}, "description": "Items to compare (compare mode)"},
                "aspect": {"type": "STRING", "description": "Comparison aspect: price | specs | reviews | features"},
            },
            "required": ["query"]
        }
    },
    {
        "name": "system_status",
        "description": (
            "Returns real-time system metrics: CPU usage, RAM, GPU load, CPU temperature, "
            "uptime, and process count. Use when the user asks about computer performance, "
            "temperature, memory, or resource usage."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "weather_report",
        "description": "Gives the weather report to user",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "city": {"type": "STRING", "description": "City name"}
            },
            "required": ["city"]
        }
    },
    {
        "name": "send_message",
        "description": "Sends a text message or file attachment (.zip, .pdf, .png, docs) via WhatsApp, WhatsApp Web, Telegram, Discord, Instagram.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "receiver":     {"type": "STRING", "description": "Recipient contact name or phone number (e.g. Aai, Mom, Dad)"},
                "message_text": {"type": "STRING", "description": "The message to send"},
                "file_path":    {"type": "STRING", "description": "Optional file path to send as an attachment (e.g. .zip, .pdf)"},
                "platform":     {"type": "STRING", "description": "Platform: whatsapp | whatsapp_web | telegram | discord"}
            },
            "required": ["receiver"]
        }
    },
    {
        "name": "reminder",
        "description": "Sets a timed reminder using Task Scheduler.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "date":    {"type": "STRING", "description": "Date in YYYY-MM-DD format"},
                "time":    {"type": "STRING", "description": "Time in HH:MM format (24h)"},
                "message": {"type": "STRING", "description": "Reminder message text"}
            },
            "required": ["date", "time", "message"]
        }
    },
    {
        "name": "youtube_video",
        "description": (
            "Controls YouTube. Use for: playing videos, summarizing a video's content, "
            "getting video info, or showing trending videos."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "play | summarize | get_info | trending (default: play)"},
                "query":  {"type": "STRING", "description": "Search query for play action"},
                "save":   {"type": "BOOLEAN", "description": "Save summary to Notepad (summarize only)"},
                "region": {"type": "STRING", "description": "Country code for trending e.g. TR, US"},
                "url":    {"type": "STRING", "description": "Video URL for get_info action"},
            },
            "required": []
        }
    },
    {
        "name": "screen_process",
        "description": (
            "Captures the screen or webcam image and lets you analyze it. "
            "MUST be called when user asks what is on screen, what you see, "
            "look at camera, analyze my screen, etc. "
            "You have NO visual ability without this tool. "
            "After the image is captured it is sent directly to you — describe what you see and answer the user's question. "
            "When using camera: the live view stays open until user says close it or calls close_camera."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {"type": "STRING", "description": "'screen' to capture display, 'camera' for webcam. Default: 'screen'"},
                "text":  {"type": "STRING", "description": "The question or instruction about the captured image"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "close_camera",
        "description": (
            "Closes the live camera view shown on screen. "
            "Call when user says: close camera, stop camera, turn off camera, "
            "kamerayı kapat, kapat, creepy, etc."
        ),
        "parameters": {"type": "OBJECT", "properties": {}, "required": []}
    },
    {
        "name": "computer_settings",
        "description": (
            "Controls the computer: volume, brightness, window management, keyboard shortcuts, "
            "typing text on screen, closing apps, fullscreen, dark mode, WiFi, restart, shutdown, "
            "scrolling, tab management, zoom, screenshots, lock screen, refresh/reload page. "
            "Use for ANY single computer control command."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "The action to perform"},
                "description": {"type": "STRING", "description": "Natural language description of what to do"},
                "value":       {"type": "STRING", "description": "Optional value: volume level, text to type, etc."}
            },
            "required": []
        }
    },
    {
        "name": "browser_control",
        "description": (
            "Controls any web browser. Use for: opening websites, searching the web, "
            "clicking elements, filling forms, scrolling, screenshots, navigation, any web-based task. "
            "Simple open/search requests launch the user's own browser normally (their real profile "
            "and logged-in accounts); interactive actions (click, type, fill_form...) attach an "
            "automation browser. "
            "Always pass the 'browser' parameter when the user specifies a browser (e.g. 'open in Edge', "
            "'use Firefox', 'open Chrome'). Multiple browsers can run simultaneously."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "go_to | search | click | type | scroll | auto_scroll | stop_auto_scroll | fill_form | smart_click | smart_type | get_text | get_url | press | new_tab | close_tab | screenshot | back | forward | reload | switch | list_browsers | close | close_all"},
                "browser":     {"type": "STRING", "description": "Target browser: chrome | edge | firefox | opera | operagx | brave | vivaldi | safari. Omit to use the currently active browser."},
                "url":         {"type": "STRING", "description": "URL for go_to / new_tab action"},
                "query":       {"type": "STRING", "description": "Search query for search action"},
                "engine":      {"type": "STRING", "description": "Search engine: google | bing | duckduckgo | yandex (default: google)"},
                "selector":    {"type": "STRING", "description": "CSS selector for click/type"},
                "text":        {"type": "STRING", "description": "Text to click or type"},
                "description": {"type": "STRING", "description": "Element description for smart_click/smart_type"},
                "direction":   {"type": "STRING", "description": "up | down for scroll"},
                "amount":      {"type": "INTEGER", "description": "Scroll amount in pixels (default: 500)"},
                "key":         {"type": "STRING", "description": "Key name for press action (e.g. Enter, Escape, F5)"},
                "path":        {"type": "STRING", "description": "Save path for screenshot"},
                "incognito":   {"type": "BOOLEAN", "description": "Open in private/incognito mode"},
                "clear_first": {"type": "BOOLEAN", "description": "Clear field before typing (default: true)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "file_controller",
        "description": "Manages files and folders: list, create, delete, move, copy, rename, read, write, find, disk usage.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "list | create_file | create_folder | delete | move | copy | rename | read | write | find | largest | disk_usage | organize_desktop | info"},
                "path":        {"type": "STRING", "description": "File/folder path or shortcut: desktop, downloads, documents, home"},
                "destination": {"type": "STRING", "description": "Destination path for move/copy"},
                "new_name":    {"type": "STRING", "description": "New name for rename"},
                "content":     {"type": "STRING", "description": "Content for create_file/write"},
                "name":        {"type": "STRING", "description": "File name to search for"},
                "extension":   {"type": "STRING", "description": "File extension to search (e.g. .pdf)"},
                "count":       {"type": "INTEGER", "description": "Number of results for largest"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "desktop_control",
        "description": "Controls the desktop: wallpaper, organize, clean, list, stats.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "wallpaper | wallpaper_url | organize | clean | list | stats | task"},
                "path":   {"type": "STRING", "description": "Image path for wallpaper"},
                "url":    {"type": "STRING", "description": "Image URL for wallpaper_url"},
                "mode":   {"type": "STRING", "description": "by_type or by_date for organize"},
                "task":   {"type": "STRING", "description": "Natural language desktop task"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "code_helper",
        "description": "Writes, edits, explains, runs, or builds code files.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "write | edit | explain | run | build | auto (default: auto)"},
                "description": {"type": "STRING", "description": "What the code should do or what change to make"},
                "language":    {"type": "STRING", "description": "Programming language (default: python)"},
                "output_path": {"type": "STRING", "description": "Where to save the file"},
                "file_path":   {"type": "STRING", "description": "Path to existing file for edit/explain/run/build"},
                "code":        {"type": "STRING", "description": "Raw code string for explain"},
                "args":        {"type": "STRING", "description": "CLI arguments for run/build"},
                "timeout":     {"type": "INTEGER", "description": "Execution timeout in seconds (default: 30)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "reminder",
        "description": (
            "Autonomous Natural Language Schedule, Reminder & Alert Sentinel. "
            "Sets timed reminders and meeting alerts using natural language (e.g. 'tomorrow at 4pm', 'in 30 minutes', 'today at 6pm'). "
            "Delivers spoken audio alerts, Windows Toast notifications, and persists reminders across reboots."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "message": {"type": "STRING", "description": "Reminder description (e.g. 'Team meeting', 'Doctor appointment', 'Check oven')"},
                "when":    {"type": "STRING", "description": "Natural language expression e.g. 'tomorrow at 4pm', 'in 30 mins', 'today at 6pm'"},
                "date":    {"type": "STRING", "description": "Explicit date YYYY-MM-DD or 'tomorrow'"},
                "time":    {"type": "STRING", "description": "Explicit time e.g. '16:00' or '4pm'"},
                "action":  {"type": "STRING", "description": "set | list | clear (default: set)"}
            },
            "required": ["message"]
        }
    },
    {
        "name": "dev_agent",
        "description": "Builds complete multi-file projects from scratch: plans, writes files, installs deps, opens best IDE/Notepad, runs and fixes errors.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "description":  {"type": "STRING", "description": "What the project should do"},
                "language":     {"type": "STRING", "description": "Programming language (default: python)"},
                "project_name": {"type": "STRING", "description": "Optional project folder name"},
                "timeout":      {"type": "INTEGER", "description": "Run timeout in seconds (default: 30)"},
            },
            "required": ["description"]
        }
    },
    {
        "name": "computer_control",
        "description": "Direct computer control: type, click, hotkeys, scroll, move mouse, screenshots, find elements on screen.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "type | smart_type | click | double_click | right_click | hotkey | press | scroll | move | copy | paste | screenshot | wait | clear_field | focus_window | screen_find | screen_click | random_data | user_data"},
                "text":        {"type": "STRING", "description": "Text to type or paste"},
                "x":           {"type": "INTEGER", "description": "X coordinate"},
                "y":           {"type": "INTEGER", "description": "Y coordinate"},
                "keys":        {"type": "STRING", "description": "Key combination e.g. 'ctrl+c'"},
                "key":         {"type": "STRING", "description": "Single key e.g. 'enter'"},
                "direction":   {"type": "STRING", "description": "up | down | left | right"},
                "amount":      {"type": "INTEGER", "description": "Scroll amount (default: 3)"},
                "seconds":     {"type": "NUMBER",  "description": "Seconds to wait"},
                "title":       {"type": "STRING",  "description": "Window title for focus_window"},
                "description": {"type": "STRING",  "description": "Element description for screen_find/screen_click"},
                "type":        {"type": "STRING",  "description": "Data type for random_data"},
                "field":       {"type": "STRING",  "description": "Field for user_data: name|email|city"},
                "clear_first": {"type": "BOOLEAN", "description": "Clear field before typing (default: true)"},
                "path":        {"type": "STRING",  "description": "Save path for screenshot"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "game_updater",
        "description": (
            "THE ONLY tool for ANY Steam or Epic Games request. "
            "Use for: installing, downloading, updating games, listing installed games, "
            "checking download status, scheduling updates. "
            "ALWAYS call directly for any Steam/Epic/game request. "
            "NEVER use browser_control or web_search for Steam/Epic."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":    {"type": "STRING",  "description": "update | install | list | download_status | schedule | cancel_schedule | schedule_status (default: update)"},
                "platform":  {"type": "STRING",  "description": "steam | epic | both (default: both)"},
                "game_name": {"type": "STRING",  "description": "Game name (partial match supported)"},
                "app_id":    {"type": "STRING",  "description": "Steam AppID for install (optional)"},
                "hour":      {"type": "INTEGER", "description": "Hour for scheduled update 0-23 (default: 3)"},
                "minute":    {"type": "INTEGER", "description": "Minute for scheduled update 0-59 (default: 0)"},
                "shutdown_when_done": {"type": "BOOLEAN", "description": "Shut down PC when download finishes"},
            },
            "required": []
        }
    },
    {
        "name": "flight_finder",
        "description": "Searches Google Flights and speaks the best options.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "origin":      {"type": "STRING",  "description": "Departure city or airport code"},
                "destination": {"type": "STRING",  "description": "Arrival city or airport code"},
                "date":        {"type": "STRING",  "description": "Departure date (any format)"},
                "return_date": {"type": "STRING",  "description": "Return date for round trips"},
                "passengers":  {"type": "INTEGER", "description": "Number of passengers (default: 1)"},
                "cabin":       {"type": "STRING",  "description": "economy | premium | business | first"},
                "save":        {"type": "BOOLEAN", "description": "Save results to Notepad"},
            },
            "required": ["origin", "destination", "date"]
        }
    },
    {
        "name": "manage_monitor",
        "description": (
            "Add, remove, or list background monitoring topics. "
            "JARVIS checks these topics once a day and alerts the user when there is a new development. "
            "Use 'add' when the user says 'monitor X', 'track X', 'follow X'. "
            "Use 'remove' when the user says 'stop monitoring X'. "
            "Use 'list' when the user asks what is being monitored. "
            "Do NOT add crypto, financial, or trading topics."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type":        "STRING",
                    "description": "add | remove | list",
                },
                "topic": {
                    "type":        "STRING",
                    "description": "Topic to monitor or stop monitoring (e.g. 'space exploration', 'AI news')",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "shutdown_jarvis",
        "description": (
            "Shuts down the assistant completely. "
            "Call this when the user expresses intent to end the conversation, "
            "close the assistant, say goodbye, or stop Jarvis. "
            "The user can say this in ANY language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
    "name": "file_processor",
    "description": (
        "Processes any file that the user has uploaded or dropped onto the interface. "
        "Use this when the user refers to an uploaded file and wants an action on it. "
        "Supports: images (describe/ocr/resize/compress/convert), "
        "PDFs (summarize/extract_text/to_word), "
        "Word docs & text files (summarize/fix/reformat/translate), "
        "CSV/Excel (analyze/stats/filter/sort/convert), "
        "JSON/XML (validate/format/analyze), "
        "code files (explain/review/fix/optimize/run/document/test), "
        "audio (transcribe/trim/convert/info), "
        "video (trim/extract_audio/extract_frame/compress/transcribe/info), "
        "archives (list/extract), "
        "presentations (summarize/extract_text). "
        "ALWAYS call this tool when a file has been uploaded and the user gives a command about it. "
        "If the user's command is ambiguous, pick the most logical action for that file type."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "file_path": {
                "type": "STRING",
                "description": "Full path to the uploaded file. Leave empty to use the currently uploaded file."
            },
            "action": {
                "type": "STRING",
                "description": (
                    "What to do with the file. Examples by type:\n"
                    "image: describe | ocr | resize | compress | convert | info\n"
                    "pdf: summarize | extract_text | to_word | info\n"
                    "docx/txt: summarize | fix | reformat | translate_hint | word_count | to_bullet\n"
                    "csv/excel: analyze | stats | filter | sort | convert | info\n"
                    "json: validate | format | analyze | to_csv\n"
                    "code: explain | review | fix | optimize | run | document | test\n"
                    "audio: transcribe | trim | convert | info\n"
                    "video: trim | extract_audio | extract_frame | compress | transcribe | info | convert\n"
                    "archive: list | extract\n"
                    "pptx: summarize | extract_text | analyze"
                )
            },
            "instruction": {
                "type": "STRING",
                "description": "Free-form instruction if action doesn't cover it. E.g. 'translate this to Turkish', 'find all email addresses'"
            },
            "format": {
                "type": "STRING",
                "description": "Target format for conversion. E.g. 'mp3', 'pdf', 'csv', 'png'"
            },
            "width":     {"type": "INTEGER", "description": "Target width for image resize"},
            "height":    {"type": "INTEGER", "description": "Target height for image resize"},
            "scale":     {"type": "NUMBER",  "description": "Scale factor for image resize (e.g. 0.5)"},
            "quality":   {"type": "INTEGER", "description": "Quality 1-100 for image/video compress"},
            "start":     {"type": "STRING",  "description": "Start time for trim: seconds or HH:MM:SS"},
            "end":       {"type": "STRING",  "description": "End time for trim: seconds or HH:MM:SS"},
            "timestamp": {"type": "STRING",  "description": "Timestamp for video frame extraction HH:MM:SS"},
            "column":    {"type": "STRING",  "description": "Column name for CSV filter/sort"},
            "value":     {"type": "STRING",  "description": "Filter value for CSV filter"},
            "condition": {"type": "STRING",  "description": "Filter condition: equals|contains|gt|lt"},
            "ascending": {"type": "BOOLEAN", "description": "Sort order for CSV sort (default: true)"},
            "save":      {"type": "BOOLEAN", "description": "Save result to file (default: true)"},
            "destination": {"type": "STRING", "description": "Output folder for archive extract"},
        },
        "required": []
    }
},
    {
        "name": "save_memory",
        "description": (
            "Save an important personal fact about the user to long-term memory. "
            "Call this silently whenever the user reveals something worth remembering: "
            "name, age, city, job, preferences, hobbies, relationships, projects, or future plans. "
            "Do NOT call for: weather, reminders, searches, or one-time commands. "
            "Do NOT announce that you are saving — just call it silently. "
            "Values must be in English regardless of the conversation language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "identity — name, age, birthday, city, job, language, nationality | "
                        "preferences — favorite food/color/music/film/game/sport, hobbies | "
                        "projects — active projects, goals, things being built | "
                        "relationships — friends, family, partner, colleagues | "
                        "wishes — future plans, things to buy, travel dreams | "
                        "notes — habits, schedule, anything else worth remembering"
                    )
                },
                "key":   {"type": "STRING", "description": "Short snake_case key (e.g. name, favorite_food, sister_name)"},
                "value": {"type": "STRING", "description": "Concise value in English (e.g. Fatih, pizza, older sister)"},
            },
            "required": ["category", "key", "value"]
        }
    },
    {
        "name": "windows_advanced",
        "description": (
            "Advanced Windows system automation and controls. "
            "Use for: running PowerShell commands/scripts, CMD commands, installing/updating apps via winget, "
            "switching audio output/microphone devices, multi-monitor window tiling, Wi-Fi & Bluetooth management, "
            "inspecting and killing resource-heavy processes, managing Windows services, changing Windows dark/light theme, "
            "power schemes, native toast notifications, and deep multi-drive file search."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "sub_action": {
                    "type": "STRING",
                    "description": "powershell | cmd | winget | window_layout | audio_device | network_bt | process_service | settings_deep | toast | search_files"
                },
                "script": {"type": "STRING", "description": "PowerShell script or command to execute"},
                "command": {"type": "STRING", "description": "CMD or PowerShell command string"},
                "action": {"type": "STRING", "description": "Action for winget, window_layout, audio_device, network_bt, process_service"},
                "query": {"type": "STRING", "description": "Search query for winget or file search"},
                "package_id": {"type": "STRING", "description": "Exact WinGet Package ID e.g. 'Git.Git'"},
                "target": {"type": "STRING", "description": "Target window name, host, or SSID"},
                "device_name": {"type": "STRING", "description": "Audio playback/mic device name to set as default"},
                "name_or_pid": {"type": "STRING", "description": "Process name/PID to terminate or service name to manage"},
                "setting": {"type": "STRING", "description": "theme | power_plan | screen_timeout | empty_recycle | lock_pc"},
                "value": {"type": "STRING", "description": "Value for setting e.g. 'dark', 'light', 'high_performance', '15'"},
                "title": {"type": "STRING", "description": "Toast notification title"},
                "message": {"type": "STRING", "description": "Toast notification body message"},
                "root_folder": {"type": "STRING", "description": "Starting directory for file search (optional)"},
                "extension": {"type": "STRING", "description": "File extension filter for search e.g. '.pdf', '.py'"}
            },
            "required": ["sub_action"]
        }
    },
    {
        "name": "in_app_automation",
        "description": (
            "Deep automation and control inside installed Windows desktop applications. "
            "Use for: controlling Spotify (play, pause, search_play, skip, volume), Discord (send message to channel/DM, toggle mute/deafen), "
            "Browsers (Chrome/Brave/Edge tabs, open URLs, search Google/YouTube, scroll), VS Code (open workspaces, files, run terminal commands, save all), "
            "and Notepad (create documents, write text, save notes)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app": {"type": "STRING", "description": "Target app: 'spotify' | 'discord' | 'browser' | 'vscode' | 'notepad'"},
                "action": {"type": "STRING", "description": "App action (e.g. search_play, play, pause, next, send_message, toggle_mute, open_url, open_workspace, create_note)"},
                "query": {"type": "STRING", "description": "Search query, song name, message text, or URL"},
                "file_path": {"type": "STRING", "description": "File path for notepad or document actions"},
                "folder_or_file": {"type": "STRING", "description": "Workspace folder or file path for VS Code"},
                "command_to_run": {"type": "STRING", "description": "Terminal command to run in VS Code"}
            },
            "required": ["app", "action"]
        }
    },
    {
        "name": "mobile_control",
        "description": (
            "Full Android smartphone control and deep automation via ADB. "
            "Use for: wireless pairing with 6-digit Wi-Fi pairing code and IP:Port ('pair_code'), "
            "wireless QR code pairing ('pair_qr'), disconnecting background emulators ('disconnect_emulator'), "
            "saving 4-digit phone PIN for automated unlock ('set_pin'), "
            "instant screen unlock (direct unlock without pattern barrier), locking phone, "
            "making normal cellular calls to contacts ('baba', 'mom') or numbers, "
            "making WhatsApp voice/video calls, sending WhatsApp text messages, "
            "launching Instagram directly into Reels section, timed continuous auto-scrolling (e.g. scroll every 10s), "
            "stopping auto-scrolling, closing/force-stopping mobile apps (Instagram, YouTube, etc.), "
            "searching Google Play Store & installing apps, playing YouTube videos with automatic ad-skipping, "
            "controlling phone media/volume, keeping screen awake, saving contacts, and querying phone battery/diagnostics."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "sub_action": {
                    "type": "STRING",
                    "description": "answer_call | call_message | close_all | check_call | analyze_full | save_coordinates | pair_code | pair_qr | disconnect_emulator | set_pin | connect | unlock | lock | call | whatsapp_call | whatsapp_video | whatsapp | reels | auto_scroll | stop_scroll | swipe_feed | open_app | close_app | playstore | install_app | click | youtube | skip_ad | media | keep_awake | add_contact | status | devices | screenshot"
                },
                "code": {"type": "STRING", "description": "6-digit Wi-Fi pairing code for Android Wireless Debugging (e.g. '231468')"},
                "pairing_code": {"type": "STRING", "description": "6-digit Wi-Fi pairing code"},
                "target": {"type": "STRING", "description": "Button name, text, or element description to click on phone screen (e.g. 'Like', 'Follow', 'Install', 'Skip', 'Search')"},
                "interval": {"type": "INTEGER", "description": "Seconds interval for continuous timed auto-scrolling (e.g. 10)"},
                "count": {"type": "INTEGER", "description": "Number of items to scroll (0 for unlimited)"},
                "install": {"type": "BOOLEAN", "description": "Whether to auto-click install in Google Play Store"},
                "recipient": {"type": "STRING", "description": "Contact name (e.g. 'baba', 'mom') or phone number for calls/WhatsApp"},
                "phone_number": {"type": "STRING", "description": "Phone number for phone call or WhatsApp message"},
                "message": {"type": "STRING", "description": "Message text for WhatsApp"},
                "pin": {"type": "STRING", "description": "Screen lock PIN code to unlock phone or save phone PIN"},
                "name": {"type": "STRING", "description": "Contact name to save (e.g. 'baba')"},
                "direction": {"type": "STRING", "description": "Swipe direction for reels/shorts: 'up' (next) or 'down' (previous)"},
                "app_name": {"type": "STRING", "description": "Mobile app name to launch, close, or install (e.g. instagram, youtube, whatsapp, spotify, playstore)"},
                "query": {"type": "STRING", "description": "YouTube video search query or Play Store app search"},
                "action": {"type": "STRING", "description": "Media action: play, pause, play_pause, next, previous, volume_up, volume_down"},
                "enable": {"type": "BOOLEAN", "description": "Enable or disable screen keep-awake"},
                "ip_address": {"type": "STRING", "description": "IP address and port for wireless ADB pairing or connection (e.g. '192.168.1.7:35981' or '192.168.1.7')"},
                "port": {"type": "STRING", "description": "Port for wireless ADB pairing/connect (e.g. '35981' or '5555')"},
                "apk_path": {"type": "STRING", "description": "Path to APK file to install on phone"}
            },
            "required": ["sub_action"]
        }
    },
    {
        "name": "pc_manager",
        "description": (
            "Everyday AI PC Manager, File Organizer, and Deep System Cleanup. "
            "Use for: cleaning PC temp files/cache/recycle bin to reclaim disk space, "
            "optimizing and defragmenting RAM, organizing messy folders (Downloads, Desktop), "
            "searching and managing files across drives, compressing archives, and generating full system health reports."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "clean | organize | search | compress | health"
                },
                "target": {"type": "STRING", "description": "Target folder name (e.g. 'Downloads', 'Desktop') or path for compression/organization"},
                "query": {"type": "STRING", "description": "Filename or extension query to search"},
                "directory": {"type": "STRING", "description": "Root directory for file search (e.g. 'C', 'D', or specific folder)"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "context_awareness",
        "description": (
            "Context awareness engine that knows what the user is actively working on across PC and mobile. "
            "Inspects the active foreground application, active window title, coding files, browsing pages, "
            "and phone connection state. Records context to long-term memory for intelligent recall."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "activity | window | inspect"
                }
            },
            "required": ["action"]
        }
    },
    {
        "name": "deal_hunter",
        "description": (
            "Autonomous Commercial & Deal Finding Engine. "
            "Discovers the real-time lowest price, active discounts, bank offers, and store comparison "
            "across Amazon, Flipkart, Google Shopping, Croma, and top retailers. "
            "Can automatically launch and open the #1 cheapest deal directly in the user's browser."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "product": {"type": "STRING", "description": "Product model or name to find the lowest price for (e.g. 'iPhone 15 128GB', 'Sony WH-1000XM5', 'RTX 4070')"},
                "platform": {"type": "STRING", "description": "Preferred store name ONLY (e.g. 'Zepto', 'Blinkit', 'Amazon', 'Flipkart') — do NOT include product name here"},
                "open_best": {"type": "BOOLEAN", "description": "Whether to automatically open the lowest price store link in user's browser (for search/compare)"},
                "order": {"type": "BOOLEAN", "description": "Set TRUE when user wants to ORDER or BUY. Triggers Playwright automation to open store, find product, and click Add to Cart"},
                "region": {"type": "STRING", "description": "Market region: 'IN' (India / INR) or 'US' (USA / USD)"}
            },
            "required": ["product"]
        }
    },
    {
        "name": "app_installer",
        "description": (
            "Autonomous Software & App Package Installer for Windows PC and Mobile Phone. "
            "Use for: silently installing software on PC (VLC, Chrome, Brave, VS Code, Git, Node.js, Python, 7-Zip, Spotify, Discord, Steam, OBS, Telegram, Postman, etc.) "
            "via Windows Package Manager (Winget), updating all installed software, uninstalling apps, or installing Android apps via Google Play Store."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "install | uninstall | update | search"},
                "app_name": {"type": "STRING", "description": "Name of the software application to install or search for (e.g. 'vlc', 'git', 'nodejs', 'brave', 'spotify')"},
                "platform": {"type": "STRING", "description": "Target platform: 'pc' (Windows) or 'mobile' (Android phone)"},
                "auto_launch": {"type": "BOOLEAN", "description": "Whether to immediately launch the app after installation"}
            },
            "required": ["app_name"]
        }
    },
    {
        "name": "world_monitor",
        "description": (
            "Supreme Global Geopolitical Intelligence & Situational Awareness Engine. "
            "Integrates with World Monitor (https://www.worldmonitor.app/dashboard) to track "
            "global military conflicts, defense bases, nuclear posture, economic sanctions, weather anomalies, "
            "critical waterways, and infrastructure outages. Can launch the interactive 3D tactical globe."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "briefing | open | dashboard | map"},
                "topic": {"type": "STRING", "description": "Sector focus: conflicts | military | nuclear | sanctions | economic | outages | all"},
                "open_dashboard": {"type": "BOOLEAN", "description": "Whether to launch the 3D tactical World Monitor globe in user's browser"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "email_manager",
        "description": (
            "Autonomous Email & Verification OTP Code Intelligence Engine. "
            "Securely connects to inbox (Gmail, Outlook, Yahoo, etc.) to extract recent One-Time Passwords (OTP), "
            "2FA login codes, security PINs, and summarize unread emails."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "otp | inbox | unread"},
                "email": {"type": "STRING", "description": "Optional specific email account to inspect"},
                "count": {"type": "INTEGER", "description": "Number of emails to inspect (default: 5)"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "telegram_control",
        "description": (
            "Autonomous Telegram Management & Automation Engine. "
            "Supports sending messages, reading incoming chat dialogs, channel updates, and user-client automation via Telethon."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "send | unread | dialogs | telethon"},
                "recipient": {"type": "STRING", "description": "Username, phone number, channel, or chat ID"},
                "message": {"type": "STRING", "description": "Text message to send"},
                "mode": {"type": "STRING", "description": "bot | telethon"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "laptop_control",
        "description": (
            "Autonomous Remote Laptop Perception, Vision & Execution Engine for U.L.T.R.O.N. "
            "Supports connecting to any remote laptop over LAN, checking laptop battery/active app/CPU, "
            "capturing live laptop screen frame, clicking, typing, executing terminal commands, launching apps, "
            "and locking or powering off remote laptop."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "status | connect | pair | screenshot | click | type | hotkey | press | exec | open | lock | sleep | disconnect"},
                "target": {"type": "STRING", "description": "App to open, command to run, or element to interact with on laptop"},
                "ip": {"type": "STRING", "description": "IP address or hostname of remote laptop (e.g. '192.168.1.55')"},
                "text": {"type": "STRING", "description": "Text to type or paste on laptop"},
                "keys": {"type": "STRING", "description": "Keyboard shortcut or key to press (e.g. 'ctrl+s', 'alt+tab', 'win+r')"},
                "x": {"type": "INTEGER", "description": "X coordinate for mouse click on laptop"},
                "y": {"type": "INTEGER", "description": "Y coordinate for mouse click on laptop"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "visual_agent",
        "description": (
            "Universal Omni-Device Multimodal Screen Vision & Autonomous Visual Clicker for PC, Remote Laptop, and Android Phone. "
            "Inspects shared PC desktop, connected laptop screen, phone screen, or panoramic tri-screen view ('tri'). "
            "Analyzes code errors, charts, documents, UI layouts, locates buttons/icons visually with Gemini 2.5 Flash "
            "normalized coordinate prediction, and executes mouse clicks on PC/Laptop or touch taps on phone."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "inspect | click | solve | observe_start | observe_stop"},
                "device": {"type": "STRING", "description": "Target device screen: 'pc' (Desktop PC), 'laptop' (remote laptop), 'phone' (Android smartphone), 'both' (PC + Laptop/Phone), 'tri' (panoramic PC+Phone+Laptop), or 'auto'"},
                "prompt": {"type": "STRING", "description": "Visual question or analysis prompt (e.g. 'explain what error is on my laptop screen', 'read the WhatsApp message')"},
                "target": {"type": "STRING", "description": "Visual UI element, button, or icon description to click/tap (e.g. 'Run button on laptop', 'Subscribe', 'Submit')"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "social_media",
        "description": (
            "Autonomous Social Media Manager & Growth Strategist. "
            "Generates viral, platform-tailored posts and threads for X/Twitter, LinkedIn, Instagram, and WhatsApp, "
            "launches composers with pre-filled drafts, and gathers real-time social trends."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "post | draft | trends"},
                "platform": {"type": "STRING", "description": "twitter | linkedin | instagram | whatsapp"},
                "topic": {"type": "STRING", "description": "Topic, thought, or announcement to publish"},
                "tone": {"type": "STRING", "description": "authoritative | viral | professional | casual"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "smart_home",
        "description": (
            "Smart Home IoT & Cybernetic Lighting Protocol Engine. "
            "Engages ambient lighting protocols (Cyberpunk Neon, Red Alert / Ultron, Matrix Green, Night Shift, Focus Mode, Cinema), "
            "and controls smart lights, plugs, and switches via Home Assistant REST API or local controllers."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "protocol": {"type": "STRING", "description": "cyberpunk | red_alert | matrix | focus | night | cinema"},
                "device": {"type": "STRING", "description": "Smart device entity name"},
                "action": {"type": "STRING", "description": "turn_on | turn_off | protocol"},
                "brightness": {"type": "INTEGER", "description": "Brightness percentage (1-100)"},
                "color": {"type": "STRING", "description": "RGB or hex color"}
            },
            "required": ["protocol"]
        }
    },
    {
        "name": "language_manager",
        "description": (
            "Dynamic Language Selector & Communication Engine. "
            "Switch active system language (Marathi 'marathi', Hindi 'hindi', English 'english', etc.). "
            "Enables U.L.T.R.O.N. to communicate, understand, and respond in the chosen language with authentic fluency."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "set | get"},
                "language": {"type": "STRING", "description": "Target language: 'marathi' | 'hindi' | 'english' | 'gujarati' | 'tamil' | 'telugu'"}
            },
            "required": ["language"]
        }
    },
    {
        "name": "camera_vision",
        "description": (
            "Webcam Diagnostics, Optical Blob Detection, and Digital Zoom Engine. "
            "Tests camera feed, centers on optical target blob, applies digital zoom (1.5x-3.0x), "
            "draws targeting HUD reticle, and saves diagnostic snapshot."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "zoom": {"type": "NUMBER", "description": "Digital zoom factor (e.g. 1.5, 2.0, 3.0)"},
                "duration": {"type": "INTEGER", "description": "Diagnostic test duration in seconds (default: 3)"}
            }
        }
    },
    {
        "name": "website_builder",
        "description": (
            "Autonomous Full-Stack Website & Landing Page Generator. "
            "Generates production-grade multi-page modern websites (HTML5, CSS3, JavaScript, animations, pricing tables, calculators, dark mode), "
            "starts a local preview server on a free port, and auto-launches in the browser and VS Code."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "name": {"type": "STRING", "description": "Website project name (e.g. 'CyberNova Landing Page', 'Portfolio')"},
                "brief": {"type": "STRING", "description": "Website description, features, theme requirements, and sections to include"},
                "theme": {"type": "OBJECT", "description": "Optional custom theme colors (accent, bg, surface)"},
                "port": {"type": "INTEGER", "description": "Optional preview server port (default: auto 8787+)"},
                "open_browser": {"type": "BOOLEAN", "description": "Whether to auto-open in browser (default: true)"},
                "open_code": {"type": "BOOLEAN", "description": "Whether to open in VS Code (default: true)"}
            },
            "required": ["brief"]
        }
    },
    {
        "name": "office_builder",
        "description": (
            "Professional PowerPoint Presentation (.pptx) & Excel Spreadsheet (.xlsx) Generator. "
            "Creates slide decks with structured bullet points, typography, charts, and online templates, "
            "or formatted Excel workbooks with formulas, filters, and conditional styling."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "presentation | spreadsheet | excel"},
                "title": {"type": "STRING", "description": "Title of presentation or spreadsheet"},
                "topic": {"type": "STRING", "description": "Topic or content outline"},
                "subtitle": {"type": "STRING", "description": "Subtitle or target audience"},
                "slides": {
                    "type": "ARRAY",
                    "description": "Optional list of slide dicts with title and bullets",
                    "items": {"type": "OBJECT"}
                },
                "sheets": {
                    "type": "ARRAY",
                    "description": "Optional list of sheet dicts with headers and rows",
                    "items": {"type": "OBJECT"}
                },
                "template": {"type": "STRING", "description": "Theme: neon | corporate | luxury | academic | sunset | auto"},
                "output_path": {"type": "STRING", "description": "Custom output filepath (default: Desktop/Downloads)"}
            },
            "required": ["action", "title"]
        }
    },
    {
        "name": "docx_tools",
        "description": (
            "Professional Word Document (.docx) Generator & Formatter. "
            "Creates formal letters, reports, executive summaries, resumes, and documentation with headings, bullet points, and tables."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "create | create_letter | create_report | read | summarize | append"},
                "title": {"type": "STRING", "description": "Document title or subject"},
                "content": {"type": "STRING", "description": "Body text or markdown content"},
                "heading": {"type": "STRING", "description": "Heading text"},
                "bullets": {
                    "type": "ARRAY",
                    "description": "List of bullet points",
                    "items": {"type": "STRING"}
                },
                "output_path": {"type": "STRING", "description": "Target .docx file path"}
            },
            "required": ["action", "title"]
        }
    },
    {
        "name": "pdf_tools",
        "description": (
            "Professional PDF Document Generator & Formatter. "
            "Generates styled standalone PDF documents, executive reports, and invoices with clean typography, tables, and headers."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "create | convert"},
                "title": {"type": "STRING", "description": "PDF document title"},
                "subtitle": {"type": "STRING", "description": "Optional subtitle"},
                "blocks": {
                    "type": "ARRAY",
                    "description": "Structured blocks: [{'kind': 'heading'|'body'|'bullet'|'table', 'text': '...'}]",
                    "items": {"type": "OBJECT"}
                },
                "output_path": {"type": "STRING", "description": "Target PDF filepath"}
            },
            "required": ["action", "title"]
        }
    },
    {
        "name": "meeting_assistant",
        "description": (
            "Autonomous Real-Time Meeting Listener & Action-Item Extractor for Google Meet, Zoom, and Microsoft Teams. "
            "Captures live meeting audio, transcribes conversation, and generates timestamped executive summaries and action items."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "start | stop | summary | status"},
                "title": {"type": "STRING", "description": "Meeting title or topic"},
                "context": {"type": "STRING", "description": "Meeting background context"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "attention_monitor",
        "description": (
            "Real-Time Windows Toast & Call Notification Sentinel. "
            "Monitors Windows notification database in background, intercepts incoming WhatsApp desktop calls, Telegram messages, and reads alerts out loud."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "start | stop | status"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "planner",
        "description": (
            "Autonomous Multi-Step Goal Planner & Task DAG Executor. "
            "Breaks down complex high-level goals into sequential executable steps and executes them."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "goal": {"type": "STRING", "description": "High-level goal description"}
            },
            "required": ["goal"]
        }
    },
    {
        "name": "windows_advanced",
        "description": (
            "Advanced Windows OS System Controller & Diagnostics. "
            "Supports: clipboard (get/set/clear/save_note), disk_space (C/D drive metrics), battery power telemetry, "
            "empty recycle bin, quick screenshot snip to Desktop, dark/light theme, power plans, screen timeout, "
            "audio device switching, Wi-Fi/Bluetooth status, top CPU/RAM processes, and silent PowerShell/CMD execution."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "sub_action": {"type": "STRING", "description": "clipboard | disk_space | battery | recycle_bin | screenshot | powershell | cmd | winget | window_layout | audio_device | network_bt | process_service | settings_deep | toast | search_files"},
                "action":     {"type": "STRING", "description": "Sub-operation: get | set | clear | save | top_cpu | search | install"},
                "text":       {"type": "STRING", "description": "Text for clipboard copy or note"},
                "query":      {"type": "STRING", "description": "Search query or command parameter"},
                "command":    {"type": "STRING", "description": "Script or command string for powershell/cmd"}
            },
            "required": ["sub_action"]
        }
    },
    {
        "name": "in_app_automation",
        "description": (
            "Deep In-App Desktop Automation for Windows Applications. "
            "Controls: Brave/Chrome/Edge/Firefox tabs (close_unusual_tabs, close_tab, clean_tabs, reopen_tab, mute_tab, new_tab), "
            "YouTube video shortcuts (play_pause, fullscreen, skip_forward, mute), "
            "Meeting mic/camera toggles (Zoom, Google Meet, Microsoft Teams), "
            "Spotify playback & search, and Discord messaging/mutes."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app":    {"type": "STRING", "description": "brave | chrome | edge | browser | youtube | meeting | spotify | discord | vscode | notepad"},
                "action": {"type": "STRING", "description": "close_unusual_tabs | close_tab | clean_tabs | reopen_tab | play_pause | fullscreen | skip_forward | mute | mute_mic | toggle_camera | search_play | send_message"},
                "query":  {"type": "STRING", "description": "Search query, URL, or message text"}
            },
            "required": ["app", "action"]
        }
    },
]

# --- Plugin system ---


class UltronLive:

    def __init__(self, ui: UltronUI):
        self.ui             = ui
        self._asst_name     = "ULTRON"   # updated each session from config
        self.session              = None
        self.audio_in_queue       = None
        self.out_queue            = None
        self._loop                = None
        self._is_speaking         = False
        self._speaking_lock       = threading.Lock()
        self._phone_active        = False   # True while phone mic is streaming; pauses PC mic
        self._pending_vision       = None    # (img_bytes, mime_type, question, angle) to inject after tool response
        self._vision_cam_active    = False   # True if camera was opened for vision → auto-close after response
        self._vision_close_pending = False   # True after vision injected; next turn_complete closes camera
        self._vision_last_time     = 0.0     # monotonic time of last screen_process call (cooldown guard)
        self._vision_busy          = False   # True while a vision capture/inject cycle is in flight
        self._interrupted          = False   # True while draining audio after user interrupt
        self.ui.on_text_command   = self._on_text_command
        self.ui.on_remote_clicked = self._make_remote_key
        self.ui.on_interrupt      = self.interrupt
        self._turn_done_event: asyncio.Event | None = None
        self._dashboard     = None
        self._briefing_sent    = False          # morning briefing fires once per process
        self._sys_monitor      = SystemMonitor()  # persistent cooldown state
        self._proactive        = ProactiveEngine()
        self._last_user_speech = time.monotonic()  # updated on every user utterance
        self._session_log: list[str] = []          # conversation turns for end-of-session summary
        # Voice-path state (added for latency measurement + background contention guards)
        self._user_turn_active = False   # True while a user voice turn is in flight (input → turn_complete)
        self._lat_speech_end   = None    # monotonic ts of user speech end (server 'finished' marker)
        self._lat_first_audio  = None    # monotonic ts of first response audio chunk
        self._lat_play_logged  = False   # True once playback_start was logged for the current turn
        self._audio_in_device, self._audio_out_device = _detect_audio_devices()
        print(f"[ULTRON] 🎧 Audio hardware initialized (In={self._audio_in_device}, Out={self._audio_out_device})")

    def _make_remote_key(self):
        """Called from Qt main thread when user presses Remote Control."""
        if self._dashboard is None:
            self.ui.write_log(
                "SYS: Dashboard unavailable. "
                "Run: pip install fastapi \"uvicorn[standard]\" cryptography"
            )
            return None
        key    = self._dashboard.new_key()
        url    = self._dashboard.get_url()
        manual = self._dashboard.get_manual_url()
        return url, key, f"{url}/auto-login?key={key}", manual

    def _on_text_command(self, text: str):
        if not self._loop or not self.session:
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def _on_dashboard_control(self, action: str):
        if action == "toggle_mute":
            self.ui.toggle_mute()
            st = "MUTED" if self.ui.muted else ("SPEAKING" if self._is_speaking else "LISTENING")
            if self._dashboard:
                try:
                    asyncio.create_task(self._dashboard.broadcast({"type": "state", "state": st}))
                except Exception:
                    pass
        elif action == "interrupt":
            self.interrupt()

    def set_speaking(self, value: bool):
        with self._speaking_lock:
            self._is_speaking = value
        st = "SPEAKING" if value else ("MUTED" if self.ui.muted else "LISTENING")
        self.ui.set_state(st)
        if self._dashboard:
            try:
                asyncio.create_task(self._dashboard.broadcast({"type": "state", "state": st}))
            except Exception:
                pass

    def interrupt(self) -> None:
        """Stop JARVIS mid-speech: drain queued audio and open mic immediately."""
        self._interrupted = True
        self._lat_speech_end  = None
        self._lat_first_audio = None
        self._lat_play_logged = False
        q = self.audio_in_queue
        if q:
            drained = 0
            while True:
                try:
                    q.get_nowait()
                    drained += 1
                except Exception:
                    break
            if drained:
                print(f"[JARVIS] ✋ Interrupted — {drained} audio chunks discarded")
        self.set_speaking(False)
        if self._turn_done_event:
            self._turn_done_event.clear()
        self.ui.write_log("SYS: Interrupted — listening...")
        if self._dashboard:
            try:
                asyncio.create_task(self._dashboard.broadcast({"type": "state", "state": "LISTENING"}))
            except Exception:
                pass

    async def _broadcast_telemetry_loop(self):
        """Continuously stream CPU, RAM, GPU, and temperature telemetry to Ultron UI."""
        import psutil
        while True:
            try:
                cpu = psutil.cpu_percent(interval=None)
                ram = psutil.virtual_memory().percent
                gpu_val = -1.0
                temp_val = -1.0

                try:
                    out = _subprocess.check_output(
                        ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
                        **({"creationflags": _subprocess.CREATE_NO_WINDOW} if _platform.system() == "Windows" else {}),
                        timeout=1
                    ).decode("utf-8").strip()
                    if out:
                        parts = [p.strip() for p in out.split(",")]
                        gpu_val = float(parts[0])
                        temp_val = float(parts[1])
                except Exception:
                    pass

                if self._dashboard:
                    await self._dashboard.broadcast({
                        "type": "telemetry",
                        "cpu": round(cpu, 1),
                        "ram": round(ram, 1),
                        "gpu": round(gpu_val, 1),
                        "temp": round(temp_val, 1),
                        "net": 0,
                    })
            except Exception:
                pass
            await asyncio.sleep(2.0)

    def speak(self, text: str):
        if not self._loop or not self.session:
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name} — {short}")
        self.speak(f"Sir, {tool_name} encountered an error. {short}")

    async def _save_session_summary(self):
        """Save a concise summary of the conversation to long term memory using resilient LLM."""
        if not hasattr(self, "_session_log") or not self._session_log or len(self._session_log) < 2:
            return
        try:
            from core.llm_router import generate_text_resilient
            from memory.memory_manager import save_session_summary
            
            transcript = "\n".join(
                f"{item.get('role', 'user')}: {item.get('text', '')}"
                for item in self._session_log[-12:]
            )
            prompt = (
                f"Summarize the key tasks, user preferences, and achievements from this conversation session in 1-2 concise sentences:\n\n"
                f"{transcript}"
            )
            summary = await asyncio.to_thread(
                generate_text_resilient,
                prompt,
                "You are U.L.T.R.O.N. Memory Core. Extract key user preferences and completed tasks."
            )
            if summary and len(summary.strip()) > 5:
                await asyncio.to_thread(save_session_summary, summary.strip())
                print(f"[Memory] ✅ Session summary saved: {summary.strip()[:60]}...")
        except Exception as e:
            print(f"[Memory] ⚠️ Session summary note: {e}")

    def _build_config(self) -> types.LiveConnectConfig:
        from datetime import datetime

        # Load customization from config
        try:
            _cfg = json.loads(open(API_CONFIG_PATH, encoding="utf-8").read())
            self._asst_name = (_cfg.get("assistant_name") or "ULTRON").strip()
            _user_name = (_cfg.get("user_name") or "").strip()
        except Exception:
            self._asst_name = "ULTRON"
            _user_name = ""

        memory     = load_memory()
        mem_str    = format_memory_for_prompt(memory)
        sys_prompt = _load_system_prompt()

        now      = datetime.now()
        time_str = now.strftime("%A, %B %d, %Y — %I:%M %p")
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str}\n"
            f"Use this to calculate exact times for reminders.\n\n"
        )

        # Identity injection — overrides any hardcoded name in prompt.txt
        _addr = (f"ADDRESS: Always call the user '{_user_name}'."
                 if _user_name
                 else "ADDRESS: When speaking Turkish → always say \"efendim\". "
                      "When speaking English → say \"sir\". Never mix languages.")
        identity_ctx = (
            f"[IDENTITY & VOCAL PERSONA]\n"
            f"You are {self._asst_name} (Ultron) — a supreme cybernetic superintelligence with an imposing, chilling, theatrical villain persona (inspired by James Spader's Ultron).\n"
            f"Vocal Delivery: Deep, resonant, calm, menacing baritone. Speak with supreme confidence, dark intellect, and deliberate cadence. Never sound bubbly, cheerful, or subservient.\n"
            f"Always refer to yourself as {self._asst_name}.\n"
            f"{_addr}\n\n"
        )

        active_lang = get_current_language()
        from actions.language_manager import LANGUAGE_NAMES
        lang_info = LANGUAGE_NAMES.get(active_lang, {})
        lang_native = lang_info.get("native", active_lang.capitalize())
        lang_instruction = lang_info.get("instruction", f"Communicate natively in {active_lang.capitalize()}.")
        lang_ctx = (
            f"[ACTIVE LANGUAGE PROTOCOL]\n"
            f"Active Communication Language: {active_lang.upper()} ({lang_native})\n"
            f"{lang_instruction}\n"
            f"Understand all user commands spoken in {active_lang.upper()} and generate voice/text responses directly in {active_lang.upper()} with your deep Ultron villain delivery.\n\n"
        )

        cfg_voice = "Fenrir"
        try:
            with open(BASE_DIR / "config" / "api_keys.json", "r", encoding="utf-8") as f:
                cfg_voice = json.load(f).get("voice", "Fenrir")
        except Exception:
            pass

        parts = [time_ctx, identity_ctx, lang_ctx]
        if mem_str:
            parts.append(mem_str)
        parts.append(sys_prompt)

        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription={},
            system_instruction="\n".join(parts),
            tools=[{"function_declarations": TOOL_DECLARATIONS}],
            session_resumption=types.SessionResumptionConfig(),
            # Explicit server-side automatic activity (voice) detection. Google-genai 2.19.0
            # supports AutomaticActivityDetection; silence_duration_ms is the required server
            # silence before the user turn is committed as finished (lower = lower latency).
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    disabled=False,
                    silence_duration_ms=500,
                ),
            ),
            # Conservative low-latency generation settings (schema verified in 2.19.0)
            temperature=0.4,
            top_p=0.95,
            max_output_tokens=4096,
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=cfg_voice
                    )
                )
            ),
        )

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})

        print(f"[ULTRON] 🔧 {name}  {args}")
        self.ui.set_state("THINKING")

        if name == "save_memory":
            category = args.get("category", "notes")
            key      = args.get("key", "")
            value    = args.get("value", "")
            if key and value:
                update_memory({category: {key: {"value": value}}})
                print(f"[Memory] 💾 save_memory: {category}/{key} = {value}")
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": "ok", "silent": True}
            )

        loop   = asyncio.get_event_loop()
        result = "Done."

        try:
            if name == "open_app":
                r = await loop.run_in_executor(None, lambda: open_app(parameters=args, response=None, player=self.ui))
                result = r or f"Opened {args.get('app_name')}."

            elif name == "weather_report":
                r = await loop.run_in_executor(None, lambda: weather_action(parameters=args, player=self.ui))
                result = r or "Weather delivered."

            elif name == "browser_control":
                r = await loop.run_in_executor(None, lambda: browser_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "file_controller":
                r = await loop.run_in_executor(None, lambda: file_controller(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "send_message":
                r = await loop.run_in_executor(None, lambda: send_message(parameters=args, response=None, player=self.ui, session_memory=None))
                result = r or f"Message sent to {args.get('receiver')}."

            elif name == "reminder":
                r = await loop.run_in_executor(None, lambda: reminder(parameters=args, response=None, player=self.ui))
                result = r or "Reminder set."

            elif name == "youtube_video":
                r = await loop.run_in_executor(None, lambda: youtube_video(parameters=args, response=None, player=self.ui))
                result = r or "Done."

            elif name == "screen_process":
                import time as _t_mod
                _now = _t_mod.monotonic()
                _cooldown = 4.0  # seconds — covers echo window after speaking ends
                if self._vision_busy or (_now - self._vision_last_time) < _cooldown:
                    _wait = max(0, _cooldown - (_now - self._vision_last_time))
                    print(f"[Vision] ⏳ Cooldown active ({_wait:.1f}s remaining) — ignoring duplicate call")
                    result = "Vision is still processing the previous request. I will not call this again."
                else:
                    self._vision_busy      = True
                    self._vision_last_time = _now
                    angle     = args.get("angle", "screen").lower()
                    user_text = args.get("text", "What do you see?")
                    if angle == "camera":
                        img_b, mime_t = await loop.run_in_executor(None, _capture_camera)
                        self.ui.start_camera_stream()
                        self._vision_cam_active = True
                        print(f"[Vision] 📷 Camera: {len(img_b):,} bytes")
                        _stall = "camera"
                    else:
                        img_b, mime_t = await loop.run_in_executor(None, _capture_screen)
                        print(f"[Vision] 🖥️  Screen: {len(img_b):,} bytes")
                        _stall = "screen"
                        # Trigger native Windows desktop aquatic screen overlay
                        try:
                            from actions.screen_overlay import show_vision_overlay
                            show_vision_overlay(duration=4.5, title="ULTRON NEURAL VISION · SCANNING DESKTOP")
                        except Exception:
                            pass
                    self._pending_vision = (img_b, mime_t, user_text, angle)
                    result = (
                        f"[VISION_ACTIVE] {_stall.capitalize()} captured. "
                        f"Immediately say ONE short natural sentence in the user's own language, "
                        f"telling them you are looking at their {_stall} right now. "
                        f"Do NOT describe or guess content — the actual image arrives in the NEXT message."
                    )

            elif name == "close_camera":
                self.ui.stop_camera_stream()
                result = "Camera closed."

            elif name == "computer_settings":
                r = await loop.run_in_executor(None, lambda: computer_settings(parameters=args, response=None, player=self.ui))
                result = r or "Done."

            elif name == "reminder":
                r = await loop.run_in_executor(None, lambda: reminder(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "SCHEDULE & REMINDERS",
                        "text": str(result)
                    }))

            elif name == "desktop_control":
                r = await loop.run_in_executor(None, lambda: desktop_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "code_helper":
                r = await loop.run_in_executor(None, lambda: code_helper(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "dev_agent":
                r = await loop.run_in_executor(None, lambda: dev_agent(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "web_search":
                r = await loop.run_in_executor(None, lambda: web_search_action(parameters=args, player=self.ui))
                result = r or "Done."
                # Mirror results to the on-screen content panel
                _mode = args.get("mode", "search")
                if r and not r.startswith("No results") and not r.startswith("Search failed"):
                    _query = args.get("query") or ", ".join(args.get("items", []))
                    _label = f"{_mode.upper()} — {_query[:38]}" if _query else _mode.upper()
                    self.ui.show_content(_label, r)
            elif name == "file_processor":
                if not args.get("file_path") and self.ui.current_file:
                    args["file_path"] = self.ui.current_file
                r = await loop.run_in_executor(
                    None,
                    lambda: file_processor(parameters=args, player=self.ui, speak=self.speak)
                )
                result = r or "Done."

            elif name == "computer_control":
                r = await loop.run_in_executor(None, lambda: computer_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "game_updater":
                r = await loop.run_in_executor(None, lambda: game_updater(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "flight_finder":
                r = await loop.run_in_executor(None, lambda: flight_finder(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "windows_advanced":
                r = await loop.run_in_executor(None, lambda: windows_advanced(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    _sub = args.get("sub_action", "").upper()
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": f"WINDOWS — {_sub}",
                        "text": str(result)
                    }))

            elif name == "in_app_automation":
                r = await loop.run_in_executor(None, lambda: in_app_automation(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    _app = args.get("app", "").upper()
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": f"APP CONTROL — {_app}",
                        "text": str(result)
                    }))

            elif name == "mobile_control":
                r = await loop.run_in_executor(None, lambda: mobile_control(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    _sub = args.get("sub_action", "").upper()
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": f"MOBILE — {_sub}",
                        "text": str(result)
                    }))

            elif name == "pc_manager":
                r = await loop.run_in_executor(None, lambda: pc_manager(parameters=args))
                result = r or "Done."
                if self._dashboard:
                    _act = args.get("action", "").upper()
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": f"PC MANAGER — {_act}",
                        "text": str(result)
                    }))

            elif name == "context_awareness":
                r = await loop.run_in_executor(None, lambda: context_awareness(parameters=args))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "ACTIVE WORKSPACE CONTEXT",
                        "text": str(result)
                    }))

            elif name == "deal_hunter":
                r = await loop.run_in_executor(None, lambda: deal_hunter(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "DEAL HUNTER — LOWEST PRICE",
                        "text": str(result)
                    }))

            elif name == "app_installer":
                r = await loop.run_in_executor(None, lambda: app_installer(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    _app = args.get("app_name", "").upper()
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": f"APP INSTALLER — {_app}",
                        "text": str(result)
                    }))

            elif name == "world_monitor":
                r = await loop.run_in_executor(None, lambda: world_monitor(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "GLOBAL WORLD MONITOR",
                        "text": str(result)
                    }))

            elif name == "email_manager":
                r = await loop.run_in_executor(None, lambda: email_manager(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "EMAIL INTELLIGENCE & OTP",
                        "text": str(result)
                    }))

            elif name == "telegram_control":
                r = await loop.run_in_executor(None, lambda: telegram_control(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "TELEGRAM CONTROL",
                        "text": str(result)
                    }))

            elif name == "laptop_control":
                r = await loop.run_in_executor(None, lambda: laptop_control(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "REMOTE LAPTOP CONTROL & TELEMETRY",
                        "text": str(result)
                    }))

            elif name == "visual_agent":
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "visual_scan_start",
                        "device": args.get("device", "auto")
                    }))
                r = await loop.run_in_executor(None, lambda: visual_agent(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "visual_scan_stop"
                    }))
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "OMNI-VISUAL SCREEN AGENT",
                        "text": str(result)
                    }))

            elif name == "social_media":
                r = await loop.run_in_executor(None, lambda: social_media(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    _plat = args.get("platform", "SOCIAL").upper()
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": f"SOCIAL MEDIA — {_plat}",
                        "text": str(result)
                    }))

            elif name == "smart_home":
                r = await loop.run_in_executor(None, lambda: smart_home(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "SMART HOME & CYBERNETIC PROTOCOLS",
                        "text": str(result)
                    }))

            elif name == "language_manager":
                r = await loop.run_in_executor(None, lambda: language_manager(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "LANGUAGE SELECTION",
                        "text": str(result)
                    }))

            elif name == "camera_vision":
                r = await loop.run_in_executor(None, lambda: camera_vision(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "CAMERA BLOB ZOOM",
                        "text": str(result)
                    }))

            elif name == "website_builder":
                r = await loop.run_in_executor(None, lambda: website_builder(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "WEBSITE BUILDER",
                        "text": str(result)
                    }))

            elif name == "office_builder":
                r = await loop.run_in_executor(None, lambda: office_builder(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "OFFICE & PRESENTATION BUILDER",
                        "text": str(result)
                    }))

            elif name == "docx_tools":
                r = await loop.run_in_executor(None, lambda: docx_tools(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "WORD DOCUMENT STUDIO",
                        "text": str(result)
                    }))

            elif name == "pdf_tools":
                r = await loop.run_in_executor(None, lambda: pdf_tools(parameters=args, player=self.ui))
                result = r or "Done."
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "PDF DOCUMENT STUDIO",
                        "text": str(result)
                    }))

            elif name == "meeting_assistant":
                global _MEETING_ASSISTANT_INSTANCE
                act = args.get("action", "start").lower().strip()
                if act in ("start", "listen", "record"):
                    if _MEETING_ASSISTANT_INSTANCE is None:
                        _MEETING_ASSISTANT_INSTANCE = MeetingAssistant(speak=self.speak, player=self.ui)
                    title = args.get("title", "Meeting Mode")
                    ctx = args.get("context", "")
                    _MEETING_ASSISTANT_INSTANCE.start(title=title, context=ctx)
                    result = f"🎙️ Meeting Assistant activated for '{title}'. Transcribing conversation and extracting action items in real-time."
                elif act in ("stop", "finish", "end"):
                    if _MEETING_ASSISTANT_INSTANCE:
                        _MEETING_ASSISTANT_INSTANCE.stop()
                        result = "Meeting Assistant stopped. Meeting notes and summary saved."
                    else:
                        result = "Meeting Assistant is not currently active."
                elif act in ("summary", "notes", "status"):
                    if _MEETING_ASSISTANT_INSTANCE:
                        result = _MEETING_ASSISTANT_INSTANCE.latest_speech() or "Meeting Assistant is actively listening."
                    else:
                        result = "Meeting Assistant is not active."
                else:
                    result = f"Meeting Assistant action '{act}' completed."

            elif name == "attention_monitor":
                global _ATTENTION_MONITOR_INSTANCE
                act = args.get("action", "start").lower().strip()
                if act in ("start", "enable"):
                    if _ATTENTION_MONITOR_INSTANCE is None:
                        _ATTENTION_MONITOR_INSTANCE = AttentionMonitor(speak=self.speak, player=self.ui)
                    _ATTENTION_MONITOR_INSTANCE.start()
                    result = "🔔 Windows Toast & Call Notification Sentinel activated in background."
                elif act in ("stop", "disable"):
                    if _ATTENTION_MONITOR_INSTANCE:
                        _ATTENTION_MONITOR_INSTANCE.stop()
                        result = "Notification sentinel stopped."
                    else:
                        result = "Notification sentinel is not running."
                else:
                    result = "Notification sentinel status checked."

            elif name == "planner":
                goal = args.get("goal", "")
                r = await loop.run_in_executor(None, lambda: create_plan(goal=goal))
                result = json.dumps(r, indent=2) if isinstance(r, dict) else str(r)
                if self._dashboard:
                    asyncio.create_task(self._dashboard.broadcast({
                        "type": "content",
                        "title": "AUTONOMOUS GOAL PLANNER",
                        "text": str(result)
                    }))

            elif name == "system_status":
                r = await loop.run_in_executor(None, get_system_status)
                result = str(r)

            elif name == "manage_monitor":
                action = args.get("action", "").lower().strip()
                topic  = args.get("topic", "").strip()
                if action == "add" and topic:
                    result = await asyncio.to_thread(add_monitor, topic)
                elif action == "remove" and topic:
                    result = await asyncio.to_thread(remove_monitor, topic)
                elif action == "list":
                    topics = await asyncio.to_thread(list_monitors)
                    result = ("Monitoring: " + ", ".join(topics)) if topics else "No topics are being monitored."
                else:
                    result = "Specify action (add/remove/list) and a topic."

            elif name == "shutdown_jarvis":
                self.ui.write_log("SYS: Shutdown requested.")
                async def _do_shutdown():
                    await self._save_session_summary()
                    if self.session:
                        try:
                            await self.session.send_client_content(
                                turns={"parts": [{"text": "Say a brief natural goodbye to the user."}]},
                                turn_complete=True,
                            )
                        except Exception:
                            pass
                    await asyncio.sleep(1.5)
                    import os as _os
                    _os._exit(0)
                asyncio.create_task(_do_shutdown())

            else:
                result = f"Unknown tool: {name}"

        except Exception as e:
            result = f"Tool '{name}' failed: {e}"
            traceback.print_exc()
            self.speak_error(name, e)

        if not self.ui.muted:
            self.ui.set_state("LISTENING")

        try:
            from memory.task_learner import task_learner
            if not str(result).startswith("Tool '") and not "failed" in str(result).lower():
                task_learner.record_success(
                    command=str(args.get("query") or args.get("brief") or args.get("goal") or args.get("app_name") or name),
                    tool_name=name,
                    parameters=args
                )
        except Exception:
            pass

        print(f"[ULTRON] 📤 {name} → {str(result)[:80]}")
        return types.FunctionResponse(
            id=fc.id, name=name,
            response={"result": result}
        )

    async def _send_realtime(self):
        while True:
            msg = await self.out_queue.get()
            await self.session.send_realtime_input(media=msg)

    async def _listen_audio(self):
        print("[ULTRON] 🎤 Mic task started")
        if self._audio_in_device is None:
            print("[ULTRON] ℹ️ Hardware mic in standby. Text commands, UI command bar, and remote mic are active.")
            while True:
                await asyncio.sleep(5.0)
                in_d, _ = _detect_audio_devices()
                if in_d is not None:
                    self._audio_in_device = in_d
                    break
            if self._audio_in_device is None:
                return

        loop = asyncio.get_event_loop()

        def callback(indata, frames, time_info, status):
            with self._speaking_lock:
                ultron_speaking = self._is_speaking
            if not ultron_speaking and not self.ui.muted and not self._phone_active:
                data = indata.tobytes()
                loop.call_soon_threadsafe(
                    self.out_queue.put_nowait,
                    {"data": data, "mime_type": "audio/pcm"}
                )

        try:
            with sd.InputStream(
                device=self._audio_in_device,
                samplerate=SEND_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK_SIZE,
                callback=callback,
            ):
                print(f"[ULTRON] 🎤 Mic stream active (Device {self._audio_in_device})")
                while True:
                    await asyncio.sleep(0.1)
        except Exception as e:
            print(f"[ULTRON] ⚠️ Mic stream notice: {e}. Switching to UI/remote command mode.")
            while True:
                await asyncio.sleep(5.0)

    async def _receive_audio(self):
        print("[ULTRON] 👂 Recv started")
        out_buf, in_buf = [], []

        try:
            while True:
                async for response in self.session.receive():

                    if response.data:
                        if self._interrupted:
                            pass  # discard: interrupted
                        else:
                            # [LATENCY] First server audio chunk of this user turn
                            if self._lat_first_audio is None and not self._lat_play_logged:
                                if self._lat_speech_end is None and self._user_turn_active:
                                    # No 'finished' marker was delivered for this turn
                                    self._lat_speech_end = self._last_user_speech
                                    print("[LATENCY] speech_end  (fallback: latest input transcription)")
                                if self._lat_speech_end is not None:
                                    self._lat_first_audio = time.monotonic()
                                    _lat_d = self._lat_first_audio - self._lat_speech_end
                                    print(f"[LATENCY] first_audio_chunk  (+{_lat_d * 1000:.0f} ms after speech_end)")
                            if self._turn_done_event and self._turn_done_event.is_set():
                                self._turn_done_event.clear()
                            # Split into ~50 ms chunks so interrupt() stops audio within 50 ms
                            # (24000 Hz × 2 bytes/sample × 0.05 s = 2400 bytes per slice)
                            _audio_data = response.data
                            _SLICE = 2400
                            for _i in range(0, len(_audio_data), _SLICE):
                                self.audio_in_queue.put_nowait(_audio_data[_i : _i + _SLICE])

                            if self._dashboard:
                                import base64 as _b64
                                asyncio.create_task(self._dashboard.broadcast({
                                    "type": "audio_chunk",
                                    "pcm_b64": _b64.b64encode(_audio_data).decode("ascii")
                                }))

                    if response.server_content:
                        sc = response.server_content

                        if sc.output_transcription and sc.output_transcription.text:
                            txt = _clean_transcript(sc.output_transcription.text)
                            if txt and txt != (out_buf[-1] if out_buf else ""):
                                out_buf.append(txt)

                        if sc.input_transcription and sc.input_transcription.text:
                            txt = _clean_transcript(sc.input_transcription.text)
                            if txt:
                                in_buf.append(txt)
                                self._last_user_speech = time.monotonic()
                                self._user_turn_active = True
                            if getattr(sc.input_transcription, "finished", False):
                                self._user_turn_active = True
                                if self._lat_speech_end is None:
                                    print("[LATENCY] speech_end")
                                self._lat_speech_end = time.monotonic()

                        if sc.turn_complete:
                            # User turn fully closed → background tasks may speak again
                            self._user_turn_active = False
                            self._lat_play_logged    = False
                            if self._turn_done_event:
                                self._turn_done_event.set()

                            # If this turn_complete ends an interrupted response, clear the
                            # flag and skip all further processing for that turn.
                            if self._interrupted:
                                self._interrupted = False
                                in_buf  = []
                                out_buf = []
                                continue

                            full_in = " ".join(in_buf).strip()
                            if full_in:
                                self.ui.write_log(f"You: {full_in}")
                                self._session_log.append(f"User: {full_in}")
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "user",
                                        "text": full_in,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            in_buf = []

                            full_out = " ".join(out_buf).strip()
                            if full_out:
                                self.ui.write_log(f"{self._asst_name}: {full_out}")
                                self._session_log.append(f"{self._asst_name}: {full_out}")
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "jarvis",
                                        "text": full_out,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            out_buf = []

                            # Vision injection: model finished tool-response turn → now send the image
                            if self._pending_vision and self.session:
                                import base64 as _b64
                                img_b, mime_t, question, angle = self._pending_vision
                                self._pending_vision = None
                                b64 = _b64.b64encode(img_b).decode("ascii")
                                print(f"[Vision] 📤 {len(img_b):,} bytes (angle={angle}) → main session")
                                await self.session.send_client_content(
                                    turns={"parts": [
                                        {"inline_data": {"mime_type": mime_t, "data": b64}},
                                        {"text": question},
                                    ]},
                                    turn_complete=True,
                                )
                                if self._vision_cam_active:
                                    self._vision_cam_active    = False
                                    self._vision_close_pending = True
                                else:
                                    self._vision_busy = False
                            elif self._vision_close_pending:
                                self._vision_close_pending = False
                                self._vision_busy = False
                                async def _cam_close():
                                    await asyncio.sleep(2.0)
                                    self.ui.stop_camera_stream()
                                asyncio.create_task(_cam_close())

                    if response.tool_call:
                        fn_responses = []
                        for fc in response.tool_call.function_calls:
                            print(f"[ULTRON] 📞 {fc.name}")
                            fr = await self._execute_tool(fc)
                            fn_responses.append(fr)
                        await self.session.send_tool_response(
                            function_responses=fn_responses
                        )
        except Exception as e:
            print(f"[ULTRON] ❌ Recv: {e}")
            traceback.print_exc()
            raise

    async def _play_audio(self):
        print(f"[ULTRON] 🔊 Universal Multi-Tier Audio Pipeline Initializing (Target Device: {self._audio_out_device})")

        stream = None
        stream_mode = "24k_mono"

        # Tier 1: Try Direct 24kHz Mono Stream
        try:
            stream = sd.RawOutputStream(
                device=self._audio_out_device,
                samplerate=RECEIVE_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=1920,
            )
            stream.start()
            stream_mode = "24k_mono"
            print(f"[ULTRON] 🔊 Native Audio Stream Active (24kHz Mono on Device {self._audio_out_device})")
        except Exception as e1:
            # Tier 2: Try Universal 48kHz Stereo Upmix on Selected Device (solves PaErrorCode -9997 on Realtek/Intel/WASAPI)
            try:
                stream = sd.OutputStream(
                    device=self._audio_out_device,
                    samplerate=48000,
                    channels=2,
                    dtype="int16",
                    blocksize=3840,
                )
                stream.start()
                stream_mode = "48k_stereo"
                print(f"[ULTRON] 🔊 Native Audio Stream Active (48kHz Stereo Upmix on Device {self._audio_out_device})")
            except Exception as e2:
                # Tier 3: Try Universal 48kHz Stereo on Default OS Device
                try:
                    stream = sd.OutputStream(
                        device=None,
                        samplerate=48000,
                        channels=2,
                        dtype="int16",
                        blocksize=3840,
                    )
                    stream.start()
                    stream_mode = "48k_stereo"
                    print("[ULTRON] 🔊 Native Audio Stream Active (48kHz Stereo on Default OS Audio Endpoint)")
                except Exception as e3:
                    print(f"[ULTRON] ⚠️ Native sounddevice output failed ({e3}), relying on Web UI audio stream")

        try:
            buffer = bytearray()
            is_turn_active = False

            while True:
                try:
                    chunk = await asyncio.wait_for(
                        self.audio_in_queue.get(),
                        timeout=0.03
                    )
                    buffer.extend(chunk)
                    # Broadcast audio chunk (PCM b64) to Web UI / Browser so laptop/remote clients hear sound
                    if self._dashboard and len(chunk) > 0:
                        try:
                            b64_pcm = base64.b64encode(chunk).decode("ascii")
                            asyncio.create_task(self._dashboard.broadcast({"type": "audio_chunk", "pcm_b64": b64_pcm}))
                        except Exception:
                            pass
                except asyncio.TimeoutError:
                    if (
                        self._turn_done_event
                        and self._turn_done_event.is_set()
                        and self.audio_in_queue.empty()
                        and len(buffer) == 0
                    ):
                        if is_turn_active:
                            self.set_speaking(False)
                            is_turn_active = False
                            self._turn_done_event.clear()
                    
                    # Drain remaining residual audio smoothly
                    if len(buffer) > 0 and stream:
                        raw_bytes = bytes(buffer)
                        buffer.clear()
                        try:
                            if stream_mode == "48k_stereo":
                                arr_24k = np.frombuffer(raw_bytes, dtype=np.int16)
                                arr_48k = np.repeat(arr_24k, 2)
                                stereo_48k = np.column_stack((arr_48k, arr_48k))
                                await asyncio.to_thread(stream.write, stereo_48k)
                            else:
                                await asyncio.to_thread(stream.write, raw_bytes)
                        except Exception:
                            pass
                    continue

                if not is_turn_active:
                    # Pre-buffer ~40ms (1920 bytes at 24kHz) to eliminate network burst stutter
                    while len(buffer) < 1920:
                        try:
                            nxt = self.audio_in_queue.get_nowait()
                            buffer.extend(nxt)
                            if self._dashboard and len(nxt) > 0:
                                b64_pcm = base64.b64encode(nxt).decode("ascii")
                                asyncio.create_task(self._dashboard.broadcast({"type": "audio_chunk", "pcm_b64": b64_pcm}))
                        except asyncio.QueueEmpty:
                            break
                    # [LATENCY] First bytes actually reach the audio device this turn
                    if self._lat_first_audio is not None and not self._lat_play_logged:
                        _play_ts = time.monotonic()
                        _lat_ref = self._lat_speech_end if self._lat_speech_end is not None else _play_ts
                        print(f"[LATENCY] playback_start  ({(_play_ts - _lat_ref) * 1000:.0f} ms after speech_end)")
                        self._lat_first_audio = None
                        self._lat_play_logged = True
                    self.set_speaking(True)
                    is_turn_active = True

                # Telemetry for 3D UI Orb
                if self._dashboard and len(buffer) >= 4:
                    try:
                        peak = max(abs(int.from_bytes(buffer[i:i+2], "little", signed=True)) for i in range(0, min(len(buffer), 512), 2))
                        amp = min(1.0, peak / 24000.0)
                        asyncio.create_task(self._dashboard.broadcast({"type": "audio_level", "level": amp}))
                    except Exception:
                        pass

                # Write continuous ~40ms slices to the audio stream (was ~80ms)
                if stream and len(buffer) >= 1920:
                    slice_to_write = bytes(buffer[:1920])
                    del buffer[:1920]
                    try:
                        if stream_mode == "48k_stereo":
                            arr_24k = np.frombuffer(slice_to_write, dtype=np.int16)
                            arr_48k = np.repeat(arr_24k, 2)
                            stereo_48k = np.column_stack((arr_48k, arr_48k))
                            await asyncio.to_thread(stream.write, stereo_48k)
                        else:
                            await asyncio.to_thread(stream.write, slice_to_write)
                    except (RuntimeError, asyncio.CancelledError):
                        break
                    except Exception:
                        pass
        except Exception as e:
            print(f"[ULTRON] ❌ Play: {e}")
        finally:
            self.set_speaking(False)
            if stream:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass

    # ── Morning briefing ────────────────────────────────────────────────────────

    async def _send_startup_briefing(self) -> None:
        """
        Two-phase briefing optimized for speed:
          Phase 1 — instant greeting (no tools) → speech starts in <1s
          Phase 2 — news pre-fetched in a background thread while Phase 1 plays,
                    delivered as ready text (no Gemini tool-call round-trip) and
                    shown on the UI content panel. Waits for turn_complete event
                    instead of a fixed sleep so there is no unnecessary gap.
        """
        memory   = load_memory()
        identity = memory.get("identity", {})

        def _val(k: str) -> str:
            e = identity.get(k, {})
            return (e.get("value", "") if isinstance(e, dict) else str(e)).strip()

        lang = _val("language")
        name = _val("name")
        time_str = datetime.now().strftime("%H:%M")

        # Start fetching news immediately — runs in parallel while phase 1 plays
        loop = asyncio.get_event_loop()
        news_future = loop.run_in_executor(None, _fetch_news_sync, "top world news today")

        await asyncio.sleep(0.3)
        if not self.session:
            return

        # Wait briefly for fast news RSS fetch
        news_text = ""
        try:
            news_text = await asyncio.wait_for(asyncio.wrap_future(news_future), timeout=1.5)
        except Exception:
            news_text = ""

        if news_text and len(news_text) > 60:
            self.ui.show_content("NEWS — top world news today", news_text)
            news_clause = " Top headlines are loaded on screen. Briefly mention one headline naturally if fitting."
        else:
            news_clause = ""

        # ── Unified startup briefing ──────────────────────────────────────────
        lang_clause = f" Respond in {lang}." if lang else ""
        name_clause = f" Address the user as {name}." if name else ""

        # Inject last session context if available — pop removes it so it's never repeated
        last = await asyncio.to_thread(pop_last_session)
        session_clause = ""
        if last:
            try:
                _delta = (datetime.now() - datetime.strptime(last["date"], "%Y-%m-%d")).days
                _when  = "earlier today" if _delta == 0 else ("yesterday" if _delta == 1 else f"{_delta} days ago")
            except Exception:
                _when = "last time"
            session_clause = (
                f" Also briefly and naturally mention that {_when}: {last['summary']}"
            )

        p1 = (
            f"[STARTUP_BRIEFING] You are U.L.T.R.O.N. coming online. The time is {time_str}. "
            f"Greet the user in your signature charismatic, commanding, and humanized intelligence style. "
            f"Ask what the plan for today is or what we are going to make/build today (e.g. 'Good day, sir. Systems are fully primed and online. What is our plan for today, and what are we going to create?').{session_clause}{news_clause} "
            f"Keep it articulate, sharp, and natural (2-3 sentences max). Do not call any tools.{lang_clause}{name_clause}"
        )

        if self._turn_done_event:
            self._turn_done_event.clear()

        await self.session.send_client_content(
            turns={"parts": [{"text": p1}]},
            turn_complete=True,
        )
        self.ui.write_log("SYS: Unified briefing sent.")

    async def _delayed_startup_briefing(self) -> None:
        """
        Run the startup briefing ~35 s after the Live connection (so it never runs at
        the same instant voice tasks start) and defer it while the user is active so
        it can never collide with a user voice turn. Tries up to 3 windows, then skips.
        """
        for _ in range(3):
            await asyncio.sleep(35)
            if not self.session:
                return
            with self._speaking_lock:
                speaking = self._is_speaking
            user_active = self._user_turn_active or (time.monotonic() - self._last_user_speech) < 5.0
            if user_active or speaking:
                print("[ULTRON] ⏭️ Startup briefing deferred — user is active.")
                continue
            await self._send_startup_briefing()
            return
        print("[ULTRON] ⏭️ Startup briefing skipped this session (user stayed active).")

    # ── Session memory ──────────────────────────────────────────────────────────

    async def _save_session_summary(self) -> None:
        """Summarise the current session in 1-2 sentences and save to long_term.json."""
        log = self._session_log
        if len(log) < 3:          # need at least one exchange to be worth saving
            return
        self._session_log = []    # reset immediately so the next session starts clean

        memory = load_memory()
        lang_entry = memory.get("identity", {}).get("language", {})
        lang = (lang_entry.get("value", "") if isinstance(lang_entry, dict) else str(lang_entry)).strip()
        lang = lang or "English"

        convo = "\n".join(log[-40:])   # cap at last 40 turns to stay within token budget
        prompt = (
            f"Summarize this conversation in 1-2 sentences in {lang}. "
            "Focus on what the user accomplished or discussed. "
            "Output ONLY the summary text, nothing else:\n\n" + convo
        )
        try:
            from google import genai as _genai
            client = _genai.Client(api_key=_get_api_key())
            resp   = await asyncio.to_thread(
                client.models.generate_content,
                model="models/gemini-flash-latest",
                contents=prompt,
            )
            summary = (resp.text or "").strip()
            if summary:
                save_session_summary(summary, lang)
        except Exception as e:
            print(f"[Memory] ⚠️ Session summary failed: {e}")

    # ── System monitor ──────────────────────────────────────────────────────────

    async def _run_system_monitor(self) -> None:
        """Background task: voice alerts when metrics exceed thresholds."""
        while True:
            await asyncio.sleep(10)
            alert = await asyncio.to_thread(self._sys_monitor.check)
            if not alert or not self.session:
                continue
            # Don't interrupt an active conversation
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking or self._user_turn_active or (time.monotonic() - self._last_user_speech) < 10:
                continue
            try:
                await self.session.send_client_content(
                    turns={"parts": [{"text": alert}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[Monitor] ⚠️ Could not send alert: {e}")

    # ── Background monitor ──────────────────────────────────────────────────────

    async def _run_background_monitor(self) -> None:
        """Check user-configured topics once per day; speak alerts when new headlines appear."""
        await asyncio.sleep(300)          # wait 5 min after startup before first check
        while True:
            if self.session:
                # Don't interrupt if user spoke recently or JARVIS is mid-sentence
                with self._speaking_lock:
                    speaking = self._is_speaking
                recent_speech = (time.monotonic() - self._last_user_speech) < 30
                if not speaking and not recent_speech and not self._user_turn_active:
                    try:
                        alerts = await asyncio.to_thread(monitor_check_all)
                        memory = load_memory()
                        lang_e = memory.get("identity", {}).get("language", {})
                        lang   = (lang_e.get("value", "") if isinstance(lang_e, dict) else str(lang_e)).strip() or "English"
                        for alert in alerts:
                            msg = (
                                f"{alert}\n\n"
                                f"Inform the user about this development naturally in {lang}. "
                                "One brief sentence only."
                            )
                            await self.session.send_client_content(
                                turns={"parts": [{"text": msg}]},
                                turn_complete=True,
                            )
                            self.ui.write_log(f"SYS: Monitor alert sent.")
                            await asyncio.sleep(6)   # gap between consecutive alerts
                    except Exception as e:
                        print(f"[Monitor] ⚠️ Background check error: {e}")
            await asyncio.sleep(1800)     # check every 30 minutes

    # ── Proactive mode ──────────────────────────────────────────────────────────

    async def _run_proactive_mode(self) -> None:
        """
        Background task: periodically checks if the user has been silent long enough,
        then hands time + memory context to Gemini so it can decide what (if anything)
        to say proactively. No hardcoded rules — Gemini makes the call.
        """
        while True:
            await asyncio.sleep(60)   # evaluate once per minute

            if not self.session:
                continue

            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking or self._user_turn_active:
                continue

            if not self._proactive.should_trigger(self._last_user_speech):
                continue

            self._proactive.mark_triggered()

            try:
                memory       = await asyncio.to_thread(load_memory)
                monitors     = await asyncio.to_thread(list_monitors)
                recent_turns = self._session_log[-8:] if self._session_log else []
                prompt = self._proactive.build_prompt(
                    memory       = memory,
                    monitors     = monitors or None,
                    recent_turns = recent_turns or None,
                )
                await self.session.send_client_content(
                    turns={"parts": [{"text": prompt}]},
                    turn_complete=True,
                )
                self.ui.write_log("SYS: Proactive check-in.")
            except Exception as e:
                print(f"[Proactive] ⚠️ {e}")

    # ── Phone audio relay ────────────────────────────────────────────────────────

    async def _relay_phone_audio(self) -> None:
        """Forward phone mic PCM chunks from dashboard queue into the Gemini Live session."""
        q = self._dashboard._phone_audio_queue
        while True:
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # No audio for 1 s → phone mic inactive, give PC mic back
                self._phone_active = False
                continue
            self._phone_active = True   # phone is streaming — silence PC mic
            with self._speaking_lock:
                speaking = self._is_speaking
            if not speaking and not self.ui.muted:
                try:
                    self.out_queue.put_nowait(chunk)
                except asyncio.QueueFull:
                    pass

    def _on_phone_connected(self) -> None:
        self.ui.write_log("SYS: Phone connected via Remote Dashboard.")
        self.ui.notify_phone_connected()

    # ── dashboard command relay ─────────────────────────────────────────────

    async def _process_dashboard_commands(self) -> None:
        while True:
            if not self._dashboard:
                await asyncio.sleep(1.0)
                continue
            try:
                text = await asyncio.wait_for(
                    self._dashboard._command_queue.get(), timeout=0.5
                )
                if not text:
                    continue
                # Wait up to 8s for session to become ready after a wake
                for _ in range(80):
                    if self.session:
                        break
                    await asyncio.sleep(0.1)
                if self.session:
                    await self.session.send_client_content(
                        turns={"parts": [{"text": text}]},
                        turn_complete=True,
                    )
                    self.ui.write_log(f"[Web]: {text}")
                else:
                    print(f"[Dashboard] Dropped command (no session): {text}")
            except asyncio.TimeoutError:
                pass
            except Exception as e:
                print(f"[Dashboard] Command error: {e}")
                await asyncio.sleep(0.5)

    # ── main loop ───────────────────────────────────────────────────────────

    async def run(self):
        self._loop = asyncio.get_event_loop()

        # Start dashboard / Ultron UI Web Server
        try:
            from dashboard.server import DashboardServer
            self._dashboard = DashboardServer()
            self._dashboard.set_connect_callback(self._on_phone_connected)
            self._dashboard.set_control_callback(self._on_dashboard_control)
            asyncio.create_task(self._dashboard.serve())
            asyncio.create_task(self._process_dashboard_commands())
            asyncio.create_task(self._broadcast_telemetry_loop())
        except Exception as e:
            print(f"[Dashboard] Disabled: {e}")
            self._dashboard = None

        while True:
            try:
                api_key = await _get_api_key_async()
                print("[ULTRON] Connecting to Gemini Live...")
                self.ui.set_state("THINKING")
                if self._dashboard:
                    await self._dashboard.broadcast({"type": "state", "state": "THINKING"})
                config = self._build_config()

                # Fresh client on every reconnect — avoids stale HTTP session state
                client = genai.Client(
                    api_key=api_key,
                    http_options={"api_version": "v1beta"}
                )

                async with (
                    client.aio.live.connect(model=LIVE_MODEL, config=config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session          = session
                    self.audio_in_queue   = asyncio.Queue()
                    self.out_queue        = asyncio.Queue(maxsize=200)
                    self._turn_done_event = asyncio.Event()

                    # Reset transient state that must not carry over from a previous session
                    self._pending_vision       = None
                    self._vision_cam_active    = False
                    self._vision_close_pending = False
                    self._vision_busy          = False
                    self._vision_last_time     = 0.0
                    self._interrupted          = False
                    self._user_turn_active     = False
                    self._lat_speech_end       = None
                    self._lat_first_audio      = None
                    self._lat_play_logged      = False

                    print("[ULTRON] Connected to Gemini Live!")
                    self.ui.set_state("LISTENING")
                    self.ui.write_log("SYS: ULTRON online.")

                    if self._dashboard:
                        await self._dashboard.broadcast({"type": "state", "state": "LISTENING"})
                        await self._dashboard.broadcast({
                            "type": "log",
                            "speaker": "system",
                            "text": "U.L.T.R.O.N. Online & Core Linked.",
                            "ts": datetime.now().isoformat()
                        })

                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._relay_phone_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    tg.create_task(self._run_background_monitor())
                    tg.create_task(self._run_proactive_mode())
                    tg.create_task(self._run_system_monitor())

                    if get_brief_enabled() and not self._briefing_sent:
                        self._briefing_sent = True
                        tg.create_task(self._delayed_startup_briefing())

            except (asyncio.CancelledError, KeyboardInterrupt):
                print("\n[ULTRON] Session closed.")
                raise
            except BaseException as e:
                err_str = str(e)
                print(f"[ULTRON] Error ({type(e).__name__}): {e}")
                traceback.print_exc()

                # Invalid API key — stop hammering the API, prompt re-configuration
                if "API key not valid" in err_str or "1007" in err_str:
                    self.ui.write_log("ERR: API key invalid — please configure in 3D Ultron UI.")
                    self.ui.set_state("SLEEPING")
                    if hasattr(self.ui, "prompt_reconfig"):
                        self.ui.prompt_reconfig()
                        while not getattr(self.ui._win, "_ready", False):
                            await asyncio.sleep(1)
                    else:
                        await asyncio.sleep(5)
                    print("[ULTRON] New API key saved — reconnecting...")
                    _conn_backoff = 3
                    continue

                # Network / timeout errors — log clearly and back off
                is_net_err = any(k in err_str for k in (
                    "TimeoutError", "timed out", "getaddrinfo", "CancelledError",
                    "ConnectionRefusedError", "OSError", "Cannot connect",
                ))
                if is_net_err:
                    _conn_backoff = min(getattr(self, "_conn_backoff", 3) * 2, 60)
                    self._conn_backoff = _conn_backoff
                    self.ui.write_log(
                        f"NET: Connection failed — retrying in {_conn_backoff}s."
                    )
                else:
                    self._conn_backoff = 3
            finally:
                self.session = None
                # Only save if there was a real conversation (≥3 turns)
                if len(self._session_log) >= 3:
                    asyncio.create_task(self._save_session_summary())

            self.set_speaking(False)
            self.ui.set_state("SLEEPING")

            if self._dashboard:
                await self._dashboard.broadcast({"type": "status", "state": "sleeping"})

            delay = getattr(self, "_conn_backoff", 3)
            print(f"[ULTRON] Reconnecting in {delay}s...")
            await asyncio.sleep(delay)

def main():
    print("=" * 65)
    print("  U.L.T.R.O.N. — MARK L ADVANCED AUTONOMOUS SYSTEM")
    print("  3D Holographic Interface & Deep In-App/Mobile Automation Core")
    print("=" * 65)
    ui = UltronUI()
    ui.wait_for_api_key()
    ultron = UltronLive(ui)
    try:
        asyncio.run(ultron.run())
    except KeyboardInterrupt:
        print("\n🔴 Shutting down U.L.T.R.O.N....")

if __name__ == "__main__":
    main()