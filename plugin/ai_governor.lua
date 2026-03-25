-- ============================================================
-- TheoTown AI Governor Plugin v2.0
-- Autonomous city management powered by Claude
--
-- AUTONOMOUS: Plugin extracts city state, writes state.json,
--             polls for actions.json, and executes automatically
-- ============================================================

local VERSION = "2.0.0"
local logMessages = {}
local MAX_LOG = 30

-- Governor state
local governorActive = false
local pollInterval = 5 -- seconds between polling for actions.json
local stateInterval = 10 -- seconds between writing state.json
local lastPollTime = 0
local lastStateTime = 0
local turnCount = 0
local totalActionsExecuted = 0

-- File paths (relative to plugin directory)
local PLUGIN_DIR = ""
local STATE_FILE = "state.json"
local ACTIONS_FILE = "actions.json"
local ACTIONS_DONE_FILE = "actions_done.json"

-- Milestone tracking
local milestones = {
	{ name = "Hamlet", population = 100, reached = false },
	{ name = "Village", population = 500, reached = false },
	{ name = "Town", population = 1000, reached = false },
	{ name = "Small City", population = 5000, reached = false },
	{ name = "City", population = 10000, reached = false },
	{ name = "Large City", population = 25000, reached = false },
	{ name = "Metropolis", population = 50000, reached = false },
	{ name = "Megalopolis", population = 100000, reached = false },
}

-- ============================================================
-- LOGGING
-- ============================================================
local function log(msg)
	local timestamp = os.date and os.date("%H:%M:%S") or "??:??:??"
	table.insert(logMessages, timestamp .. "  " .. tostring(msg))
	if #logMessages > MAX_LOG then
		table.remove(logMessages, 1)
	end
	Debug.info("[AI Governor] " .. tostring(msg))
end

-- ============================================================
-- CITY STATE EXTRACTION
-- Reads everything Claude needs to make decisions
-- ============================================================

local function getCityState()
	local state = {}

	-- Basic city info
	state.city_name = City.getName() or "unnamed"
	state.map_width = City.getWidth() or 128
	state.map_height = City.getHeight() or 128
	state.turn = turnCount

	-- Population & demographics
	state.population = City.getPopulation() or 0
	state.residential_population = City.getResidentialPopulation and City.getResidentialPopulation() or 0

	-- Finances
	state.money = City.getMoney() or 0
	state.income = City.getIncome and City.getIncome() or 0
	state.expenses = City.getExpenses and City.getExpenses() or 0

	-- Satisfaction ratings (0.0 to 1.0)
	state.satisfaction = {}
	if City.getSatisfaction then
		state.satisfaction.overall = City.getSatisfaction() or 0
	end
	if City.getResidentialSatisfaction then
		state.satisfaction.residential = City.getResidentialSatisfaction() or 0
	end
	if City.getCommercialSatisfaction then
		state.satisfaction.commercial = City.getCommercialSatisfaction() or 0
	end
	if City.getIndustrialSatisfaction then
		state.satisfaction.industrial = City.getIndustrialSatisfaction() or 0
	end

	-- Demand indicators (-1.0 to 1.0)
	state.demand = {}
	if City.getResidentialDemand then
		state.demand.residential = City.getResidentialDemand() or 0
	end
	if City.getCommercialDemand then
		state.demand.commercial = City.getCommercialDemand() or 0
	end
	if City.getIndustrialDemand then
		state.demand.industrial = City.getIndustrialDemand() or 0
	end

	-- City stats / level
	if City.getLevel then
		state.city_level = City.getLevel() or 1
	end
	if City.getXp then
		state.xp = City.getXp() or 0
	end

	-- Game speed
	state.speed = City.getSpeed and City.getSpeed() or 1

	-- Milestone status
	state.milestones = {}
	for _, m in ipairs(milestones) do
		table.insert(state.milestones, {
			name = m.name,
			target_population = m.population,
			reached = m.reached or (state.population >= m.population),
		})
	end

	-- Find next milestone
	state.next_milestone = nil
	for _, m in ipairs(milestones) do
		if state.population < m.population then
			state.next_milestone = {
				name = m.name,
				target_population = m.population,
				remaining = m.population - state.population,
			}
			break
		end
	end

	-- Scan for service coverage issues
	state.problems = {}

	-- Check power/water supply
	if City.getPowerSupply and City.getPowerDemand then
		local supply = City.getPowerSupply() or 0
		local demand = City.getPowerDemand() or 0
		if demand > 0 and supply < demand then
			table.insert(state.problems, {
				type = "power_shortage",
				supply = supply,
				demand = demand,
				deficit = demand - supply,
			})
		end
	end

	if City.getWaterSupply and City.getWaterDemand then
		local supply = City.getWaterSupply() or 0
		local demand = City.getWaterDemand() or 0
		if demand > 0 and supply < demand then
			table.insert(state.problems, {
				type = "water_shortage",
				supply = supply,
				demand = demand,
				deficit = demand - supply,
			})
		end
	end

	-- Check if budget is negative
	if state.income and state.expenses then
		local net = state.income - state.expenses
		if net < 0 then
			table.insert(state.problems, {
				type = "budget_deficit",
				net_income = net,
			})
		end
	end

	-- Governor metadata
	state.governor = {
		version = VERSION,
		active = governorActive,
		total_actions_executed = totalActionsExecuted,
		turn_count = turnCount,
	}

	return state
