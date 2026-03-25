# AI Governor

AI Governor is an autonomous city manager for TheoTown, powered by Claude. It reads the live game state from an Android device, feeds it to Claude, and executes the AI's urban planning decisions back into the game — creating a full perception→reasoning→action loop.

## Directory Structure

- `bridge/`: Contains the Python bridge script (`governor_bridge.py`) that handles communication between the TheoTown plugin (via ADB) and Claude Code CLI.
- `plugin/`: Contains the TheoTown Lua plugin (`ai_governor.lua` and `ai_governor.json`) which runs inside the game, extracting state and executing actions.
- `scripts/`: Helper scripts, such as `setup.py` for pushing the plugin to your Android device.
- `docs/`: Product specification, roadmaps, and documentation.
- `tests/fixtures/`: Contains sample game states (like `state.json`) used for local testing.

## Prerequisites

- [uv](https://github.com/astral-sh/uv) (recommended for Python project management)
- [Python 3.13+](https://www.python.org/)
- [ADB (Android Debug Bridge)](https://developer.android.com/studio/command-line/adb)
- [Claude Code CLI](https://docs.anthropic.com/en/docs/agents-and-tools/claude-code/overview)

## Setup

1. Connect your Android device via USB and ensure USB Debugging is enabled.
2. Push the plugin to your device using the setup script:
   ```bash
   uv run scripts/setup.py
   ```
3. Open TheoTown on your device, load a city, and select the **AI Governor** tool, then tap **Start Governor**.

## Running the Governor

To start the autonomous bridge loop, run:
```bash
uv run bridge/governor_bridge.py
```

### Local Testing (Dry-Run)

You can test the prompt logic and AI decisions without connecting a phone by using the dry-run mode. This reads from the sample `tests/fixtures/state.json` file:
```bash
uv run bridge/governor_bridge.py --dry-run
```
