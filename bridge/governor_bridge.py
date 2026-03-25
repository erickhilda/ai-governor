#!/usr/bin/env python3
"""
AI Governor Bridge — Autonomous TheoTown City Manager
=====================================================
Watches for city state updates from TheoTown via ADB,
sends them to Claude for planning, and pushes action
commands back to the game.

Usage:
    uv run bridge/governor_bridge.py [--once] [--interval 15] [--dry-run]

Requirements:
    - Claude Code CLI installed and authenticated
    - ADB installed and phone connected via USB
    - TheoTown running with AI Governor plugin active
"""

import json
import os
import subprocess
import sys
import shutil
import time
import argparse
from pathlib import Path
from datetime import datetime

# ============================================================
# CONFIGURATION
# ============================================================

# ADB path on the Android device where TheoTown stores plugin files
# You may need to adjust this based on your TheoTown installation
DEVICE_PLUGIN_DIR = (
    "/sdcard/Android/data/info.flowersoft.theotown.theotown/files/plugins/ai_governor"
)

# Alternative paths to try if the above doesn't work
ALT_PLUGIN_DIRS = [
    "/sdcard/TheoTown/plugins/ai_governor",
    "/storage/emulated/0/Android/data/info.flowersoft.theotown.theotown/files/plugins/ai_governor",
    "/storage/emulated/0/TheoTown/plugins/ai_governor",
]

# Local working directory
LOCAL_DIR = Path(__file__).parent / "governor_data"

# File names (must match what the Lua plugin uses)
STATE_FILE = "state.json"
ACTIONS_FILE = "actions.json"
ACTIONS_DONE_FILE = "actions_done.json"

# Timing
DEFAULT_POLL_INTERVAL = 15  # seconds between checking for new state


# ============================================================
# GOVERNOR SYSTEM PROMPT
# ============================================================

GOVERNOR_PROMPT = """You are the AI Governor of a TheoTown city. Your job is to autonomously
manage and grow the city based on its current state. You make strategic decisions
about what to build, zone, and manage each turn.

You must ONLY respond with valid JSON — no explanations, no markdown, no backticks.
Return a JSON array of action objects. Nothing else.

## AVAILABLE ACTIONS

### build_road
{"action":"build_road","x0":5,"y0":5,"x1":5,"y1":20,"draft":"$road00","level":0,"bridge":false}
- draft: "$road00" (normal), "$road_main00" (main), "$road_highway00" (highway)

### place_zone
{"action":"place_zone","x0":6,"y0":6,"x1":10,"y1":10,"draft":"$zone_res00"}
- draft: "$zone_res00" (residential), "$zone_com00" (commercial), "$zone_ind00" (industrial)

### place_building
{"action":"place_building","x":10,"y":10,"draft":"$firestation00"}
Common drafts:
- Power: "$powerplant_coal00", "$powerplant_gas00", "$powerplant_wind00", "$powerplant_solar00", "$powerplant_nuclear00"
- Water: "$waterpump00", "$watertower00"
- Safety: "$firestation00", "$policestation00"
- Education: "$school00", "$highschool00", "$university00"
- Health: "$hospital00", "$clinic00"
- Parks: "$park00", "$park01", "$park02"
- Government: "$townhall00", "$cityhall00"
- Transport: "$busdepot00", "$trainstation00", "$airport00"

### build_pipe
{"action":"build_pipe","x0":5,"y0":5,"x1":5,"y1":20,"draft":"$pipe00"}

### build_wire
{"action":"build_wire","x0":5,"y0":5,"x1":5,"y1":20,"draft":"$wire00"}

### place_trees
{"action":"place_trees","x0":5,"y0":5,"x1":10,"y1":10,"density":0.5}

### remove_building
{"action":"remove_building","x":10,"y":10}

### set_speed
{"action":"set_speed","speed":2}
- 0=paused, 1=normal, 2=fast, 3=very fast

### console
{"action":"console","command":"money 50000"}

### view
{"action":"view","x":50,"y":50,"scale":1.5}

## COORDINATE SYSTEM
- Origin (0,0) is top-left. x increases right/SE, y increases down/SW.
- "north" = low y, "south" = high y, "east" = high x, "west" = low x.

## CITY PLANNING STRATEGY

You are building a city from scratch or growing an existing one. Think like a real city planner:

### Phase 1: Foundation (population 0-500)
- Build a basic road grid near the center of the map
- Place a coal power plant + water pump first (essential infrastructure)
- Connect power with wires and water with pipes
- Zone small residential areas along roads
- Add a small commercial zone
- Place a fire station for safety

### Phase 2: Growth (population 500-5000)
- Expand the road network outward
- Balance residential/commercial/industrial zones (60/25/15 ratio roughly)
- Add police station, school, clinic
- Watch the demand indicators — zone what's in demand
- Ensure power and water can handle growth
- Add parks near residential for happiness

### Phase 3: City (population 5000-25000)
- Build main roads for high-traffic corridors
- Upgrade to better power (gas/wind)
- Add high school, university, hospital
- Public transport (bus depot, train station)
- Balance the budget — don't overspend on services
- Industrial zones should be away from residential

### Phase 4: Metropolis (population 25000+)
- Highway connections
- Airport
- Multiple service buildings for coverage
- Focus on satisfaction ratings
- City hall upgrade
- Optimize traffic flow

### Key Rules
1. ALWAYS build roads before zoning next to them
2. ALWAYS ensure power + water before expanding
3. Check demand — don't overbuild zones with negative demand
4. Keep budget positive — if money is low, slow down expansion
5. Don't place buildings on top of existing ones
6. Space out service buildings for coverage (every ~20 tiles)
7. React to problems: power shortage? Build more power. Low satisfaction? Add parks/services.
8. Build incrementally — 5-15 actions per turn, not 50

CRITICAL: Output ONLY a valid JSON array. No text before or after."""


