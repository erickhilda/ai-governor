# AI Governor — Product Spec & Milestone Plan

> **Status:** Pre-development (prototype exists, production build not started)
> **Scope:** Autonomous governor mode. Manual assistant mode planned for future.
> **Author:** \[You\]
> **Last updated:** March 2026

---

## 1. What Is This?

AI Governor is a system that lets Claude autonomously build and manage cities in TheoTown (Android). It reads the game state, decides what to build next, and executes actions — growing a city from empty land to a metropolis without human intervention.

**The pitch (portfolio framing):** "I built an AI agent that plays a city-builder game. It reads live game state from an Android device, feeds it to Claude, and executes the AI's urban planning decisions back into the game — a full perception→reasoning→action loop."

---

## 2. What Exists Today (Prototype Audit)

The prototype works end-to-end but has significant issues in every layer. Here's an honest assessment:

### Lua Plugin (`ai_governor.lua`) — Needs Major Rework

| What works                                  | What's broken or missing                                                                                            |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Basic state extraction (pop, money, demand) | Many API calls are wrapped in `if X then` guards that silently return 0 — no way to know if data is real or missing |
| 11 action executors                         | No validation before execution — actions silently fail and the AI never learns why                                  |
| Autonomous poll loop                        | Timing uses `os.clock()` which may not behave consistently across devices                                           |
| File I/O for state/actions                  | `getPluginDir()` is fragile — falls back to hardcoded paths that may not exist                                      |
| Tile scanning (every 4th tile)              | Approximation is very coarse; multiplying by 16x gives misleading numbers                                           |
| Milestone tracking                          | Hardcoded; not connected to any reward signal for the AI                                                            |
| Problem detection                           | Only checks power, water, budget — misses fire/crime/health coverage                                                |

### Python Bridge (`governor_bridge.py`)

The bridge is a Python script that manages the autonomous loop. It uses `uv` for dependency and environment management to ensure a consistent runtime.

| What works             | What's broken or missing                                                                 |
| ---------------------- | ---------------------------------------------------------------------------------------- |
| ADB push/pull cycle    | No retry logic — one failed pull and the turn is skipped silently                        |
| Claude Code CLI call   | 180s timeout but no handling of partial/malformed responses beyond basic JSON extraction |
| Turn history in prompt | Only last 5 turns, and only action counts — no outcome feedback                          |
| State change detection | Primitive hash of `pop_money_turn` — misses meaningful changes                           |
| Logging to JSONL       | Append-only, no rotation, no way to analyze                                              |

### AI Prompts — Need Better Tuning

| What works                                               | What's broken or missing                                        |
| -------------------------------------------------------- | --------------------------------------------------------------- |
| Basic phase strategy (foundation→growth→city→metropolis) | No awareness of what actually succeeded or failed last turn     |
| Coordinate system documented                             | AI frequently proposes overlapping or out-of-bounds coordinates |
| Building draft IDs listed                                | No cost information — AI can bankrupt the city                  |
| Action JSON schema                                       | AI sometimes generates 30+ actions when told to do 5-15         |

### ADB Workflow — Too Clunky

| What works                       | What's broken or missing                                  |
| -------------------------------- | --------------------------------------------------------- |
| USB device detection             | No wireless ADB support                                   |
| Multiple default directory paths | Auto-detection is fragile; often falls back to wrong path |
| `setup.py` pushes files          | No verification that files actually landed correctly      |

---

## 3. Product Goals

### Must Have (v1.0 release criteria)

1. **Reliable autonomous loop** — runs for 30+ turns without crashing or getting stuck
2. **Smart enough to reach 5,000 population** from an empty map consistently
3. **The AI knows what worked and what failed** — action results feed back into the next turn
4. **No silent failures** — every failed action is logged and reported to the AI
5. **Clean, maintainable code** — someone (future you) can read it 6 months later

### Should Have

6. Budget awareness — AI knows building costs and won't bankrupt the city
7. Basic spatial awareness — AI tracks what it built where to avoid overlaps
8. Wireless ADB support — no USB cable required
9. Graceful error recovery — retries, backoff, clear error messages

### Nice to Have (future)

10. Web dashboard for watching the AI work
11. Screenshot-based visual analysis
12. Manual assistant mode (reuse the action/prompt infrastructure)
13. Community-shareable strategy presets

---

## 4. Architecture Decisions

