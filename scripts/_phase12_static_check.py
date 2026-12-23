"""Static pre-build check for the frontend (Node is unavailable here).

Verifies what `next build` / `tsc` would catch statically:
- package.json / tsconfig.json parse as JSON
- every import specifier resolves to a real file under frontend/
- every named import is actually exported by the target module
- every `@apply` / Tailwind class that uses a custom theme colour is defined
- "use client" present on files using hooks / browser APIs
- no obvious duplicate `export function` names per module
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path("frontend")
errors: list[str] = []
warnings: list[str] = []

# --- JSON configs -----------------------------------------------------------
for cfg in ("package.json", "tsconfig.json"):
    try:
        json.loads((ROOT / cfg).read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{cfg} invalid JSON: {exc}")

# --- Collect source files ---------------------------------------------------
sources = sorted(ROOT.rglob("*.ts")) + sorted(ROOT.rglob("*.tsx"))
sources = [p for p in sources if "node_modules" not in p.parts and ".next" not in p.parts]
print(f"source files: {len(sources)}")


def resolve(spec: str, importer: Path) -> Path | None:
    if spec.startswith("@/"):
        base = ROOT / spec[2:]
    elif spec.startswith("."):
        base = (importer.parent / spec).resolve()
        base = Path(str(base).replace(str(ROOT.resolve()), str(ROOT)))
    else:
        return None  # bare package specifier: checked against package.json below
    for cand in (base, base.with_suffix(".ts"), base.with_suffix(".tsx"), base.with_suffix(".d.ts"),
                 base / "index.ts", base / "index.tsx"):
        if cand.is_file():
            return cand
    return None


IMPORT_RE = re.compile(r"""import\s+(?:type\s+)?(?:([^'"]+?)\s+from\s+)?['"]([^'"]+)['"]""")
EXPORT_RE = re.compile(
    r"""export\s+(?:default\s+)?(?:async\s+)?(?:function|const|let|var|class|interface|type|enum)\s+([A-Za-z_]\w*)"""
    r"""|export\s*\{([^}]+)\}""",
    re.DOTALL,
)


def exports_of(path: Path) -> set[str]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    found: set[str] = set()
    for m in EXPORT_RE.finditer(text):
        if m.group(1):
            found.add(m.group(1))
        elif m.group(2):
            for part in m.group(2).split(","):
                name = part.strip().split(" as ")[-1].strip()
                if name:
                    found.add(name)
    if re.search(r"export\s+default", text):
        found.add("default")
    return found


pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
deps = set(pkg.get("dependencies", {})) | set(pkg.get("devDependencies", {}))
deps |= {"react", "react-dom", "next", "vitest", "typescript", "node:path", "node:fs", "node:os"}

for src in sources:
    text = src.read_text(encoding="utf-8", errors="ignore")
    rel = src.relative_to(ROOT)
    for m in IMPORT_RE.finditer(text):
        names_part, spec = m.group(1), m.group(2)
        if spec.startswith(".") or spec.startswith("@/"):
            target = resolve(spec, src)
            if target is None:
                errors.append(f"{rel}: unresolved import '{spec}'")
                continue
            if names_part and "{" in names_part:
                wanted = re.findall(r"\b([A-Za-z_]\w*)\b", names_part.split("{", 1)[1].split("}", 1)[0])
                # strip 'type' keywords and aliases
                wanted = [w for w in wanted if w != "type"]
                available = exports_of(target)
                for w in wanted:
                    if w not in available:
                        errors.append(f"{rel}: '{w}' not exported by {target.relative_to(ROOT)}")
        elif spec.split("/")[0] not in deps and spec not in deps:
            if spec.split("/")[0] not in ("node",):
                warnings.append(f"{rel}: bare import '{spec}' not in package.json deps")
    # client boundary: hooks / browser APIs without "use client"
    if re.search(r"\b(useState|useEffect|useRef|useCallback|useParams|useRouter|useSearchParams|usePathname|localStorage|window\.)", text):
        if '"use client"' not in text.split("\n", 3)[0:3].__str__() and not text.lstrip().startswith('"use client"'):
            # only flag app/components files (lib hooks are marked themselves)
            if "app/" in str(rel).replace("\\", "/") or "components/" in str(rel).replace("\\", "/"):
                errors.append(f"{rel}: uses hooks/browser APIs but missing 'use client' directive")
    # duplicate exported names in one file
    names = [m.group(1) for m in EXPORT_RE.finditer(text) if m.group(1)]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        errors.append(f"{rel}: duplicate exports {sorted(dupes)}")

# --- Tailwind theme colours used but undefined -------------------------------
tw = (ROOT / "tailwind.config.ts").read_text(encoding="utf-8")
defined = set(re.findall(r"^\s+(\w+):", tw, re.MULTILINE))
custom = {"ink", "paper", "line", "accent", "accentSoft", "ok", "warn", "bad"}
used: set[str] = set()
for src in sources:
    used |= {m[1] for m in re.findall(r"\b(bg|text|border|ring|divide)-(ink|paper|line|accent|accentSoft|ok|warn|bad)\b",
                                      src.read_text(encoding="utf-8", errors="ignore"))}
for colour in used:
    if colour not in defined or colour not in custom:
        errors.append(f"Tailwind colour '{colour}' used but not defined in tailwind.config.ts")

print("\nWARNINGS:")
for w in warnings:
    print("  -", w)
print("\nERRORS:")
for e in errors:
    print("  -", e)
print(f"\n{len(errors)} error(s), {len(warnings)} warning(s)")
sys.exit(1 if errors else 0)
