#!/usr/bin/env python3
"""
AI Governor Setup Helper
========================
Pushes the plugin files to your Android device via ADB.

Usage:
    python setup.py [--device-dir PATH]
"""

import subprocess
import sys
import shutil
import argparse
from pathlib import Path

PLUGIN_FILES = ["plugin.json", "plugin.manifest", "ai_governor.lua", "icon.png"]

DEFAULT_DIRS = [
    "/sdcard/Android/data/info.flowersoft.theotown.theotown/files/plugins/ai_governor",
    "/sdcard/TheoTown/plugins/ai_governor",
    "/storage/emulated/0/Android/data/info.flowersoft.theotown.theotown/files/plugins/ai_governor",
]


def main():
    parser = argparse.ArgumentParser(
        description="Push AI Governor plugin to Android device"
    )
    parser.add_argument(
        "--device-dir",
        type=str,
        default=None,
        help="Plugin directory path on the Android device",
    )
    args = parser.parse_args()

    print("\n  AI Governor — Setup Helper\n")

    # Check ADB
    if shutil.which("adb") is None:
        print("  ERROR: 'adb' not found. Install it first:")
        print("    macOS:   brew install android-platform-tools")
        print("    Windows: Download from developer.android.com")
        sys.exit(1)

    # Check device
    result = subprocess.run(
        ["adb", "devices"], capture_output=True, text=True, timeout=10
    )
    lines = result.stdout.strip().split("\n")
    devices = [l for l in lines[1:] if l.strip() and "device" in l]
    if not devices:
        print("  ERROR: No device found. Connect your phone via USB")
        print("  and enable USB Debugging in Developer Options.")
        sys.exit(1)
    print(f"  Device: {devices[0].split()[0]}")

    # Check plugin files exist locally
    script_dir = Path(__file__).parent
    plugin_dir = script_dir.parent / "plugin"
    for f in PLUGIN_FILES:
        if not (plugin_dir / f).exists():
            print(f"  ERROR: Missing file: {f}")
            print(f"  Make sure {f} is in the {plugin_dir} directory.")
            sys.exit(1)

    # Determine target directory
    target_dir = args.device_dir
    if not target_dir:
        print("  Looking for TheoTown plugins directory...")
        for d in DEFAULT_DIRS:
            parent = "/".join(d.split("/")[:-1])
            result = subprocess.run(
                ["adb", "shell", f"[ -d {parent} ] && echo YES"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if "YES" in result.stdout:
                target_dir = d
                print(f"  Found: {parent}")
                break

        if not target_dir:
            target_dir = DEFAULT_DIRS[0]
            print(f"  Using default: {target_dir}")

    # Create directory on device
    print(f"  Creating: {target_dir}")
    subprocess.run(["adb", "shell", f"mkdir -p {target_dir}"], timeout=10)

    # Push files
    for f in PLUGIN_FILES:
        local = str(plugin_dir / f)
        remote = f"{target_dir}/{f}"
        print(f"  Pushing: {f}")
        result = subprocess.run(
            ["adb", "push", local, remote], capture_output=True, text=True, timeout=15
        )
        if result.returncode != 0:
            print(f"    FAILED: {result.stderr.strip()}")
        else:
            print(f"    OK")

    print()
    print("  Setup complete!")
    print("  Now restart TheoTown and the 'AI Governor' tool should appear.")
    print()
    print("  To start autonomous mode:")
    print("  1. Open a city in TheoTown")
    print("  2. Select AI Governor tool > Start Governor")
    print(f"  3. Run: uv run bridge/governor_bridge.py")
    print()


if __name__ == "__main__":
    main()