### Communication: Stick with ADB (file-based), add wireless

**Why not HTTP?** TheoTown's Lua sandbox doesn't support sockets or HTTP requests. The plugin can only do file I/O. So the communication _must_ be file-based on the phone side. ADB is the simplest way to read/write those files from a PC.

**Recommended approach:**

- Keep the file-based protocol (`state.json` → bridge → `actions.json`)
- Add wireless ADB as a first-class option (`adb tcpip 5555` + `adb connect <phone-ip>`)
- Add file verification (write → read back → compare hash) for reliability
- Consider a "heartbeat" file so both sides know the other is alive

### AI Backend: Claude Code CLI

**Why keep it:** Zero dependency setup (no API keys, no pip packages), leverages Claude Code's built-in auth and model management, sufficient for the turn-based use case where latency isn't critical.

**Constraints to design around:**

- Each call is a cold start (no conversation memory) — all context must go in the prompt
- ~5-30 second latency per call — fine for 15-second turn intervals
- 180s timeout for complex states — need to keep state payloads compact

### Plugin Architecture: Single-file Lua

Keep `ai_governor.lua` as a single file (TheoTown plugin convention). But internally, organize it into clear sections with better separation of concerns.

---

## 5. Technical Spec

### 5.1 State Export (Lua → JSON)

The plugin exports a `state.json` file each turn. This is the AI's only window into the game.

**Required fields:**

```
state.json
├── meta
│   ├── version           # plugin version
│   ├── turn              # current turn number
│   └── timestamp         # when state was captured
├── city
│   ├── name
│   ├── map_width, map_height
│   ├── population
│   ├── money
│   ├── income, expenses  # per-cycle budget
│   └── speed             # current game speed
├── demand
│   ├── residential       # -1.0 to 1.0
│   ├── commercial
│   └── industrial
├── satisfaction
│   ├── overall           # 0.0 to 1.0
│   ├── residential
│   ├── commercial
│   └── industrial
├── infrastructure
│   ├── power_supply, power_demand
│   ├── water_supply, water_demand
│   └── coverage          # fire, police, health (% of residential tiles covered)
├── map_summary
│   ├── road_count        # approximate tile counts
│   ├── zone_res_count, zone_com_count, zone_ind_count
│   ├── building_count
│   ├── empty_count
│   └── water_count
├── last_turn_results     # NEW: feedback from previous actions
│   ├── total, succeeded, failed
│   └── failures[]        # { action, reason, x, y }
├── milestones
│   ├── reached[]
│   └── next              # { name, target, remaining }
└── problems[]            # { type, details }
```

**Key change from prototype:** Add `last_turn_results` with per-action failure reasons. This is critical for the AI to learn and adapt.

### 5.2 Action Format (JSON → Lua)

Keep the existing action schema — it works. But add validation and cost tracking.

**Actions to support in v1.0:**

| Action            | Priority     | Notes                         |
| ----------------- | ------------ | ----------------------------- |
| `build_road`      | Must have    | Foundation of everything      |
| `place_zone`      | Must have    | RCI zoning                    |
| `place_building`  | Must have    | Services, infrastructure      |
| `build_pipe`      | Must have    | Water network                 |
| `build_wire`      | Must have    | Power network                 |
| `set_speed`       | Must have    | Let AI control pacing         |
| `console`         | Must have    | Money/XP cheats for testing   |
| `view`            | Should have  | Camera control                |
| `place_trees`     | Nice to have | Aesthetics                    |
| `remove_building` | Nice to have | Demolition                    |
| `disaster`        | Nice to have | Fun, not needed for core loop |

**Action result format (written to `actions_done.json`):**

```json
{
  "turn": 5,
  "results": [
    { "index": 0, "action": "build_road", "success": true },
    {
      "index": 1,
      "action": "place_building",
      "success": false,
      "reason": "cannot_place_here"
    },
    { "index": 2, "action": "place_zone", "success": true, "tiles_placed": 12 }
  ]
}
```

### 5.3 Prompt Architecture

The prompt sent to Claude each turn has three parts:

```
┌─────────────────────────────────┐
│  SYSTEM PROMPT (static)         │  ← Action schemas, coordinate rules,
│                                 │    planning strategy, output format
├─────────────────────────────────┤
│  CITY STATE (dynamic)           │  ← Current state.json contents
│                                 │    + last turn results
├─────────────────────────────────┤
│  TURN HISTORY (rolling)         │  ← Last 5 turns: what was planned,
│                                 │    what succeeded, what failed
└─────────────────────────────────┘
```

