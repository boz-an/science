#!/usr/bin/env python3
"""Build standalone skill packages for Claude (claude.ai, the desktop and mobile apps, the API).

Each skill in skills/ becomes a self-contained folder and a .skill file (a zip
with the folder at its root) holding SKILL.md, the fin.py launcher, a copy of
the finskills/ engine and the skill's own extra files. Upload a .skill file in
Claude under Settings > Capabilities > Skills, or save it from a chat.

    python3 tools/build_skills.py            # writes dist/<name>/ and dist/<name>.skill
    python3 tools/build_skills.py --out DIR  # somewhere else

Standard library only. The zips are reproducible: same sources, same bytes.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENGINE = os.path.join(ROOT, "finskills")
SKILLS = os.path.join(ROOT, "skills")
LICENSE = os.path.join(os.path.dirname(ROOT), "LICENSE")
ZIP_TIME = (2025, 1, 1, 0, 0, 0)
SKIP_DIRS = {"__pycache__", ".pytest_cache", "evals"}
SKIP_FILES = {".DS_Store"}


def frontmatter(path):
    """The name and description from a SKILL.md header, checked against the rules Claude applies."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    m = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise ValueError("%s: must start with a --- YAML header ---" % path)
    fields = {}
    for line in m.group(1).splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        if not sep or line[0].isspace():
            raise ValueError("%s: header lines must be single-line 'key: value' (got %r)" % (path, line))
        fields[key.strip()] = value.strip()
    allowed = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
    extra = set(fields) - allowed
    if extra:
        raise ValueError("%s: unexpected header keys %s" % (path, sorted(extra)))
    name, desc = fields.get("name", ""), fields.get("description", "")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) or len(name) > 64:
        raise ValueError("%s: name %r must be lowercase words joined by hyphens, at most 64 characters" % (path, name))
    if not desc or len(desc) > 1024:
        raise ValueError("%s: description must be 1-1024 characters (has %d)" % (path, len(desc)))
    if "<" in desc or ">" in desc:
        raise ValueError("%s: description must not contain < or >" % path)
    # An unquoted YAML value may not contain ': ' or ' #', or start with a YAML indicator.
    if ": " in desc or " #" in desc or desc[0] in "!&*[]{}|>'\"%@`#,?:-":
        raise ValueError("%s: description would not parse as a plain YAML value" % path)
    return name, desc


def _files(src):
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for f in sorted(filenames):
            if f in SKIP_FILES or f.endswith((".pyc", ".pyo")):
                continue
            yield os.path.join(dirpath, f)


def build_one(skill_dir, out_dir):
    name, _ = frontmatter(os.path.join(skill_dir, "SKILL.md"))
    if name != os.path.basename(skill_dir):
        raise ValueError("%s: header name %r differs from the folder name" % (skill_dir, name))
    dest = os.path.join(out_dir, name)
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.makedirs(dest)
    for path in _files(skill_dir):
        rel = os.path.relpath(path, skill_dir)
        os.makedirs(os.path.dirname(os.path.join(dest, rel)), exist_ok=True)
        shutil.copy2(path, os.path.join(dest, rel))
    for path in _files(ENGINE):
        if not path.endswith(".py"):
            continue
        rel = os.path.join("finskills", os.path.relpath(path, ENGINE))
        os.makedirs(os.path.dirname(os.path.join(dest, rel)), exist_ok=True)
        shutil.copy2(path, os.path.join(dest, rel))
    if os.path.isfile(LICENSE):
        shutil.copy2(LICENSE, os.path.join(dest, "LICENSE"))

    archive = os.path.join(out_dir, name + ".skill")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in _files(dest):
            arc = os.path.join(name, os.path.relpath(path, dest)).replace(os.sep, "/")
            info = zipfile.ZipInfo(arc, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if arc.endswith("/fin.py") else 0o644) << 16
            with open(path, "rb") as fh:
                zf.writestr(info, fh.read())
    return name, dest, archive


def smoke_test(archive):
    """Unpack the .skill somewhere else and run its engine offline."""
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
            skill_mds = [n for n in names if n.endswith("SKILL.md")]
            if len(skill_mds) != 1 or skill_mds[0].count("/") != 1:
                raise ValueError("%s: needs exactly one SKILL.md at <name>/SKILL.md (found %s)" % (archive, skill_mds))
            zf.extractall(tmp)
        top = skill_mds[0].split("/")[0]
        launcher = os.path.join(tmp, top, "fin.py")
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        env["FINDESK_NO_CACHE"] = "1"
        for args, expect in ((["--version"], "finance-desk "), (["payoff", "long call 100 5", "short call 110 2"], "max profit")):
            r = subprocess.run([sys.executable, "-I", launcher] + args, cwd=tmp, env=env,
                               capture_output=True, text=True, timeout=60)
            if r.returncode != 0 or expect not in r.stdout:
                raise RuntimeError("%s: %s failed: %s %s" % (archive, " ".join(args), r.stdout, r.stderr))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    ap.add_argument("--no-test", action="store_true", help="skip running each package's engine")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    built = []
    for entry in sorted(os.listdir(SKILLS)):
        d = os.path.join(SKILLS, entry)
        if os.path.isfile(os.path.join(d, "SKILL.md")):
            name, _, archive = build_one(d, a.out)
            if not a.no_test:
                smoke_test(archive)
            built.append((name, archive))
            print("built %-20s %s (%d KB)" % (name, archive, (os.path.getsize(archive) + 1023) // 1024))
    if not built:
        raise SystemExit("no skills found in %s" % SKILLS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
