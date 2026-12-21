"""
pair_phone_qr.py — 1-Click Android Wireless Debugging QR Code Generator & Listener for U.L.T.R.O.N.
"""
import io
import os
import random
import subprocess
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE_DIR = Path(__file__).resolve().parent
SCRATCH_DIR = BASE_DIR / "scratch"
SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
QR_IMAGE_PATH = SCRATCH_DIR / "adb_pairing_qr.png"


def generate_and_show_qr(service_name: str = "ULTRON-ADB", password: str = ""):
    if not password:
        password = str(random.randint(100000, 999999))

    payload = f"WIFI:T:ADB;S:{service_name};P:{password};;"

    try:
        import qrcode
        img = qrcode.make(payload)
        img.save(str(QR_IMAGE_PATH))
    except ImportError:
        print("[ERROR] 'qrcode' package is required. Run: pip install qrcode[pil]")
        return

    print("=" * 66)
    print("  📱 U.L.T.R.O.N. — ANDROID WIRELESS DEBUGGING QR CODE")
    print("=" * 66)
    print(f"\n  • Pairing Code / Password : {password}")
    print(f"  • Service Name            : {service_name}")
    print(f"  • QR Code Image File      : {QR_IMAGE_PATH}\n")
    print("------------------------------------------------------------------")
    print("  👉 ON YOUR ANDROID PHONE:")
    print("  1. Open 'Settings' -> 'Developer Options' -> 'Wireless debugging'.")
    print("  2. Turn 'Wireless debugging' ON.")
    print("  3. Tap 'Pair device with QR code'.")
    print("  4. Point your phone's camera at the QR code window on your screen.")
    print("------------------------------------------------------------------\n")

    # Open image on screen
    if sys.platform == "win32":
        try:
            os.startfile(str(QR_IMAGE_PATH))
            print("  ✨ QR Code image popped up on your screen!")
        except Exception:
            subprocess.Popen(["cmd.exe", "/c", "start", "", str(QR_IMAGE_PATH)])

    # Print ASCII QR code in console if supported
    try:
        import qrcode
        qr = qrcode.QRCode()
        qr.add_data(payload)
        f = io.StringIO()
        qr.print_ascii(out=f, invert=True)
        print(f.getvalue())
    except Exception:
        pass


if __name__ == "__main__":
    generate_and_show_qr()