end

-- ============================================================
-- TILE SCANNING
-- Provides a summary of what's built where (sampled, not exhaustive)
-- ============================================================

local function scanMapSummary()
	local summary = {
		road_tiles = 0,
		residential_tiles = 0,
		commercial_tiles = 0,
		industrial_tiles = 0,
		empty_tiles = 0,
		water_tiles = 0,
		building_count = 0,
		buildings = {},
	}

	local w = City.getWidth() or 128
	local h = City.getHeight() or 128

	-- Sample every 4th tile for performance
	local step = 4
	local sampled = 0

	for x = 0, w - 1, step do
		for y = 0, h - 1, step do
			sampled = sampled + 1

			if Tile.isWater and Tile.isWater(x, y) then
				summary.water_tiles = summary.water_tiles + 1
			elseif Tile.isBuilding and Tile.isBuilding(x, y) then
				summary.building_count = summary.building_count + 1
			elseif Tile.isRoad and Tile.isRoad(x, y) then
				summary.road_tiles = summary.road_tiles + 1
			elseif Tile.isZone then
				-- Check zone types
				local zoneType = Tile.getZoneType and Tile.getZoneType(x, y)
				if zoneType then
					if zoneType == Tile.ZONE_RESIDENTIAL then
						summary.residential_tiles = summary.residential_tiles + 1
					elseif zoneType == Tile.ZONE_COMMERCIAL then
						summary.commercial_tiles = summary.commercial_tiles + 1
					elseif zoneType == Tile.ZONE_INDUSTRIAL then
						summary.industrial_tiles = summary.industrial_tiles + 1
					end
				else
					summary.empty_tiles = summary.empty_tiles + 1
				end
			else
				summary.empty_tiles = summary.empty_tiles + 1
			end
		end
	end

	-- Scale up from sample
	local scale = step * step
	summary.road_tiles = summary.road_tiles * scale
	summary.residential_tiles = summary.residential_tiles * scale
	summary.commercial_tiles = summary.commercial_tiles * scale
	summary.industrial_tiles = summary.industrial_tiles * scale
	summary.empty_tiles = summary.empty_tiles * scale
	summary.water_tiles = summary.water_tiles * scale
	summary.building_count = summary.building_count * scale
	summary.approximate = true
	summary.sample_step = step

	return summary
end

-- ============================================================
-- FILE I/O
-- ============================================================

local function getPluginDir()
	if PLUGIN_DIR == "" then
		-- Try to determine plugin directory
		-- TheoTown plugins are typically in:
		-- /sdcard/Android/data/info.flowersoft.theotown.theotown/files/plugins/ai_governor/
		local info = script:getDraft()
		if info and info.path then
			PLUGIN_DIR = info.path:match("(.*/)") or ""
		end
		if PLUGIN_DIR == "" then
			PLUGIN_DIR = TheoTown.getStoragePath and (TheoTown.getStoragePath() .. "/plugins/ai_governor/")
				or "/sdcard/TheoTown/plugins/ai_governor/"
		end
	end
	return PLUGIN_DIR
end

local function writeFile(filename, content)
	local path = getPluginDir() .. filename
	log("Attempting write: " .. path)
	local f = io.open(path, "w")
	if f then
		f:write(content)
		f:close()
		return true
	else
		log("ERROR: Cannot write to " .. path)
		return false
	end
