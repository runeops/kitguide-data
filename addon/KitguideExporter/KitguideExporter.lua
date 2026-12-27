-- KitguideExporter (D-022): narrow, read-only. On login and logout it replaces the account-wide
-- KitguideExporterDB with the schema version, export time, client interface and the addon list
-- (folder -> version, loaded). Nothing else: no gameplay, chat, network or player data.
-- Contract: contract/v1/kitguide-exporter-sv.schema.json

local GetNumAddOns = (C_AddOns and C_AddOns.GetNumAddOns) or GetNumAddOns
local GetAddOnInfo = (C_AddOns and C_AddOns.GetAddOnInfo) or GetAddOnInfo
local IsAddOnLoaded = (C_AddOns and C_AddOns.IsAddOnLoaded) or IsAddOnLoaded
local GetAddOnMetadata = (C_AddOns and C_AddOns.GetAddOnMetadata) or GetAddOnMetadata

local function export()
  local addons = {}
  for i = 1, GetNumAddOns() do
    local folder = GetAddOnInfo(i)
    if type(folder) == "string" and folder ~= "" then
      local loaded = IsAddOnLoaded(folder) -- boolean (C_AddOns) or 1/nil (legacy)
      addons[folder] = {
        version = tostring(GetAddOnMetadata(folder, "Version") or ""),
        loaded = (loaded == true or loaded == 1),
      }
    end
  end
  -- A fresh table every time (assigned last): stale keys from an earlier export never survive.
  KitguideExporterDB = {
    schema_version = 1,
    exported_at = time(),
    game_interface = select(4, GetBuildInfo()),
    loaded_addons = addons,
  }
end

local frame = CreateFrame("Frame")
frame:Hide()
frame:RegisterEvent("PLAYER_ENTERING_WORLD")
frame:RegisterEvent("PLAYER_LOGOUT")
frame:SetScript("OnEvent", export)
