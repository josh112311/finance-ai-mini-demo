#!/usr/bin/env python3
"""build_release.py — build the fx-liquidity-stress Skill ZIP from a Git ref.

Usage (from anywhere inside the repository):

    python3 scripts/build_release.py --ref v1.0.0 [--out DIR]

The ZIP holds exactly the files Git tracks under
final-project/skills/fx-liquidity-stress/ at that ref, under a top folder
fx-liquidity-stress/, so uncommitted or untracked files can never leak into a
release. Timestamps are the ref's commit time and permissions are fixed, so
building the same ref again gives the same bytes. The script prints the ZIP's
SHA-256 and a per-file manifest, and writes <zip>.sha256 next to the ZIP.

Default output folder: final-project/dist/ (ignored by Git).
Standard library and the git command only.
"""
import argparse
import hashlib
import io
import re
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

SKILL_NAME = "fx-liquidity-stress"
SKILL_PATH = "final-project/skills/" + SKILL_NAME
REQUIRED = ("SKILL.md", "LICENSE", "CHANGELOG.md")


def fail(msg):
    sys.exit("ERROR: " + msg)


def git(*args, binary=False):
    result = subprocess.run(["git"] + list(args), capture_output=True,
                            cwd=str(Path(__file__).resolve().parent))
    if result.returncode != 0:
        fail("git %s: %s" % (" ".join(args), result.stderr.decode().strip()))
    return result.stdout if binary else result.stdout.decode().strip()


def skill_version(skill_md):
    """metadata.version from the SKILL.md header (a simple, fixed layout)."""
    header = re.match(r"^---\n(.*?)\n---", skill_md, re.DOTALL)
    if not header:
        fail("SKILL.md has no header")
    found = re.search(r"^metadata:\n(?:[ \t]+.*\n)*?[ \t]+version:[ \t]*\"?([^\"\n]+)\"?",
                      header.group(1) + "\n", re.MULTILINE)
    if not found:
        fail("SKILL.md header has no metadata.version")
    if not re.search(r"^name:[ \t]*%s[ \t]*$" % SKILL_NAME, header.group(1), re.MULTILINE):
        fail("SKILL.md name is not %s" % SKILL_NAME)
    return found.group(1).strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ref", required=True, help="tag or commit to build, e.g. v1.0.0")
    ap.add_argument("--out", help="output folder (default final-project/dist)")
    args = ap.parse_args()

    commit = git("rev-parse", "--verify", args.ref + "^{commit}")
    commit_time = int(git("show", "-s", "--format=%ct", commit))
    stamp = datetime.fromtimestamp(max(commit_time, 315532800), timezone.utc)
    date_time = stamp.timetuple()[:6]

    listing = git("ls-tree", "-r", "-z", "--full-tree", commit, "--", SKILL_PATH, binary=True)
    files = []
    for entry in listing.decode("utf-8").split("\0"):
        if not entry:
            continue
        meta, path = entry.split("\t", 1)
        mode, kind, blob = meta.split()
        if kind != "blob" or mode == "120000":
            fail("unexpected entry in the Skill folder: %s (%s)" % (path, kind))
        files.append((path[len(SKILL_PATH) + 1:], mode, blob))
    files.sort()
    names = {f[0] for f in files}
    missing = [r for r in REQUIRED if r not in names]
    if missing:
        fail("missing from the Skill at %s: %s" % (args.ref, ", ".join(missing)))

    contents = {rel: git("cat-file", "blob", blob, binary=True) for rel, _, blob in files}
    version = skill_version(contents["SKILL.md"].decode("utf-8"))
    tag = re.fullmatch(r"v(\d+\.\d+\.\d+.*)", args.ref)
    if tag and tag.group(1) != version:
        fail("ref %s does not match SKILL.md version %s" % (args.ref, version))

    out_dir = Path(args.out) if args.out else Path(__file__).resolve().parent.parent / "dist"
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / ("%s-v%s.zip" % (SKILL_NAME, version))

    folders = sorted({str(Path(rel).parent) for rel in names} - {"."})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name in [""] + folders:
            info = zipfile.ZipInfo("%s/%s" % (SKILL_NAME, name + "/" if name else ""), date_time)
            info.create_system = 3
            info.external_attr = (0o40755 << 16) | 0x10
            zf.writestr(info, b"")
        for rel, mode, _ in files:
            info = zipfile.ZipInfo("%s/%s" % (SKILL_NAME, rel), date_time)
            info.create_system = 3
            info.external_attr = ((0o100755 if mode == "100755" else 0o100644) << 16)
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, contents[rel], compresslevel=9)
    data = buffer.getvalue()
    zip_path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    (out_dir / (zip_path.name + ".sha256")).write_text(
        "%s  %s\n" % (digest, zip_path.name), encoding="utf-8")

    print("Built %s from %s (commit %s), Skill version %s" % (zip_path.name, args.ref, commit[:12], version))
    print("SHA-256 %s" % digest)
    print("%d files:" % len(files))
    for rel, _, _ in files:
        print("  %s  %7d  %s" % (hashlib.sha256(contents[rel]).hexdigest(), len(contents[rel]), rel))


if __name__ == "__main__":
    main()
