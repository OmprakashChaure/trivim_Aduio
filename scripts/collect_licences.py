"""Writes the licence texts of everything the installer ships into packaging/licences.

Usage: python scripts/collect_licences.py <cargo metadata json file>
Run with the backend's virtual environment, after `pnpm install`.
"""
import json
import re
import sys
from importlib.metadata import distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "packaging" / "licences"
BUILD_ONLY = {"altgraph", "iniconfig", "packaging", "pefile", "pip", "pluggy", "pygments", "pyinstaller-hooks-contrib", "pytest", "pytest-asyncio", "setuptools", "trivim-backend"}
INTRODUCTION = """Trivim includes the open-source software listed here. The licence texts follow the list.

FFmpeg 8.1 (n8.1.4-24-ge1b5b997de) is licensed under the GNU Lesser General Public License, version 3.
It is a separate program in the "ffmpeg" folder and can be replaced with another build. Its licence is in
FFMPEG_LICENCE.txt and GPL-3.0.txt. Source: https://github.com/FFmpeg/FFmpeg/commit/e1b5b997de
Build scripts: https://github.com/FFmpeg-Builds/FFmpeg-Builds (release autobuild-2026-12-15-12-47)

fpdf2 is licensed under the GNU Lesser General Public License, version 3. It is installed as plain Python files in
"backend\\_internal\\fpdf" and can be replaced there. Source: https://github.com/py-pdf/fpdf2

Parts under the Mozilla Public License 2.0 are used unchanged. Their source is at https://crates.io/crates/<name>
for Rust crates and https://pypi.org/project/<name> for Python packages.
"""
LICENCE_FILE = re.compile(r"(licen[cs]e|copying|notice|unlicense)", re.IGNORECASE)


def texts(folder: Path) -> list[str]:
    return [f.read_text(encoding="utf-8", errors="replace").strip() for f in sorted(folder.iterdir()) if f.is_file() and LICENCE_FILE.match(f.name)]


def python_parts():
    for dist in sorted(distributions(), key=lambda d: d.name.lower()):
        if dist.name.lower() in BUILD_ONLY:
            continue
        meta = dist.metadata
        named = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License")]
        licence = meta.get("License-Expression") or (meta.get("License") or "").split("\n")[0] or ", ".join(named)
        files = [f for f in dist.files or [] if LICENCE_FILE.match(f.name) and not f.name.endswith((".py", ".pyc"))]
        yield dist.name, dist.version, licence, [f.locate().read_text(encoding="utf-8", errors="replace").strip() for f in files]


def npm_parts():
    modules = ROOT / "apps" / "desktop" / "node_modules"
    seen, queue = set(), [(modules, name) for name in json.loads((modules.parent / "package.json").read_text(encoding="utf-8"))["dependencies"]]
    while queue:
        base, name = queue.pop(0)
        folder = (base / name).resolve()
        if folder in seen:
            continue
        seen.add(folder)
        package = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        yield name, package["version"], package.get("license", ""), texts(folder)
        # pnpm keeps a package's own dependencies beside it.
        beside = folder.parents[1] if name.startswith("@") else folder.parent
        queue += [(beside, dependency) for dependency in package.get("dependencies", {})]


def rust_parts(metadata: dict):
    nodes = {node["id"]: node for node in metadata["resolve"]["nodes"]}
    packages = {package["id"]: package for package in metadata["packages"]}
    shipped, queue = set(), [metadata["resolve"]["root"]]
    while queue:
        current = queue.pop()
        if current in shipped:
            continue
        shipped.add(current)
        queue += [d["pkg"] for d in nodes[current]["deps"] if any(kind["kind"] is None for kind in d["dep_kinds"])]
    shipped.discard(metadata["resolve"]["root"])
    for package in sorted((packages[i] for i in shipped), key=lambda p: p["name"]):
        yield package["name"], package["version"], package["license"] or "see text", texts(Path(package["manifest_path"]).parent)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    metadata = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
    python_licence = Path(sys.base_prefix) / "LICENSE.txt"
    sections = [
        ("Python runtime", [("Python", sys.version.split()[0], "PSF-2.0", [python_licence.read_text(encoding="utf-8").strip()])]),
        ("Python packages", list(python_parts())), ("JavaScript packages and fonts", list(npm_parts())), ("Rust crates", list(rust_parts(metadata))),
    ]
    lines, bodies, numbers, missing = [INTRODUCTION], [], {}, []
    for title, parts in sections:
        lines += [title, "-" * len(title)]
        for name, version, licence, found in parts:
            refs = []
            for text in found:
                if text not in numbers:
                    numbers[text] = len(numbers) + 1
                    bodies.append(f"{'=' * 78}\nLicence text {numbers[text]}\n{'=' * 78}\n\n{text}\n")
                if str(numbers[text]) not in refs:
                    refs.append(str(numbers[text]))
            if not refs:
                missing.append(f"{name} {version} ({licence})")
            lines.append(f"{name} {version}: {licence}" + (f" [text {', '.join(refs)}]" if refs else " [no licence file in the package]"))
        lines.append("")
    (OUT / "THIRD_PARTY_NOTICES.txt").write_text("\n".join(lines) + "\n" + "\n".join(bodies), encoding="utf-8", newline="\n")
    print(f"{sum(len(parts) for _, parts in sections)} components, {len(numbers)} licence texts")
    print("No licence file in the package:", ", ".join(missing) or "none")


if __name__ == "__main__":
    main()
