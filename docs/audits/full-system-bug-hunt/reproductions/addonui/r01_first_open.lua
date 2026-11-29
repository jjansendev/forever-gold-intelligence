-- ADD-501: the first Show of the window runs refresh() with no current page
local ns = boot()
GoldIntelDB.settings.ui = { guideDone = true }
ns.toggleUI()
out("after /gi (first open): current page =", ns.shell.current(), " shown =", GoldIntelFrame:IsShown())
out("OnShow script errors:", SCRIPT_ERRORS and #SCRIPT_ERRORS or 0)
for _, e in ipairs(SCRIPT_ERRORS or {}) do out("  ", e) end
-- same through the AH path on a fresh session
GoldIntelDB, GoldIntelCharDB, GoldIntelData = nil, nil, nil
SCRIPT_ERRORS = nil
dofile(TEST_DIR .. "/mock_wow.lua")
