-- Record TeX's line breaks for the HTML preprint (preprint_site render_manuscript.py).
--
-- Loaded by the renderer in front of the paper's own main file:
--   lualatex "\directlua{dofile('texbreaks.lua')}\input{main.tex}"
-- It changes nothing in the typeset output. After TeX breaks each paragraph
-- into lines, it appends one JSON line per paragraph to $TEXBREAKS_OUT:
--   {"group": "", "lines": [{"text": ..., "width": sp, "shift": sp,
--     "indent": sp, "hyphen": bool, "math_split": bool, "last": bool,
--     "starts_in_math": bool, "math_head": {"glyphs", "space"} | null,
--     "math_tail": {"glyphs", "font", "char"} | null,
--     "size": sp, "baselineskip": sp}, ...]}
-- "text" has words separated by single spaces; inline math is the marker
-- U+27E8 m U+27E9. "hyphen" is set when the line ends at a discretionary
-- (automatic or explicit hyphen); its text then ends with "-". A list item's
-- label (in LaTeX's \@labels box, which opens the first line) is reported as
-- "label": {"text", "sep" (\labelsep, sp)} and left out of "text"; the box's
-- width (\itemindent) is "indent".

local out_path = os.getenv("TEXBREAKS_OUT")
if not out_path then return end

local GLYPH, GLUE, DISC, MATH = node.id("glyph"), node.id("glue"), node.id("disc"), node.id("math")
local HLIST, VLIST, KERN, PENALTY = node.id("hlist"), node.id("vlist"), node.id("kern"), node.id("penalty")
local WHATSIT = node.id("whatsit")
local SKIP_GLUE = {}
for _, name in ipairs({"leftskip", "rightskip", "parfillskip", "baselineskip", "lineskip",
                       "topskip", "splittopskip", "tabskip", "leftmarginkern",
                       "rightmarginkern", "lefthangskip", "righthangskip", "indentskip",
                       "correctionskip", "parinitleftskip", "parinitrightskip",
                       "parfillleftskip", "parfillrightskip"}) do
  for k, v in pairs(node.subtypes("glue")) do
    if v == name then SKIP_GLUE[k] = true end
  end
end
local PARFILL = nil
for k, v in pairs(node.subtypes("glue")) do if v == "parfillskip" then PARFILL = k end end
local USERKERN = nil
for k, v in pairs(node.subtypes("kern")) do if v == "userkern" then USERKERN = k end end
local INDENT = nil
for k, v in pairs(node.subtypes("hlist")) do if v == "indent" then INDENT = k end end

local function utf8(cp)
  if cp < 0 then return "" end
  return utf8_char and utf8_char(cp) or unicode.utf8.char(cp)
end

local function glyph_text(n)
  if n.components then
    local parts = {}
    for c in node.traverse_id(GLYPH, n.components) do parts[#parts + 1] = glyph_text(c) end
    if #parts > 0 then return table.concat(parts) end
  end
  local cp = n.char
  local private = (cp >= 0xE000 and cp <= 0xF8FF) or cp >= 0xF0000
  if private and fonts and fonts.hashes and fonts.hashes.identifiers then
    local f = fonts.hashes.identifiers[n.font]
    local ch = f and f.characters and f.characters[cp]
    local u = ch and (ch.unicode or ch.tounicode)
    if type(u) == "number" then return utf8(u) end
    if type(u) == "table" then
      local parts = {}
      for _, v in ipairs(u) do parts[#parts + 1] = utf8(v) end
      return table.concat(parts)
    end
    if type(u) == "string" then   -- hex UTF-16
      local parts = {}
      for hex in u:gmatch("%x%x%x%x") do parts[#parts + 1] = utf8(tonumber(hex, 16)) end
      return table.concat(parts)
    end
    return ""
  end
  return utf8(cp)
end

-- Count glyphs in a (math) list and return the last one.
local function count_glyphs(head)
  local count, last = 0, nil
  for n in node.traverse(head) do
    if n.id == GLYPH then count, last = count + 1, n
    elseif (n.id == HLIST or n.id == VLIST) and n.head then
      local c, l = count_glyphs(n.head)
      count = count + c
      if l then last = l end
    end
  end
  return count, last
end

local function font_name(fid)
  local f = font.getfont(fid)
  return f and (f.name or f.fullname or f.psname) or ""
end

-- Walk a horizontal list, appending text to buf. state.math tracks inline math;
-- state.mglyphs counts the glyphs of the current formula, state.mlast is its last glyph.
local function walk(head, buf, state, line_end_disc)
  for n in node.traverse(head) do
    local id = n.id
    if n == state.skip then
      -- the list label, recorded separately
    elseif id == MATH then
      if n.subtype == 0 then
        state.math, state.mglyphs, state.mlast = true, 0, nil
        buf[#buf + 1] = "\u{27E8}m\u{27E9}"
      else
        if state.math and state.continued and state.head_glyphs == nil then
          state.head_glyphs = state.mglyphs
          local m = n.next
          while m and (m.id == KERN or m.id == PENALTY or m.id == WHATSIT) do m = m.next end
          state.head_space = (m == nil) or (m.id == GLUE and not SKIP_GLUE[m.subtype])
        end
        state.math = false
      end
    elseif state.math then
      if id == GLYPH then
        state.mglyphs, state.mlast = state.mglyphs + 1, n
      elseif (id == HLIST or id == VLIST) and n.head then
        local c, l = count_glyphs(n.head)
        state.mglyphs = state.mglyphs + c
        if l then state.mlast = l end
      elseif id == DISC and n.replace then
        local c, l = count_glyphs(n.replace)
        state.mglyphs = state.mglyphs + c
        if l then state.mlast = l end
      end
    elseif id == GLYPH then
      buf[#buf + 1] = glyph_text(n)
      if not state.size then state.size = font.getfont(n.font) and font.getfont(n.font).size end
    elseif id == GLUE then
      if not SKIP_GLUE[n.subtype] then buf[#buf + 1] = " " end
    elseif id == KERN then
      if n.subtype == USERKERN and n.kern > 0 then buf[#buf + 1] = " " end   -- \, and friends
    elseif id == DISC then
      local part = (n == line_end_disc) and n.pre or n.replace
      if part then walk(part, buf, state, nil) end
    elseif id == HLIST then
      if not (n.subtype == INDENT) then walk(n.head, buf, state, nil) end
    elseif id == VLIST then
      buf[#buf + 1] = " "
    end
  end
end

local function last_content(head)
  local last = nil
  for n in node.traverse(head) do
    local id = n.id
    if id == GLYPH or id == DISC or id == HLIST or id == VLIST or id == MATH then last = n
    elseif id == GLUE and not SKIP_GLUE[n.subtype] then last = n end
  end
  return last
end

local function jstr(s)
  s = s:gsub('[%c"\\]', function(c)
    if c == '"' then return '\\"' elseif c == "\\" then return "\\\\" end
    return string.format("\\u%04x", c:byte())
  end)
  return '"' .. s .. '"'
end

local state = {math = false}

-- The box that LaTeX's \item puts at the start of a list paragraph's first
-- line (\@labels): \hskip\itemindent \hskip-\labelwidth \hskip-\labelsep
-- \hbox to\labelwidth{label} \hskip\labelsep, so its width is \itemindent.
-- Returns the box and whether it holds a label; a box without glyphs (an empty
-- label, as in quotation and the abstract) only indents the line.
local function item_box(head)
  for n in node.traverse(head) do
    local id = n.id
    if id == HLIST then
      if n.subtype == INDENT or not n.head then return nil end
      if count_glyphs(n.head) == 0 then return n, false end
      for m in node.traverse(n.head) do
        if m.id == GLYPH or m.id == HLIST or m.id == VLIST then break end
        if (m.id == GLUE and m.width < 0) or (m.id == KERN and m.kern < 0) then return n, true end
      end
      return nil
    elseif id == GLYPH or id == VLIST or id == MATH or id == DISC or id == node.id("rule") then
      return nil
    end
  end
  return nil
end

local function record(head, groupcode)
  local lines = {}
  state.math = false
  for line in node.traverse_id(HLIST, head) do
    local buf = {}
    local endnode = last_content(line.head)
    local hyphen = endnode and endnode.id == DISC or false
    local indent, last = 0, false
    for n in node.traverse(line.head) do
      if n.id == HLIST and n.subtype == INDENT then indent = n.width end
      if n.id == GLUE and n.subtype == PARFILL then last = true end
    end
    -- An end-math node before any begin-math node means the line starts inside
    -- a formula. Either the previous line ended inside it (TeX broke the
    -- formula), or the formula starts this line and TeX discarded its
    -- begin-math node with the other discardable items at the break.
    local first_is_end = false
    for n in node.traverse_id(MATH, line.head) do
      first_is_end = (n.subtype ~= 0)
      break
    end
    local starts_in_math = first_is_end and state.math
    if first_is_end and not starts_in_math then buf[#buf + 1] = "\u{27E8}m\u{27E9}" end
    state.continued, state.head_glyphs, state.head_space = starts_in_math, nil, nil
    state.mglyphs, state.mlast = 0, nil
    if first_is_end then state.math = true end
    state.size = nil
    local box, has_label = nil, false
    if #lines == 0 then box, has_label = item_box(line.head) end
    state.skip = box
    if box then indent = math.max(box.width, 0) end
    local label = "null"
    if has_label then
      local lbuf, saved = {}, state.size
      walk(state.skip.head, lbuf, {math = false}, nil)
      local sep = 0
      for m in node.traverse_id(GLUE, box.head) do sep = m.width end   -- the last: \labelsep
      label = string.format('{"text":%s,"sep":%d}',
                            jstr((table.concat(lbuf):gsub("%s+", " "):gsub("^ ", ""):gsub(" $", ""))), sep)
      state.size = saved
    end
    walk(line.head, buf, state, hyphen and endnode or nil)
    local math_head, math_tail = "null", "null"
    if starts_in_math then
      math_head = string.format('{"glyphs":%d,"space":%s}', state.head_glyphs or state.mglyphs or 0,
                                tostring(state.head_space or false))
    end
    if state.mlast then
      math_tail = string.format('{"glyphs":%d,"font":%s,"char":%d}', state.mglyphs or 0,
                                jstr(font_name(state.mlast.font)), state.mlast.char)
    end
    local text = table.concat(buf):gsub("%s+", " "):gsub("^ ", ""):gsub(" $", "")
    lines[#lines + 1] = string.format(
      '{"text":%s,"width":%d,"shift":%d,"indent":%d,"hyphen":%s,"math_split":%s,"last":%s,"starts_in_math":%s,"math_head":%s,"math_tail":%s,"label":%s,"size":%d,"baselineskip":%d}',
      jstr(text), line.width, line.shift, indent, tostring(hyphen), tostring(state.math),
      tostring(last), tostring(starts_in_math), math_head, math_tail, label, state.size or 0,
      tex.baselineskip.width)
  end
  if #lines > 0 then
    local f = io.open(out_path, "a")
    f:write('{"group":', jstr(groupcode or ""), ',"lines":[', table.concat(lines, ","), "]}\n")
    f:close()
  end
  return true
end

luatexbase.add_to_callback("post_linebreak_filter", record, "preprint_site.texbreaks")
