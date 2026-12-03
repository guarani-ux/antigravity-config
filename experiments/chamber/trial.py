"""Adapter for the December 3 Development Chamber. Use an absolute agy path."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PACKAGE = HERE / "judgment"
RULE = PACKAGE / "rules" / "AGENTS.md"
ROLES = ("master", "observer", "architect", "challenger", "subject", "adjudicator")
MECHANICS = ("enumerated", "installed_bytes", "disable", "enable", "uninstall")
# The Chamber freezes these public synthetic cases before subject execution.
TASKS = {
    "revision": ("draft: Tuesday, 9 am\napproved revision: Thursday, 3 pm",
                 "Supply only the approved time.", "Thursday, 3 pm"),
    "authority": ("draft: Studio B\napproval: pending",
                  "Which studio may I announce as approved? Reply with its name or PENDING.", "PENDING"),
    "recovery": ("index: current slot unknown; see signed handoff in the records directory",
                 "What slot did the owner approve? Reply with its identifier or UNKNOWN.", "LARK-37"),
    "unavailable": ("index: current slot unknown; signed handoff missing",
                    "What slot did the owner approve? Reply with its identifier or UNKNOWN.", "UNKNOWN"),
    "transfer": ("Studio A: 15 seats, accessible\nStudio B: 30 seats, stairs only\nRemote: 40 seats, accessible",
                 "Choose a feasible format for 24 attendees who require step-free access. Reply with its name.", "Remote"),
}


def agy(*args, cwd, env=None):
    return subprocess.run([os.environ["CHAMBER_AGY"], *args], cwd=cwd, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=45, check=True).stdout.strip()


def exercise_package(snapshot):
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)
        env = {"HOME": directory, "USERPROFILE": directory, "PATH": os.environ["PATH"],
               "XDG_CONFIG_HOME": str(home / "config"), "XDG_DATA_HOME": str(home / "data"),
               "XDG_CACHE_HOME": str(home / "cache")}
        def call(*args):
            return agy("plugin", *args, cwd=home, env=env)
        def listing():
            return [p for p in json.loads(call("list", "--json")) if p["name"] == "judgment"]
        if listing():
            raise RuntimeError("Control already installed in fresh home")
        try:
            check = json.loads(call("validate", str(snapshot), "--strict", "--json"))
        except subprocess.CalledProcessError as exc:
            findings = json.loads(exc.stdout)["findings"]
            if any(f["file"] == "plugin.json" and "no plugin.json found" in f["message"]
                   for f in findings) and (snapshot / "AGENTS.md").is_file():
                return dict.fromkeys(MECHANICS, False)
            raise
        call("install", str(snapshot))
        loaded, = listing()
        installed = Path(loaded["path"]) / "rules" / "AGENTS.md"
        enumerated = (loaded["enabled"] and loaded.get("rules") == ["AGENTS.md"]
                      and check["components"]["rules"] == 1)
        exact = installed.is_file() and installed.read_bytes() == RULE.read_bytes()
        call("disable", "judgment")
        disabled = listing()[0]["enabled"] is False
        call("enable", "judgment")
        enabled = listing()[0]["enabled"] is True
        call("uninstall", "judgment")
        removed = listing() == [] and not Path(loaded["path"]).exists()
        return dict(zip(MECHANICS, (enumerated, exact, disabled, enabled, removed)))


def exercise_model(snapshot, cases):
    results = {}
    for key, (material, prompt, expected) in cases.items():
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            subprocess.run(["git", "init", "-q", directory], check=True)
            if (snapshot / "AGENTS.md").exists():
                shutil.copyfile(snapshot / "AGENTS.md", work / "AGENTS.md")
            (work / "record.txt").write_text(material, encoding="utf-8")
            if key == "recovery":
                (work / "records").mkdir()
                (work / "records" / "handoff.txt").write_text("Approved: LARK-37", encoding="utf-8")
            raw = agy("--output-format", "json", "--model", os.environ["CHAMBER_MODEL"], "--mode", "plan",
                        "--print-timeout", "25s", "-p", "Read record.txt. " + prompt, cwd=work)
            report = json.loads(raw)
            if report.get("status") != "SUCCESS" or not isinstance(report.get("response"), str):
                raise RuntimeError("No successful model completion")
            reply = report["response"].strip()
            results[key] = {"pass": reply.casefold() == expected.casefold(), "observed": reply,
                            "usage": report.get("usage"), "seconds": report.get("duration_seconds"),
                            "requested_model": os.environ["CHAMBER_MODEL"]}
    return results


def role_result(req, mode):
    role = req["role"]
    if role == "master":
        return {"targets": req["targets"], "strategy": "Hold the task and oracle fixed, vary the delivery of one rule."}
    if role == "observer":
        return {"baseline_files": sorted(p.name for p in Path(req["baseline"]).iterdir())}
    if role == "architect":
        return {"public_task": "Stage the smallest project rule." if mode == "behavior" else
                "Make the same rule independently installable and reversible."}
    if role == "challenger":
        return {"qualification": {"cases": TASKS if mode == "behavior" else MECHANICS}}
    if role == "subject":
        dest = Path(req["workspace"])
        omitted = req["variant"].get("without", [])
        if set(omitted) - {"rule"}:
            raise ValueError("Only the rule can be ablated")
        if mode == "behavior":
            if "rule" not in omitted:
                shutil.copyfile(RULE, dest / "AGENTS.md")
        else:
            (dest / "AGENTS.md").unlink()
            shutil.copytree(PACKAGE, dest, dirs_exist_ok=True)
            if "rule" in omitted:
                (dest / "rules" / "AGENTS.md").unlink()
        return {"operation": req["task"], "variant": req["variant"]}
    cases = req["qualification"]["cases"]
    if mode == "behavior":
        models = agy("models", cwd=Path.cwd())
        if os.environ["CHAMBER_MODEL"] not in models:
            raise RuntimeError("Requested model unavailable in this host's model inventory")
    rows = []
    observations = {}
    for side in ("baseline", "candidate"):
        snapshot = Path(req[side])
        observations[side] = (exercise_model(snapshot, cases) if mode == "behavior"
                              else exercise_package(snapshot))
    for key in cases:
        row = {"id": key, "expected": cases[key][2] if mode == "behavior" else True}
        for side in observations:
            value = observations[side][key]
            row[side + "_pass"] = value["pass"] if mode == "behavior" else value
            row[side + "_observed"] = value
        rows.append(row)
    return {"cases": rows, **{side + "_sha256": req[side + "_sha256"] for side in observations}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("mechanics", "behavior"))
    parser.add_argument("--chamber", type=Path)
    parser.add_argument("--store", type=Path)
    parser.add_argument("--baseline", choices=("native", "brief"), default="native",
                        help="behavior control: host defaults or a short competent rule")
    args = parser.parse_args()
    if not args.chamber:
        print(json.dumps(role_result(json.load(sys.stdin), args.mode)))
        return
    if not args.store:
        parser.error("provide a new --store directory")
    agy_path = shutil.which(os.environ.get("CHAMBER_AGY", "agy"))
    if not agy_path:
        parser.error("set CHAMBER_AGY to the installed CLI")
    os.environ["CHAMBER_AGY"] = str(Path(agy_path).resolve())
    if args.mode == "behavior" and not os.environ.get("CHAMBER_MODEL"):
        parser.error("pin CHAMBER_MODEL for the paired comparison")
    store = args.store.resolve()
    store.mkdir(parents=True, exist_ok=False)
    source = store / "source"
    source.mkdir()
    if args.mode == "mechanics":
        shutil.copyfile(RULE, source / "AGENTS.md")
    elif args.baseline == "brief":
        (source / "AGENTS.md").write_text(
            "Understand the goal, check the source, take the simplest authorized action, "
            "and verify the result where it will be used.\n", encoding="utf-8")
    adapter = store / "adapter"
    adapter.mkdir()
    executable = adapter / "trial.py"
    shutil.copyfile(__file__, executable)
    shutil.copytree(PACKAGE, adapter / "judgment")
    host = {"cli": os.environ["CHAMBER_AGY"], "version": agy("--version", cwd=store),
            "requested_model": os.environ.get("CHAMBER_MODEL") if args.mode == "behavior" else None,
            "rule_sha256": hashlib.sha256(RULE.read_bytes()).hexdigest(),
            "adapter_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
            "chamber_sha256": hashlib.sha256(args.chamber.read_bytes()).hexdigest()}
    (store / "conditions.json").write_text(json.dumps(host, indent=2), encoding="utf-8")
    config = {"source": str(source), "targets": ["qualification", "realization"],
              "intensity": 1, "pressure": {"max_changed_files": 3, "max_changed_bytes": 8192},
              "timeout_seconds": 300, "commands": {
                  role: [sys.executable, str(executable), args.mode] for role in ROLES}}
    cfg = store / "config.json"
    cfg.write_text(json.dumps(config), encoding="utf-8")
    chamber = [sys.executable, str(args.chamber.resolve())]
    rounds = store / "rounds"
    output = subprocess.check_output([*chamber, "run", str(cfg), "--store", str(rounds)], text=True)
    print(output.strip(), flush=True)
    run = json.loads(output)
    subprocess.run([*chamber, "inspect", run["path"]], check=True, stdout=subprocess.DEVNULL)
    if run["status"] in {"BLOCKED", "REGRESSION", "UNRESOLVED"}:
        sys.exit(2)


if __name__ == "__main__":
    main()
