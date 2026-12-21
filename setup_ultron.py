"""
setup_ultron.py — Supreme System Setup, Dependency Installer & Diagnostics for U.L.T.R.O.N. Mark L
"""
import importlib
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

REQUIRED_PACKAGES = [
    ("google.genai", "google-genai"),
    ("sounddevice", "sounddevice"),
    ("numpy", "numpy"),
    ("psutil", "psutil"),
    ("requests", "requests"),
    ("pyautogui", "pyautogui"),
    ("telethon", "telethon"),
    ("duckduckgo_search", "duckduckgo_search"),
]

OPTIONAL_PACKAGES = [
    ("youtube_transcript_api", "youtube-transcript-api"),
    ("yt_dlp", "yt-dlp"),
]


def print_banner():
    banner = """
====================================================================
  🚀 U.L.T.R.O.N. — MARK L AUTONOMOUS SYSTEM SETUP & DIAGNOSTICS
  🌌 3D Holographic AI Core & Multi-Device Automation Engine
====================================================================
"""
    print(banner)


def check_python_version():
    print("[1/6] 🐍 Checking Python Environment...")
    major, minor = sys.version_info.major, sys.version_info.minor
    if major < 3 or (major == 3 and minor < 10):
        print(f"  ❌ Python 3.10+ required. Found: {sys.version}")
        return False
    print(f"  ✅ Python {major}.{minor}.{sys.version_info.micro} ({platform.architecture()[0]}) OK.")
    return True


def install_and_verify_packages():
    print("\n[2/6] 📦 Verifying Core Python Packages...")
    missing = []
    for mod_name, pkg_name in REQUIRED_PACKAGES:
        try:
            importlib.import_module(mod_name)
            print(f"  ✅ {pkg_name} is installed.")
        except ImportError:
            print(f"  ⚠️ Missing {pkg_name}. Queued for installation.")
            missing.append(pkg_name)

    if missing:
        print(f"\n⚡ Installing missing packages: {', '.join(missing)}...")
        try:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "--upgrade"] + missing)
            print("  ✅ All required packages successfully installed.")
        except Exception as e:
            print(f"  ❌ Package installation failed: {e}")
            return False
    return True


def check_api_keys():
    print("\n[3/6] 🧠 Verifying Neural & LLM API Configurations...")
    cfg_file = BASE_DIR / "config" / "api_keys.json"
    if not cfg_file.exists():
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        default_cfg = {
            "gemini_api_key": "",
            "groq_api_key": "",
            "nvidia_api_key": "",
            "openrouter_api_key": "",
            "assistant_name": "ULTRON",
            "user_name": "Boss",
            "voice": "Fenrir",
            "morning_brief_enabled": True
        }
        with open(cfg_file, "w", encoding="utf-8") as f:
            json.dump(default_cfg, f, indent=2)
        print(f"  ⚠️ Created fresh template at {cfg_file}. Please populate your API keys.")
        return

    try:
        with open(cfg_file, "r", encoding="utf-8") as f:
            keys = json.load(f)
            has_gemini = bool(keys.get("gemini_api_key"))
            has_groq = bool(keys.get("groq_api_key"))
            has_nvidia = bool(keys.get("nvidia_api_key"))
            has_openrouter = bool(keys.get("openrouter_api_key"))

            print(f"  • Google Gemini: {'✅ Configured' if has_gemini else '⚠️ Not Set'}")
            print(f"  • Groq Cloud (Free 70B/R1): {'✅ Configured' if has_groq else '⚠️ Not Set'}")
            print(f"  • NVIDIA NIM (build.nvidia.com): {'✅ Configured' if has_nvidia else 'ℹ️ Optional'}")
            print(f"  • OpenRouter Free Tier: {'✅ Configured' if has_openrouter else 'ℹ️ Optional'}")
    except Exception as e:
        print(f"  ❌ Error reading API config: {e}")


def check_system_tools():
    print("\n[4/6] 🛠️ Verifying Windows Automation Subsystems...")
    # Winget check
    has_winget = shutil.which("winget") is not None
    print(f"  • Windows Package Manager (Winget): {'✅ Available' if has_winget else '❌ Not Found'}")

    # ADB check
    from actions.mobile_control import check_devices
    dev_status = check_devices()
    print(f"  • Android Debug Bridge (ADB): {dev_status.splitlines()[0] if dev_status else 'Ready'}")

    # Node.js check for UI
    has_node = shutil.which("node") is not None
    print(f"  • Node.js Engine (for 3D Hologram UI): {'✅ Available' if has_node else 'ℹ️ Node.js not detected'}")


def initialize_directories():
    print("\n[5/6] 📁 Initializing Workspace Directories...")
    dirs = [
        BASE_DIR / "config",
        BASE_DIR / "memory",
        BASE_DIR / "logs",
        BASE_DIR / "scratch",
    ]
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
    print("  ✅ Storage and memory structures verified.")


def run_quick_self_test():
    print("\n[6/6] 🧪 Running Autonomous Core Self-Test...")
    try:
        from core.llm_router import generate_text_resilient
        from actions.deal_hunter import find_lowest_price
        from actions.world_monitor import build_world_monitor_url
        from actions.email_manager import fetch_latest_email_otp
        from actions.telegram_control import telegram_control
        from actions.visual_agent import analyze_active_screen
        from actions.social_media import generate_social_post
        from actions.smart_home import execute_lighting_protocol
        from actions.language_manager import get_current_language
        from actions.camera_vision import test_camera_blob_zoom
        print("  ✅ Core Intelligence: Multi-Language Engine, Camera Blob Zoom, Visual Screen Agent, Social Media, Smart Home, Deal Hunter, World Monitor, Email OTP, and Telegram modules online.")
    except Exception as e:
        print(f"  ⚠️ Modular notice: {e}")

    print("""
====================================================================
  ✨ U.L.T.R.O.N. MARK L INITIALIZATION COMPLETE
  Launch the supreme system by executing:
  
    .\\start_ultron.bat
====================================================================
""")


def main():
    print_banner()
    if not check_python_version():
        return
    install_and_verify_packages()
    check_api_keys()
    check_system_tools()
    initialize_directories()
    run_quick_self_test()


if __name__ == "__main__":
    main()