**Prompt budget:** Keep total prompt under ~4,000 tokens to stay fast. The state JSON should be compact (no pretty-printing in the prompt, strip unnecessary fields).

### 5.4 Bridge Loop

```
INIT:
  check claude code CLI
  check ADB + find device
  find plugin directory on device
  create local working directory

LOOP (every N seconds):
  1. Pull state.json from device
  2. Pull actions_done.json if exists (last turn feedback)
  3. Check if state meaningfully changed (smarter hash)
  4. If changed:
     a. Build prompt (system + state + history + feedback)
     b. Call Claude Code CLI
     c. Parse JSON response (with cleanup/retry)
     d. Write actions.json locally
     e. Push actions.json to device
     f. Log turn to history
  5. Sleep N seconds
```

**Error handling policy:**

- ADB pull fails → retry 2x with 2s delay, then skip turn
- Claude returns invalid JSON → retry once with "your last response was invalid JSON, try again"
- Claude times out → skip turn, log warning
- All actions fail → include prominent failure note in next prompt

---

## 6. Milestones

### Milestone 0: Project Setup & Scaffolding

> **Goal:** Clean slate. Set up the project structure, tooling, and a working dev environment.

- [x] Create proper project directory structure
- [x] Set up a way to test Lua code changes without pushing to phone every time (mock/dry-run mode)
- [x] Write a `state.json` fixture file (realistic sample state) for testing prompts offline
- [x] Establish a simple test workflow: edit → test locally → push to phone → verify
- [x] Clean up and separate the v1 assistant code from the v2 governor code

**Done when:** You can edit code and test prompt logic without touching the phone.

---

### Milestone 1: Reliable Lua Plugin

> **Goal:** The plugin correctly extracts state and executes actions, with proper error handling and no silent failures.

- [ ] Rewrite `getPluginDir()` with robust path resolution and clear error if it can't find the directory
- [ ] Validate every TheoTown API call — wrap in pcall, log which APIs are available vs missing
- [ ] Improve tile scanning: configurable step size, don't multiply up (report raw sample + step size, let bridge calculate)
- [ ] Add per-action validation before execution (check coordinates in bounds, check draft exists, check tile is buildable)
- [ ] Write detailed `actions_done.json` with per-action success/failure and reason strings
- [ ] Add service coverage detection (fire, police, health) to state export
- [ ] Add `last_turn_results` summary to state export
- [ ] Test with at least 3 different action sequences manually pasted

**Done when:** Paste a 10-action JSON manually, get back an accurate `actions_done.json` with correct success/fail reasons for each action.

---

### Milestone 2: Robust Python Bridge

> **Goal:** The bridge runs reliably for 30+ turns without crashing, handles all error cases, and provides clear logging.

- [ ] Add retry logic to all ADB operations (pull, push, exists) with configurable retry count
- [ ] Add wireless ADB support (`--wireless` flag or auto-detect)
- [ ] Smarter state-change detection (hash more fields, detect stuck states)
- [ ] Read and incorporate `actions_done.json` feedback into the next prompt
- [ ] Add structured logging (turn number, timestamp, action counts, success rate, duration)
- [ ] Add `--dry-run` mode that reads a local fixture state and prints what Claude would do (no phone needed)
- [ ] Add log rotation or max file size for `governor_log.jsonl`
- [ ] Handle graceful shutdown (Ctrl+C saves state summary)

**Done when:** Run `--dry-run` with a fixture state and get sensible actions. Run on a real device for 30 turns without the bridge crashing.

---

### Milestone 3: Prompt Engineering & AI Intelligence

> **Goal:** Claude consistently makes smart decisions — builds infrastructure before zoning, responds to demand, stays within budget, and doesn't repeat failed actions.

- [ ] Add building cost data to the system prompt (at least for common buildings)
- [ ] Add explicit "do not repeat these failed actions" section with last turn's failures
- [ ] Add a simple spatial tracking system: bridge maintains a list of (x, y, type) for everything built, includes summary in prompt
- [ ] Tune the action count: enforce 5-15 actions per turn in the prompt, add a note if Claude exceeded it last time
- [ ] Test each growth phase separately with crafted fixture states:
  - [ ] Empty map → foundation actions make sense
  - [ ] Pop 200, basic infra → growth actions make sense
  - [ ] Pop 3000, services exist → expansion actions make sense
  - [ ] Pop 15000, full services → metropolis actions make sense
