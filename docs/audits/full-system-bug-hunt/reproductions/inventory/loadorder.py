"""TOC load-order check: code at file top level (outside any function body, tracked by a block-depth
counter) that reads ns.<x> / ns.<x>.<y>, where ns.<x> is first assigned only in a LATER file."""
import re
from pathlib import Path
AD = Path("/home/claude/bughunt/src/addon/GoldIntel")
toc = [l.strip() for l in (AD/"GoldIntel.toc").read_text().splitlines() if l.strip() and not l.startswith("#")]
def strip(t):
    t = re.sub(r"--\[(=*)\[.*?\]\1\]", lambda m: "\n" * m.group(0).count("\n"), t, flags=re.S)
    t = re.sub(r"--[^\n]*", "", t)
    t = re.sub(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', '""', t)
    return t
first = {}
for i, f in enumerate(toc):
    t = strip((AD/f).read_text())
    for m in re.finditer(r"\bns\.(\w+)\s*(?:,\s*ns\.\w+\s*)*=[^=]|function\s+ns\.(\w+)", t):
        k = m.group(1) or m.group(2); first.setdefault(k, i)
    for m in re.finditer(r"((?:\bns\.\w+\s*,\s*)+ns\.\w+)\s*=[^=]", t):
        for k in re.findall(r"ns\.(\w+)", m.group(1)): first.setdefault(k, i)
for i, f in enumerate(toc):
    t = strip((AD/f).read_text())
    depth = 0
    for ln, line in enumerate(t.splitlines(), 1):
        toks = re.findall(r"\b(function|do|then|repeat|end|until)\b|[{}]", line)
        top = depth == 0
        if top:
            for m in re.finditer(r"\bns\.(\w+)", line):
                k = m.group(1)
                # skip the assignment target itself
                if re.search(r"\bns\." + k + r"\s*=[^=]", line) or re.search(r"function\s+ns\." + k, line): continue
                if k in first and first[k] > i:
                    print(f"{f}:{ln}: top-level use of ns.{k}, first assigned in {toc[first[k]]}")
        # depth tracking (function bodies, if/for/while blocks; elseif handled by 'then' w/o extra end)
        for tk in re.findall(r"\b(function|if|for|while|repeat|end|until|elseif)\b", line):
            if tk in ("function", "if", "for", "while", "repeat"): depth += 1
            elif tk in ("end", "until"): depth -= 1
        # 'for ... do' and 'while ... do' counted once (keyword), plain 'do' blocks:
        depth += len(re.findall(r"(?:^|;)\s*do\b", line))
print("checked", len(toc), "files")
