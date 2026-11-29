-- Lua 5.1 emulation for running the addon tests on Lua 5.2+ (tools/luarun.py loads this when the only
-- liblua it finds is not 5.1 / LuaJIT). WoW runs Lua 5.1: code that works here only because of a 5.2+
-- library function, or because 5.4 formats numbers differently, must fail here too. Applied after every
-- mock_wow.lua load and before the addon's files; safe to apply again.
--
-- Not emulated (no way from Lua): '..' on a float still gives "3.0" where WoW gives "3"; the length
-- operator # on tables with holes may pick another border; integer-vs-float arithmetic (5.4 integers
-- wrap at 2^63, 5.1 doubles round above 2^53). The in-client checklist covers those.
if not _COMPAT51 then
  _COMPAT51 = { tostring = tostring, format = string.format, rep = string.rep, log = math.log,
                xpcall = xpcall, load = load, select = select, unpack = table.unpack or unpack, ipairs = ipairs }
end
local o = _COMPAT51

-- 5.2+ library functions that don't exist in WoW's 5.1
unpack = unpack or o.unpack
table.unpack, table.move, table.pack = nil, nil, nil
math.type, math.tointeger, math.ult = nil, nil, nil
string.pack, string.unpack, string.packsize = nil, nil, nil
coroutine.isyieldable, coroutine.close = nil, nil
utf8, bit32, rawlen = nil, nil, nil

-- ipairs needs a table in 5.1 ("bad argument #1 to 'ipairs' (table expected, got string)"); 5.4 walks
-- anything indexable, so ipairs("text") quietly does nothing there (found by CI on real 5.1)
ipairs = function(t)
  if type(t) ~= "table" then
    error("bad argument #1 to 'ipairs' (table expected, got " .. (t == nil and "no value" or type(t)) .. ") [Lua 5.1]", 2)
  end
  return o.ipairs(t)
end

-- load() takes a function in 5.1 (loadstring takes the string)
load = function(chunk, name, ...)
  if type(chunk) ~= "function" then error("bad argument #1 to 'load' (function expected) [Lua 5.1]", 2) end
  return o.load(chunk, name)
end
loadstring = loadstring or function(s, name) return o.load(s, name, "t") end

-- numbers print as "%.14g" (5.4: tostring(6/2) is "3.0", 5.1: "3")
tostring = function(v)
  if type(v) == "number" then return o.format("%.14g", v) end
  return o.tostring(v)
end

-- %d / %i / %c / %o / %x / %X with a float: 5.1 truncates toward zero; 5.4 raises "no integer representation"
string.format = function(fmt, ...)
  local n = o.select("#", ...)
  if type(fmt) ~= "string" or not fmt:find("%", 1, true) then return o.format(fmt, ...) end
  local args, i, pos = { ... }, 0, 1
  while true do
    local s, e, conv = fmt:find("%%[-+ #0]*%d*%.?%d*(.)", pos)
    if not s then break end
    pos = e + 1
    if conv ~= "%" then
      i = i + 1
      local v = args[i]
      if conv:match("[dicoxX]") and type(v) == "number" and v == v and v ~= math.huge and v ~= -math.huge then
        args[i] = v >= 0 and math.floor(v) or math.ceil(v)
      end
    end
  end
  return o.format(fmt, o.unpack(args, 1, n))
end
format = string.format

-- arguments 5.1 silently ignores: an error here, so the code doesn't rely on them
string.rep = function(s, n, sep)
  if sep ~= nil then error("string.rep separator argument is Lua 5.2+ (ignored by WoW's 5.1)", 2) end
  return o.rep(s, n)
end
math.log = function(x, base)
  if base ~= nil then error("math.log base argument is Lua 5.2+ (ignored by WoW's 5.1)", 2) end
  return o.log(x)
end
xpcall = function(f, handler, ...)
  if o.select("#", ...) > 0 then error("xpcall extra arguments are Lua 5.2+ (ignored by WoW's 5.1)", 2) end
  return o.xpcall(f, handler)
end