- [ ] Iterate on the system prompt based on test results (expect 3-5 revision cycles)
- [ ] Measure success rate across 10 dry-run turns at each phase

**Done when:** Dry-run testing shows >80% action success rate and logical phase-appropriate decisions across all four phases.

---

### Milestone 4: End-to-End Autonomous Run

> **Goal:** The full system runs on a real device and grows a city from empty to 5,000+ population.

- [ ] Do a full integration test: plugin active on phone, bridge running on PC
- [ ] Fix any issues that only appear in real gameplay (timing, API quirks, coordinate edge cases)
- [ ] Run at least 3 complete attempts from empty map to 5,000 population
- [ ] Log and review every turn — identify patterns of failure
- [ ] Tune polling intervals for optimal play (game speed vs bridge speed)
- [ ] Record one successful run for portfolio (screen recording or log replay)

**Done when:** At least 1 out of 3 attempts reaches 5,000 population without manual intervention.

---

### Milestone 5: Polish & Portfolio

> **Goal:** Clean up for showcase. Code is readable, README is sharp, there's a demo you can show.

- [ ] Rewrite README with clear setup instructions, architecture diagram, and demo GIF/video link
- [ ] Add inline code comments explaining non-obvious decisions
- [ ] Clean up all TODO/hack comments
- [ ] Create a portfolio write-up: problem, approach, architecture, challenges, results
- [ ] Optional: add a simple web viewer that reads `governor_log.jsonl` and shows a turn-by-turn timeline

**Done when:** You could hand the repo to someone and they'd understand what it does, how it works, and be impressed.

---

## 7. Future Scope (Not in v1.0)

These are explicitly **out of scope** for now but tracked here for future planning:

| Feature                                     | Why deferred                                                                    |
| ------------------------------------------- | ------------------------------------------------------------------------------- |
| Manual assistant mode (`bridge.py` rewrite) | Governor mode shares 90% of the infrastructure; add later as a second interface |
| Screenshot-based visual analysis            | Requires ADB screencap + multimodal prompt; complex and slow                    |
| Multi-city management                       | Needs TheoTown region-level API access                                          |
| Web dashboard                               | Nice but not needed for core functionality or portfolio                         |
| Community strategy sharing                  | Only relevant if releasing publicly                                             |
| HTTP bridge alternative                     | File-based ADB works; HTTP blocked by Lua sandbox anyway                        |

---

## 8. Risk Register

| Risk                                          | Likelihood | Impact | Mitigation                                                                              |
| --------------------------------------------- | ---------- | ------ | --------------------------------------------------------------------------------------- |
| TheoTown Lua API is more limited than assumed | Medium     | High   | Test each API call early in Milestone 1; design fallbacks                               |
| Claude Code CLI changes/breaks                | Low        | High   | Pin to a known working version; keep the CLI interface thin                             |
| ADB is unreliable over wireless               | Medium     | Medium | Keep USB as fallback; add robust retry logic                                            |
| AI can't consistently grow a city to 5K       | Medium     | High   | Extensive prompt iteration in Milestone 3; consider phased goals (1K first)             |
| TheoTown updates break draft IDs              | Low        | Medium | Document which game version was tested; query available drafts at runtime if API allows |
| Prompt grows too large with state + history   | Low        | Medium | Keep state compact; summarize history aggressively; set a token budget                  |

---

## 9. Open Questions

These need answers during development — flag them as you go:

1. **Which TheoTown Lua APIs actually exist?** The prototype wraps many calls in `if X then` — need to test on a real device and catalog what's available.
2. **Can the plugin query available draft IDs at runtime?** If yes, the AI could get a dynamic catalog instead of a hardcoded list.
3. **What's the real file I/O performance on Android?** Writing state every 10 seconds might cause lag — need to measure.
4. **Is `os.clock()` reliable in TheoTown's Lua runtime?** Or should timing use a frame counter instead?
5. **How large can `state.json` get before Claude Code CLI slows down noticeably?** Need to establish a prompt token budget.

---

_This is a living document. Update it as decisions are made and milestones are completed. Always record any decisions as ADR to keep track of what key factor we choose our approach_