end

local function readFile(filename)
	local path = getPluginDir() .. filename
	local f = io.open(path, "r")
	if f then
		local content = f:read("*a")
		f:close()
		return content
	end
	return nil
end

local function deleteFile(filename)
	local path = getPluginDir() .. filename
	os.remove(path)
end

local function fileExists(filename)
	local path = getPluginDir() .. filename
	local f = io.open(path, "r")
	if f then
		f:close()
		return true
	end
	return false
end

-- ============================================================
-- STATE EXPORT
-- Writes city state as JSON for the bridge to pick up
-- ============================================================

local function exportState()
	local state = getCityState()
	state.map_summary = scanMapSummary()

	local json = Runtime.toJson(state)
	if json then
		local ok = writeFile(STATE_FILE, json)
		if ok then
			log("State exported (pop: " .. (state.population or 0) .. ", money: " .. (state.money or 0) .. ")")
		end
		return ok
	else
		log("ERROR: Failed to serialize state to JSON")
		return false
	end
end

-- ============================================================
-- ACTION IMPORT & EXECUTION
-- Reads actions.json written by the bridge, executes them
-- ============================================================

-- Reuse executors from v1.0
local executors = {}

executors.build_road = function(params)
	local draftId = params.draft or "$road00"
	local draft = Draft.getDraft(draftId)
	if not draft then
		log("ERROR: Road draft not found: " .. draftId)
		return false
	end
	local ok = Builder.buildRoad(
		draft,
		params.x0 or 0,
		params.y0 or 0,
		params.x1 or params.x0 or 0,
		params.y1 or params.y0 or 0,
		params.level or 0,
		params.bridge or false
	)
	if ok then
		log(
			"Road: ("
				.. (params.x0 or 0)
				.. ","
				.. (params.y0 or 0)
				.. ") -> ("
				.. (params.x1 or 0)
				.. ","
				.. (params.y1 or 0)
				.. ")"
		)
	end
	return ok
end

executors.place_zone = function(params)
	local draftId = params.draft or "$zone_res00"
	local draft = Draft.getDraft(draftId)
	if not draft then
		log("ERROR: Zone draft not found: " .. draftId)
		return false
	end
	local count = 0
	for x = (params.x0 or 0), (params.x1 or params.x0 or 0) do
		for y = (params.y0 or 0), (params.y1 or params.y0 or 0) do
			if Builder.canBuildZone(draft, x, y) then
				Builder.buildZone(draft, x, y)
				count = count + 1
			end
		end
	end
	log("Zones: " .. count .. " tiles of " .. draftId)
	return count > 0
end

executors.place_building = function(params)
	local draftId = params.draft
	if not draftId then
		log("ERROR: No draft for place_building")
		return false
	end
	local draft = Draft.getDraft(draftId)
	if not draft then
		log("ERROR: Building not found: " .. draftId)
		return false
	end
	local x, y = params.x or 0, params.y or 0
	if Builder.canBuildBuilding(draft, x, y) then
		Builder.buildBuilding(draft, x, y)
		log("Built: " .. draftId .. " at (" .. x .. "," .. y .. ")")
		return true
	else
		log("WARN: Cannot place " .. draftId .. " at (" .. x .. "," .. y .. ")")
		return false
	end
end

executors.build_pipe = function(params)
	local draft = Draft.getDraft(params.draft or "$pipe00")
	if not draft then
		log("ERROR: Pipe draft not found")
		return false
	end
	return Builder.buildPipe(draft, params.x0 or 0, params.y0 or 0, params.x1 or 0, params.y1 or 0)
end

executors.build_wire = function(params)
	local draft = Draft.getDraft(params.draft or "$wire00")
	if not draft then
		log("ERROR: Wire draft not found")
		return false
	end
	return Builder.buildWire(draft, params.x0 or 0, params.y0 or 0, params.x1 or 0, params.y1 or 0)
end

executors.place_trees = function(params)
	local count = 0
	for x = (params.x0 or 0), (params.x1 or 0) do
		for y = (params.y0 or 0), (params.y1 or 0) do
			if math.random() < (params.density or 0.3) then
				if Builder.buildTree(nil, x, y) then
					count = count + 1
				end
			end
		end
	end
	log("Trees: " .. count)
	return count > 0
