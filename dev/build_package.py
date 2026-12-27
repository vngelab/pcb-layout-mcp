"""Build the .mcpb extension package for Claude Desktop.

    python dev/build_package.py [output folder]     (default: dist)

Only files tracked by git go in, so nothing private or generated that lies in
the working folder can end up in a release. The build stops when one of those
files has uncommitted changes; --allow-dirty builds anyway, for a trial.
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# What start_server.py and server/main.py need at run time, and the license
CONTENT = ("manifest.json", "start_server.py", "requirements.txt", "LICENSE", "server")
LEFT_OUT = ("server/tests/",)

# Altium's script files are kept in the Windows line endings Altium writes,
# whatever this clone was checked out with
CRLF_SUFFIXES = (".pas", ".prjscr")


def _git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout


def package_files():
    names = _git("ls-files", "-z", "--", *CONTENT).split("\0")
    return sorted(n for n in names if n and not n.startswith(LEFT_OUT))


def uncommitted():
    return _git("status", "--porcelain", "--untracked-files=no", "--", *CONTENT).splitlines()


def version():
    """The version in manifest.json, which pyproject.toml must agree with."""
    number = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))["version"]
    project = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"),
                        re.MULTILINE)
    if project is None or project.group(1) != number:
        raise ValueError("manifest.json says version %s, pyproject.toml says %s"
                         % (number, project and project.group(1)))
    return number


def _content(name):
    data = (ROOT / name).read_bytes()
    if name.lower().endswith(CRLF_SUFFIXES):
        data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return data


def build(folder):
    target = Path(folder) / ("pcb-layout-mcp-%s.mcpb" % version())
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
        for name in package_files():
            # ZipInfo's fixed date keeps two builds of one commit identical
            entry = zipfile.ZipInfo(name)
            entry.compress_type = zipfile.ZIP_DEFLATED
            package.writestr(entry, _content(name))
    return target


def main():
    parser = argparse.ArgumentParser(description="Build the .mcpb extension package.")
    parser.add_argument("folder", nargs="?", default=str(ROOT / "dist"))
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args()
    changed = uncommitted()
    if changed and not args.allow_dirty:
        print("Uncommitted changes, nothing built:\n" + "\n".join(changed), file=sys.stderr)
        return 1
    target = build(args.folder)
    print("%s\n%d files, %d bytes\nSHA-256 %s" % (
        target, len(package_files()), target.stat().st_size,
        hashlib.sha256(target.read_bytes()).hexdigest()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
