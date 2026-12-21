"""
launch_ultron.py — Supreme Single-Command Master Launcher for U.L.T.R.O.N. Autonomous System.

Launches:
  1. Next.js 3D Holographic Interface (port 3000/3001)
  2. Python Neural AI Core & Native Live Dashboard (port 8000)
  3. Dedicated Desktop Window & Auto-fallback Browser Interface
"""
import os
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
UI_DIR = BASE_DIR / "Ultron UI"


def _find_npm_binary() -> str | None:
    """Locate npm.cmd/npm binary across PATH and standard installation locations."""
    candidates = [
        # Direct hardcoded paths (most reliable on Windows regardless of execution policy)
        r"C:\Program Files\nodejs\npm.cmd",
        r"C:\Program Files (x86)\nodejs\npm.cmd",
        os.path.expandvars(r"%APPDATA%\npm\npm.cmd"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\nodejs\npm.cmd"),
        # shutil.which fallbacks (may fail under PowerShell ExecutionPolicy)
        shutil.which("npm.cmd"),
        shutil.which("npm"),
    ]
    for c in candidates:
        if c and Path(c).exists():
            return str(c)
    # Last resort: probe via cmd.exe
    try:
        result = subprocess.run(
            ["cmd.exe", "/c", "where", "npm.cmd"],
            capture_output=True, text=True, timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        )
        if result.returncode == 0:
            found = result.stdout.strip().splitlines()[0].strip()
            if found and Path(found).exists():
                return found
    except Exception:
        pass
    return None


def _is_port_open(port: int) -> bool:
    """Check if a specific port is currently accepting TCP connections."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except (socket.error, ConnectionRefusedError, OSError):
        return False


def _wait_for_any_port(ports: list[int] = [3000, 3001, 8000], timeout: float = 25.0) -> int | None:
    """Poll localhost until any of the ports is open and accepting TCP connections."""
    start = time.time()
    print("[ULTRON] ⏳ Verifying interface connection on localhost...", end="", flush=True)
    while time.time() - start < timeout:
        for port in ports:
            if _is_port_open(port):
                print(f" Ready! (Port {port})")
                return port
        time.sleep(0.5)
        print(".", end="", flush=True)
    print(" Standby.")
    return None


def _launch_desktop_window(url: str):
    """Launch the Ultron UI in dedicated App Window Mode with browser fallback."""
    launched = False
    if sys.platform == "win32":
        edge_paths = [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ]
        chrome_paths = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ]

        app_binary = None
        for p in edge_paths + chrome_paths:
            if Path(p).exists():
                app_binary = p
                break

        if app_binary:
            try:
                subprocess.Popen([
                    app_binary,
                    f"--app={url}",
                    "--window-size=1380,880",
                    "--window-position=100,50",
                    "--title=ULTRON Mark L",
                ])
                print(f"[ULTRON] Launched Dedicated App Window via {Path(app_binary).name} -> {url}")
                launched = True
            except Exception as e:
                print(f"[ULTRON] App mode notice: {e}")

    if not launched:
        try:
            webbrowser.open(url)
            print(f"[ULTRON] Opened default browser -> {url}")
        except Exception:
            pass


def _cleanup_stale_ports():
    """Ensure ports 3000, 3001, 8000 and stale node instances are clean before starting."""
    if sys.platform == "win32":
        try:
            # Force kill any process holding ports 3000, 3001, 8000
            ps_cmd = (
                "Stop-Process -Name node -Force -ErrorAction SilentlyContinue; "
                "Get-NetTCPConnection -LocalPort 3000, 3001, 8000 -ErrorAction SilentlyContinue | "
                "ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
            )
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            # Remove stale lock files in .next if present
            dev_lock = UI_DIR / ".next" / "dev"
            if dev_lock.exists():
                shutil.rmtree(str(dev_lock), ignore_errors=True)
        except Exception:
            pass


def _start_fallback_hud_server(port: int = 3000) -> subprocess.Popen | None:
    """Start a lightweight built-in Python web server serving the 3D Ultron Dashboard."""
    try:
        static_dir = BASE_DIR / "dashboard" / "static"
        cmd = [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"]
        proc = subprocess.Popen(
            cmd,
            cwd=str(static_dir),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        )
        return proc
    except Exception:
        return None



def _create_kill_on_close_job_object():
    """Create Windows Job Object that automatically terminates all child processes when launcher exits."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        job = ctypes.windll.kernel32.CreateJobObjectW(None, None)
        if not job:
            return None

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryLimit", ctypes.c_size_t),
                ("PeakJobMemoryLimit", ctypes.c_size_t),
            ]

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE

        ctypes.windll.kernel32.SetInformationJobObject(
            job,
            9,  # JobObjectExtendedLimitInformation
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        current_proc = ctypes.windll.kernel32.GetCurrentProcess()
        ctypes.windll.kernel32.AssignProcessToJobObject(job, current_proc)
        return job
    except Exception:
        return None


def main():
    print("=" * 68)
    print("  INITIALIZING U.L.T.R.O.N. MARK L AUTONOMOUS SYSTEM")
    print("  3D Holographic Orb Interface + Neural AI Core")
    print("=" * 68)

    # Enable OS-level auto-termination of all child processes on window close
    _job = _create_kill_on_close_job_object()

    _cleanup_stale_ports()
    time.sleep(0.5)

    is_win = sys.platform == "win32"
    cnw = {"creationflags": subprocess.CREATE_NO_WINDOW} if is_win else {}

    ui_proc = None
    py_proc = None
    npm_bin = _find_npm_binary()

    def _emergency_shutdown(*args):
        print("\n[ULTRON] Performing instant clean shutdown...")
        try:
            if py_proc:
                if is_win:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(py_proc.pid)], capture_output=True)
                else:
                    py_proc.kill()
            if ui_proc:
                if is_win:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(ui_proc.pid)], capture_output=True)
                else:
                    ui_proc.kill()
        except Exception:
            pass
        _cleanup_stale_ports()
        sys.exit(0)

    import atexit
    import signal
    atexit.register(_emergency_shutdown)
    try:
        signal.signal(signal.SIGINT, _emergency_shutdown)
        signal.signal(signal.SIGTERM, _emergency_shutdown)
        if is_win:
            signal.signal(signal.SIGBREAK, _emergency_shutdown)
    except Exception:
        pass

    # 1. Start Next.js Ultron Orb UI (REQUIRED — this is the real UI)
    if npm_bin and UI_DIR.exists():
        print(f"\n[1/3] Starting U.L.T.R.O.N. Orb Interface (Next.js port 3000)...")
        print(f"      npm: {npm_bin}")

        # Auto-run npm install if node_modules is missing
        node_modules_dir = UI_DIR / "node_modules"
        if not node_modules_dir.exists():
            print("[ULTRON] Installing UI dependencies (one-time setup, ~30s)...")
            try:
                cmd = ["cmd.exe", "/c", npm_bin, "install"]
                subprocess.run(cmd, cwd=str(UI_DIR), timeout=300, check=False)
            except Exception as e:
                print(f"[ULTRON] npm install notice: {e}")

        try:
            run_cmd = ["cmd.exe", "/c", npm_bin, "run", "dev", "--", "-p", "3000"]
            ui_proc = subprocess.Popen(
                run_cmd,
                cwd=str(UI_DIR),
                **cnw,
            )
            print("[ULTRON] Next.js Orb UI starting...")
        except Exception as e:
            print(f"[ULTRON] Next.js launch error: {e}")
            ui_proc = None
    else:
        print("\n[1/3] ERROR: npm not found or 'Ultron UI' directory missing.")
        print(f"      npm path tried: {npm_bin}")
        print(f"      UI dir: {UI_DIR} (exists={UI_DIR.exists()})")
        print("      Please install Node.js from https://nodejs.org and restart.")
        sys.exit(1)

    # 2. Start Python Neural AI Core
    print("[2/3] Connecting U.L.T.R.O.N. Neural Core...")
    python_exe = sys.executable
    py_proc = subprocess.Popen(
        [python_exe, "main.py"],
        cwd=str(BASE_DIR),
    )

    # 3. Wait for Next.js to be ready then open App Window
    print("[3/3] Waiting for Orb UI to be ready on localhost:3000...")
    time.sleep(2.0)  # give Next.js a head-start before polling
    ready_port = _wait_for_any_port([3000, 3001], timeout=45.0)

    if not ready_port:
        print("[ULTRON] WARNING: UI not ready after 45s. Opening anyway...")
        ready_port = 3000

    target_url = f"http://localhost:{ready_port}"
    _launch_desktop_window(target_url)

    try:
        py_proc.wait()
    except KeyboardInterrupt:
        print("\nStopping U.L.T.R.O.N. services...")
    finally:
        _emergency_shutdown()


if __name__ == "__main__":
    main()