end

executors.remove_building = function(params)
	local x, y = params.x or 0, params.y or 0
	if Tile.isBuilding(x, y) then
		Builder.remove(x, y)
		log("Removed at (" .. x .. "," .. y .. ")")
		return true
	end
	return false
end

executors.set_speed = function(params)
	City.setSpeed(params.speed or 1)
	log("Speed: " .. (params.speed or 1))
	return true
end

executors.disaster = function(params)
	local disasterMap = {
		fire = City.DISASTER_FIRE,
		riot = City.DISASTER_RIOT,
		meteor = City.DISASTER_METEOR,
		tornado = City.DISASTER_TORNADO,
		earthquake = City.DISASTER_EARTHQUAKE,
		ufo = City.DISASTER_UFO,
		disease = City.DISASTER_DISEASE,
	}
	local id = disasterMap[params.type or "fire"]
	if id then
		City.issueDisaster(id, params.x or 0, params.y or 0)
		log("Disaster: " .. (params.type or "fire"))
		return true
	end
	return false
end

executors.console = function(params)
	if params.command then
		TheoTown.execute(params.command, function(fb)
			log("Console: " .. tostring(fb))
		end)
		log("Command: " .. params.command)
		return true
	end
	return false
end

executors.view = function(params)
	City.setView(params.x or 0, params.y or 0, params.scale)
	log("View: (" .. (params.x or 0) .. "," .. (params.y or 0) .. ")")
	return true
end

-- Process an array of actions
local function processActions(actions)
	local success, failed = 0, 0
	for _, action in ipairs(actions) do
		local executor = executors[action.action]
		if executor then
			if executor(action) then
				success = success + 1
			else
				failed = failed + 1
			end
		else
			log("ERROR: Unknown action: " .. tostring(action.action))
			failed = failed + 1
		end
	end
	return success, failed
end

