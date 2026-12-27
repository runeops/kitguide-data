-- KitguideExporter (D-022): narrow, read-only. On login and logout it replaces the account-wide
-- KitguideExporterDB with the schema version, export time, client interface and the addon list
-- ({folder, version, loaded}). Nothing else: no gameplay, chat, network or player data.
-- Contract: contract/v1/kitguide-exporter-sv.schema.json

local GetNumAddOns = (C_AddOns and C_AddOns.GetNumAddOns) or GetNumAddOns
local GetAddOnInfo = (C_AddOns and C_AddOns.GetAddOnInfo) or GetAddOnInfo
local IsAddOnLoaded = (C_AddOns and C_AddOns.IsAddOnLoaded) or IsAddOnLoaded
local GetAddOnMetadata = (C_AddOns and C_AddOns.GetAddOnMetadata) or GetAddOnMetadata

local MAX_LEN = 128

-- The schema's folder pattern: ASCII letters, digits, _ ! -, inner spaces and single inner dots;
-- first and last characters not a space or dot; at most 128 bytes. Other folders are skipped.
local function folderOk(folder)
  return type(folder) == "string" and #folder <= MAX_LEN
    and folder:find("^[A-Za-z0-9_!%-][A-Za-z0-9_!%- %.]*$") ~= nil
    and folder:find("[A-Za-z0-9_!%-]$") ~= nil and not folder:find("..", 1, true)
end

-- At most 128 bytes, never ending inside a UTF-8 sequence (a cut drops the last multibyte character).
local function clampVersion(version)
  if #version <= MAX_LEN then return version end
  return (string.sub(version, 1, MAX_LEN):gsub("[\192-\255][\128-\191]*$", ""))
end

local function export()
  local addons = {}
  for i = 1, GetNumAddOns() do
    local folder = GetAddOnInfo(i)
    if folderOk(folder) then
      local loaded = IsAddOnLoaded(folder) -- boolean (C_AddOns) or 1/nil (legacy)
      addons[#addons + 1] = {
        folder = folder,
        version = clampVersion(tostring(GetAddOnMetadata(folder, "Version") or "")),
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