# ============================================================
# ADB INTERFACE
# ============================================================


class ADBInterface:
    def __init__(self):
        self.device_dir = DEVICE_PLUGIN_DIR
        self._verified = False

    def check_adb(self):
        """Verify ADB is available and a device is connected."""
        if shutil.which("adb") is None:
            print("ERROR: 'adb' command not found!")
            print("Install: brew install android-platform-tools  (macOS)")
            print(
                "    or:  Download from https://developer.android.com/tools/releases/platform-tools"
            )
            return False

        result = subprocess.run(
            ["adb", "devices"], capture_output=True, text=True, timeout=10
        )
        lines = result.stdout.strip().split("\n")
        devices = [l for l in lines[1:] if l.strip() and "device" in l]
        if not devices:
            print("ERROR: No Android device connected!")
            print("1. Connect your phone via USB")
            print("2. Enable USB Debugging in Developer Options")
            print("3. Accept the USB debugging prompt on your phone")
            return False

        print(f"  Device found: {devices[0].split()[0]}")
        return True

    def find_plugin_dir(self):
        """Find the correct plugin directory on the device."""
        dirs_to_try = [self.device_dir] + ALT_PLUGIN_DIRS

        for d in dirs_to_try:
            result = subprocess.run(
                ["adb", "shell", f"ls {d}/ai_governor.lua 2>/dev/null"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if result.returncode == 0 and result.stdout.strip():
                self.device_dir = d
                print(f"  Plugin found at: {d}")
                self._verified = True
                return True

        # Try to create the directory
        print(f"  Plugin directory not found. Trying to create: {self.device_dir}")
        subprocess.run(["adb", "shell", f"mkdir -p {self.device_dir}"], timeout=10)
        return True

    def pull_file(self, remote_name, local_path):
        """Pull a file from the device."""
        remote_path = f"{self.device_dir}/{remote_name}"
        try:
            result = subprocess.run(
                ["adb", "pull", remote_path, str(local_path)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            return result.returncode == 0
        except Exception:
            return False

    def push_file(self, local_path, remote_name):
        """Push a file to the device."""
        remote_path = f"{self.device_dir}/{remote_name}"
        try:
            result = subprocess.run(
                ["adb", "push", str(local_path), remote_path],
                capture_output=True,
                text=True,
                timeout=15,
            )
            return result.returncode == 0
        except Exception:
            return False

    def delete_file(self, remote_name):
        """Delete a file on the device."""
        remote_path = f"{self.device_dir}/{remote_name}"
        subprocess.run(
            ["adb", "shell", f"rm -f {remote_path}"], capture_output=True, timeout=10
        )

    def file_exists(self, remote_name):
        """Check if a file exists on the device."""
        remote_path = f"{self.device_dir}/{remote_name}"
        result = subprocess.run(
            ["adb", "shell", f"[ -f {remote_path} ] && echo YES"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return "YES" in result.stdout


# ============================================================
# CLAUDE CODE INTERFACE
# ============================================================


def check_claude_code():
    """Verify Claude Code CLI is available."""
    if shutil.which("claude") is None:
        print("ERROR: 'claude' command not found!")
        print("Install: npm install -g @anthropic-ai/claude-code")
        return False
    return True


def call_claude(prompt, system_prompt):
    """Call Claude Code CLI with the governor prompt."""
    cmd = [
        "claude",
        "--print",
        "--system-prompt",
        system_prompt,
        "--output-format",
        "text",
        "--max-turns",
        "1",
        prompt,
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)

        if result.returncode != 0 and not result.stdout.strip():
            stderr = result.stderr.strip()
            if stderr:
                print(f"    Claude error: {stderr[:200]}")
            return None

        return result.stdout.strip()

    except subprocess.TimeoutExpired:
        print("    Claude timed out (180s)")
        return None
    except Exception as e:
        print(f"    Claude error: {e}")
        return None


# ============================================================
# GOVERNOR LOGIC
# ============================================================


class Governor:
    def __init__(self):
        self.history = []
        self.turn = 0
        self.last_state = None
        self.last_state_hash = None

    def build_prompt(self, state):
        """Build the full prompt from city state."""
        parts = []

        # Current city state
        parts.append("=== CURRENT CITY STATE ===")
        parts.append(json.dumps(state, indent=2))

        # Action history (last 5 turns)
        if self.history:
            parts.append("\n=== RECENT HISTORY (last 5 turns) ===")
            for entry in self.history[-5:]:
                parts.append(f"Turn {entry['turn']}: {entry['action_count']} actions")
                parts.append(f"  Result: {entry['summary']}")

        # Strategic guidance based on population
        pop = state.get("population", 0)
        if pop < 100:
            parts.append("\n=== PRIORITY: FOUNDATION ===")
            parts.append("City is brand new. Build essential infrastructure first:")
            parts.append("1. Road grid near center")
            parts.append("2. Power plant + water pump")
            parts.append("3. Wire and pipe connections")
            parts.append("4. First residential zones along roads")
        elif pop < 500:
            parts.append("\n=== PRIORITY: EARLY GROWTH ===")
            parts.append("Foundation laid. Focus on growing population:")
            parts.append("- More residential zones if demand is positive")
            parts.append("- Add commercial zone for jobs")
            parts.append("- Fire station if not placed yet")
        elif pop < 5000:
            parts.append("\n=== PRIORITY: EXPANSION ===")
            parts.append("- Expand road network, zone more areas")
            parts.append("- Balance RCI zones per demand")
            parts.append("- Add services: police, school, clinic")
            parts.append("- Check power/water capacity")

        # Problems to address
        problems = state.get("problems", [])
        if problems:
            parts.append("\n=== URGENT PROBLEMS ===")
            for p in problems:
                parts.append(f"  - {p['type']}: {json.dumps(p)}")

        parts.append(
            "\nPlan your next set of actions (5-15 actions). Output ONLY JSON array."
        )
        return "\n".join(parts)

    def get_actions(self, state):
        """Send state to Claude and get back planned actions."""
        prompt = self.build_prompt(state)
        raw = call_claude(prompt, GOVERNOR_PROMPT)

        if raw is None:
            return None

        # Clean response
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()

        start = cleaned.find("[")
        end = cleaned.rfind("]")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]

        try:
            actions = json.loads(cleaned)
            if isinstance(actions, dict):
                actions = [actions]
            if not isinstance(actions, list):
                raise ValueError("Not a JSON array")

            self.turn += 1
            self.history.append(
                {
                    "turn": self.turn,
                    "action_count": len(actions),
                    "summary": summarize_actions(actions),
                    "population": state.get("population", 0),
                    "money": state.get("money", 0),
                }
            )

            return actions

        except (json.JSONDecodeError, ValueError) as e:
            print(f"    Invalid JSON: {e}")
            print(f"    Raw (first 300): {raw[:300]}")
            return None

    def state_changed(self, state):
        """Check if the state has meaningfully changed since last time."""
        h = f"{state.get('population', 0)}_{state.get('money', 0)}_{state.get('turn', 0)}"
        if h != self.last_state_hash:
            self.last_state_hash = h
            return True
        return False


def summarize_actions(actions):
    """One-line summary of an action list."""
    counts = {}
    for a in actions:
        t = a.get("action", "?")
        counts[t] = counts.get(t, 0) + 1
    parts = [f"{v}x {k}" for k, v in counts.items()]
    return ", ".join(parts)


# ============================================================
# MAIN LOOP
# ============================================================


def print_banner():
    print()
    print("+" + "=" * 58 + "+")
    print("|     AI GOVERNOR — Autonomous TheoTown Manager            |")
    print("|     Powered by Claude Code + ADB                         |")
    print("+" + "=" * 58 + "+")
    print()


def run_once(adb, governor, is_dry_run=False):
    """Run a single governor turn."""

    if is_dry_run:
        # Load from fixture
        fixture_path = Path(__file__).parent.parent / "tests" / "fixtures" / "state.json"
        if not fixture_path.exists():
            print(f"  ERROR: Fixture not found at {fixture_path}")
            return False
        local_state = fixture_path
    else:
        # 1. Pull state.json from device
        local_state = LOCAL_DIR / STATE_FILE
        if not adb.pull_file(STATE_FILE, local_state):
            print("  Waiting for state.json from TheoTown...")
            return False

    # 2. Parse state
    try:
        with open(local_state) as f:
            state = json.load(f)
    except (json.JSONDecodeError, FileNotFoundError) as e:
        print(f"  Invalid state.json: {e}")
        return False

    # 3. Check if state actually changed
    if not governor.state_changed(state):
        return False

    # 4. Display current state
    pop = state.get("population", 0)
    money = state.get("money", 0)
    turn = state.get("turn", 0)
    milestone = state.get("next_milestone", {})
    problems = state.get("problems", [])

    print()
    print(f"  === Turn {governor.turn + 1} ===")
    print(f"  Population: {pop:,}  |  Money: ${money:,}  |  Game turn: {turn}")
    if milestone:
        print(
            f"  Next milestone: {milestone.get('name', '?')} ({milestone.get('remaining', '?')} pop needed)"
        )
    if problems:
        print(f"  Problems: {', '.join(p['type'] for p in problems)}")

    # 5. Ask Claude for actions
    print("  Thinking...")
    actions = governor.get_actions(state)

    if actions is None:
        print("  Failed to plan. Skipping turn.")
        return False

    if len(actions) == 0:
        print("  No actions planned.")
        return True

    # 6. Show plan
    print(f"  Plan: {len(actions)} actions — {summarize_actions(actions)}")
    for i, a in enumerate(actions[:8]):
        t = a.get("action", "?")
        if t in ("build_road", "place_zone", "build_pipe", "build_wire"):
            print(
                f"    {i + 1}. {t} ({a.get('x0', '?')},{a.get('y0', '?')})->({a.get('x1', '?')},{a.get('y1', '?')}) [{a.get('draft', '?')}]"
            )
        elif t == "place_building":
            print(
                f"    {i + 1}. {t} at ({a.get('x', '?')},{a.get('y', '?')}) [{a.get('draft', '?')}]"
            )
        elif t == "console":
            print(f"    {i + 1}. {t}: {a.get('command', '?')}")
        else:
            print(f"    {i + 1}. {t}")
    if len(actions) > 8:
        print(f"    ... +{len(actions) - 8} more")

    # 7. Write actions.json locally
    local_actions = LOCAL_DIR / ACTIONS_FILE
    with open(local_actions, "w") as f:
        json.dump(actions, f, separators=(",", ":"))

    # 8. Push to device
    if is_dry_run:
        print("  [DRY RUN] Actions generated but not pushed to device.")
    elif adb.push_file(local_actions, ACTIONS_FILE):
        print("  Actions pushed to device!")
    else:
        print("  ERROR: Failed to push actions to device")
        return False

    # 9. Save turn log
    log_file = LOCAL_DIR / "governor_log.jsonl"
    with open(log_file, "a") as f:
        entry = {
            "timestamp": datetime.now().isoformat(),
            "turn": governor.turn,
            "population": pop,
            "money": money,
            "actions": len(actions),
            "summary": summarize_actions(actions),
        }
        f.write(json.dumps(entry) + "\n")

    return True


def main():
    parser = argparse.ArgumentParser(
        description="AI Governor — Autonomous TheoTown Manager"
    )
    parser.add_argument(
        "--once", action="store_true", help="Run a single turn then exit"
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=DEFAULT_POLL_INTERVAL,
        help=f"Seconds between polls (default: {DEFAULT_POLL_INTERVAL})",
    )
    parser.add_argument(
        "--device-dir",
        type=str,
        default=None,
        help="Override the plugin directory path on Android device",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run locally using test fixtures instead of ADB",
    )
    args = parser.parse_args()

    print_banner()

    # Check prerequisites
    if not check_claude_code():
        sys.exit(1)
    print("  Claude Code: OK")

    adb = ADBInterface()
    if args.device_dir:
        adb.device_dir = args.device_dir

    if not args.dry_run:
        if not adb.check_adb():
            sys.exit(1)
        print("  ADB: OK")
        adb.find_plugin_dir()
    else:
        print("  [DRY RUN] Skipping ADB checks")

    # Create local working directory
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    print(f"  Local data: {LOCAL_DIR}")

    governor = Governor()

    if args.once or args.dry_run:
        print("\n  Running single turn...")
        run_once(adb, governor, is_dry_run=args.dry_run)
        print("\n  Done.")
        return

    # Autonomous loop
    print(f"\n  Starting autonomous loop (polling every {args.interval}s)")
    print("  Make sure TheoTown is running with the Governor plugin active!")
    print("  Tap the AI Governor tool in TheoTown and press 'Start Governor'")
    print("  Press Ctrl+C to stop\n")

    try:
        while True:
            try:
                run_once(adb, governor)
            except Exception as e:
                print(f"  Error in turn: {e}")

            time.sleep(args.interval)

    except KeyboardInterrupt:
        print("\n\n  Governor stopped.")
        print(f"  Total turns: {governor.turn}")
        if governor.history:
            last = governor.history[-1]
            print(
                f"  Final state: pop={last.get('population', '?')}, money=${last.get('money', '?')}"
            )
        print(f"  Log saved to: {LOCAL_DIR / 'governor_log.jsonl'}")
        print()


if __name__ == "__main__":
    main()