local function parseAndExecute(jsonStr)
	if not jsonStr or jsonStr == "" then
		log("ERROR: Empty input")
		return 0, 0
	end

	local ok, result = pcall(function()
		return Runtime.fromJson(jsonStr)
	end)
	if not ok or not result then
		log("ERROR: Invalid JSON - " .. tostring(result))
		return 0, 0
	end

	local actions
	if result.action then
		actions = { result }
	elseif #result > 0 then
		actions = result
	else
		log("ERROR: No actions found")
		return 0, 0
	end

	log("Executing " .. #actions .. " actions (turn " .. turnCount .. ")...")
	local success, failed = processActions(actions)
	totalActionsExecuted = totalActionsExecuted + success
	local msg = "Turn " .. turnCount .. ": " .. success .. " ok, " .. failed .. " failed"
	log(msg)
	Debug.toast("AI Governor: " .. msg)
	return success, failed
end

-- ============================================================
-- AUTONOMOUS POLLING LOOP
-- Called from script:update() when governor is active
-- ============================================================

local function pollForActions()
	if not fileExists(ACTIONS_FILE) then
		return
	end

	local content = readFile(ACTIONS_FILE)
	if not content or content == "" then
		return
	end

	-- Execute the actions
	turnCount = turnCount + 1
	local success, failed = parseAndExecute(content)

	-- Write result summary
	local result = {
		turn = turnCount,
		success = success,
		failed = failed,
		timestamp = os.date and os.date("%Y-%m-%d %H:%M:%S") or "unknown",
	}
	writeFile(ACTIONS_DONE_FILE, Runtime.toJson(result) or "{}")

	-- Delete actions.json so we don't re-execute
	deleteFile(ACTIONS_FILE)

	-- Immediately export fresh state for next turn
	exportState()
end

-- ============================================================
-- UI
-- ============================================================

local function showLogDialog()
	local text = "=== AI Governor Log ===\n"
	text = text .. "Status: " .. (governorActive and "AUTONOMOUS" or "MANUAL") .. "\n"
	text = text .. "Turns: " .. turnCount .. " | Actions: " .. totalActionsExecuted .. "\n"
	text = text .. "---\n"
	for _, msg in ipairs(logMessages) do
		text = text .. msg .. "\n"
	end
	if #logMessages == 0 then
		text = text .. "(no activity yet)"
	end

	GUI.createDialog({
		icon = Icon.INFO,
		title = "AI Governor Log",
		text = text,
		actions = { { name = "Close", onClick = function() end } },
	})
end

local function showStateDialog()
	local state = getCityState()
	local text = "=== City State Snapshot ===\n\n"
	text = text .. "City: " .. state.city_name .. "\n"
	text = text .. "Map: " .. state.map_width .. "x" .. state.map_height .. "\n"
	text = text .. "Population: " .. state.population .. "\n"
	text = text .. "Money: $" .. state.money .. "\n"

	if state.income and state.expenses then
		text = text .. "Income: $" .. state.income .. " / Expenses: $" .. state.expenses .. "\n"
	end

	text = text .. "\nSatisfaction:\n"
	for k, v in pairs(state.satisfaction) do
		text = text .. "  " .. k .. ": " .. math.floor(v * 100) .. "%\n"
	end

	text = text .. "\nDemand:\n"
	for k, v in pairs(state.demand) do
		text = text .. "  " .. k .. ": " .. math.floor(v * 100) .. "%\n"
	end

	if state.next_milestone then
		text = text .. "\nNext milestone: " .. state.next_milestone.name
		text = text .. " (" .. state.next_milestone.remaining .. " pop needed)\n"
	end

	if #state.problems > 0 then
		text = text .. "\nProblems:\n"
		for _, p in ipairs(state.problems) do
			text = text .. "  - " .. p.type .. "\n"
		end
	end

	GUI.createDialog({
		icon = Icon.ABOUT,
		title = "City State",
		text = text,
		actions = {
			{
				name = "Export state.json",
				onClick = function()
					if exportState() then
						Debug.toast("State exported to state.json")
					end
				end,
			},
			{ name = "Close", onClick = function() end },
		},
	})
end

local function toggleGovernor()
	governorActive = not governorActive
	if governorActive then
		log("Governor ACTIVATED - autonomous mode")
		Debug.toast("AI Governor: AUTONOMOUS MODE ON")
		-- Export initial state immediately
		exportState()
	else
		log("Governor DEACTIVATED - manual mode")
		Debug.toast("AI Governor: Manual mode")
	end
end

local function showMainMenu()
	local statusText = governorActive and "Status: AUTONOMOUS" or "Status: Manual"

	GUI.createMenu({
		title = "AI Governor (" .. statusText .. ")",
		actions = {
			{
				icon = governorActive and Icon.PAUSE or Icon.PLAY,
				name = governorActive and "Stop Governor" or "Start Governor",
				onClick = function()
					toggleGovernor()
				end,
			},
			{
				icon = Icon.ABOUT,
				name = "View City State",
				onClick = function()
					showStateDialog()
				end,
			},
			{
				icon = Icon.INFO,
				name = "View Log",
				onClick = function()
					showLogDialog()
				end,
			},
		},
	})
end

-- ============================================================
-- SCRIPT LIFECYCLE
-- ============================================================

function script:init()
	log("AI Governor v" .. VERSION .. " loaded")
	Debug.toast("AI Governor Plugin Loaded!")
end

function script:enterCity()
	log("Ready in city: " .. (City.getName() or "unnamed"))
	-- Reset state on entering a new city
	turnCount = 0
	totalActionsExecuted = 0
	governorActive = false
end

-- Main update loop — called every frame by TheoTown
function script:update()
	if not governorActive then
		return
	end

	local now = os.clock()

	-- Periodically export city state
	if now - lastStateTime >= stateInterval then
		lastStateTime = now
		exportState()
	end

	-- Periodically check for new actions
	if now - lastPollTime >= pollInterval then
		lastPollTime = now
		pollForActions()
	end
end

-- Register toolbar actions
function script:event(event)
	if event == Script.EVENT_TOOL_ENTER then
		TheoTown.registerToolAction({
			icon = governorActive and Icon.PAUSE or Icon.PLAY,
			name = governorActive and "Stop Governor" or "Start Governor",
			onClick = function()
				toggleGovernor()
			end,
		})
		TheoTown.registerToolAction({
			icon = Icon.ABOUT,
			name = "City State",
			onClick = function()
				showStateDialog()
			end,
		})
		TheoTown.registerToolAction({
			icon = Icon.INFO,
			name = "Log",
			onClick = function()
				showLogDialog()
			end,
		})
	end
end

function script:click(tileX, tileY)
	showMainMenu()
end
