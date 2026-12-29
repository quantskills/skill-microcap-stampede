"""Check the published subset against local QuantStudio receipts without network access."""
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
TAG = "v1.1.1"
EXAMPLES = ROOT / "examples"
RUNS = {"verify": "sample_out", "daily": "daily", "shock": "shock"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def sha(data):
    return hashlib.sha256(data).hexdigest()


def check_receipts():
    manifest = {}
    checked = 0
    for name, folder in RUNS.items():
        path = ROOT / "platform_evidence" / "quantstudio" / name
        rec = json.loads((path / "receipt.json").read_bytes())
        require(rec["ok"] and rec["execution"]["exitCode"] == 0, name)
        require(rec["installed"]["assetId"] == "skill-microcap-stampede", name)
        excerpt = (path / "session-excerpt.jsonl").read_bytes()
        require(sha(excerpt) == rec["stored"]["excerpt_sha256"], name)
        session, binding = map(json.loads, excerpt.splitlines())
        require(session["id"] == rec["session"]["sessionId"], name)
        require(binding["data"] == rec["session"]["binding"], name)
        require(binding["data"]["treeDigest"] == rec["installed"]["treeDigest"], name)
        if not manifest:
            manifest = rec["source_sha256"]
        require(manifest == rec["source_sha256"], name)
        files = rec["output_sha256"]
        require({x["file"]: x["sha256"] for x in rec["web"]["results"]
                 if x["httpStatus"] == 200} == files, name)
        outputs = [p for p in (EXAMPLES / folder).iterdir() if p.is_file()]
        require(len(outputs) == (9 if name == "verify" else 3), folder)
        for example in outputs:
            require(sha(example.read_bytes()) == files[example.name], str(example))
            checked += 1

    paths = git("ls-tree", "-r", "--name-only", TAG).decode().splitlines()
    require(len(paths) == 24 and set(paths) == set(manifest), TAG)
    for path in paths:
        original = git("show", f"{TAG}:{path}")
        require(sha(original) == manifest[path], path)
        current = (ROOT / path).read_bytes()
        if path == "SKILL.md":
            require(current.split(b"```json qsh-form", 1)[1].split(b"```", 1)[0] ==
                    original.split(b"```json qsh-form", 1)[1].split(b"```", 1)[0], "qsh-form")
        elif path not in {"README.md", "README.en.md"}:
            require(current == original, path)
    print(f"Verified {len(paths)} tagged source files, {len(RUNS)} receipts, {checked} public outputs.")


def rows(name):
    with (EXAMPLES / "sample_out" / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def check_returns():
    nav = rows("nav.csv")
    require(len(nav) == 724, "session count")
    dates = [r["date"] for r in nav]
    require(dates == sorted(set(dates)), "date order")
    count = 0
    for r in rows("windows.csv"):
        rule = r["rule"]
        start, end = dates.index(r["start"]), dates.index(r["end"])
        prior = float(nav[start-1][rule]) if start else 1.0
        peak, drawdown = prior, 0.0
        for day in nav[start:end+1]:
            value = float(day[rule])
            peak = max(peak, value)
            drawdown = min(drawdown, value / peak - 1)
        require(end - start + 1 == int(r["days"]), r["window"])
        require(math.isclose(value / prior - 1, float(r["return"]), abs_tol=1e-9), rule)
        require(math.isclose(drawdown, float(r["mdd"]), abs_tol=1e-9), rule)
        count += 1
    events = [r for r in rows("red_windows.csv") if int(r["days"]) == 10]
    require(len(events) == 18, "complete red windows")
    require(all((float(r["worst"]) > -.06) == (r["status"] == "误报") for r in events),
            "red window labels")
    require(sum(r["status"] == "误报" for r in events) == 11, "false alarms")
    print(f"Verified {len(nav)} sessions, {count} return and drawdown comparisons, 11/18 false alarms.")


if __name__ == "__main__":
    check_receipts()
    check_returns()
