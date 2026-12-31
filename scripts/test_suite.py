"""Small offline regression entrypoint. Release CI still runs full unittest discovery."""
from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SMOKE = (
    "tests.unit.test_skill_manifest",
    "tests.unit.test_release_workflow",
    "tests.unit.test_package_layout",
    "tests.unit.test_structure_contract",
    "tests.unit.test_drama",
    "tests.unit.test_visual_gate_regressions",
    "tests.unit.test_web_qc_sampling",
    "tests.unit.test_web_delivery_projection",
    "tests.unit.test_test_suite",
)
RESEARCH = {
    "src/ai_studio/cli/identity_study.py",
    "scripts/identity-study.ps1",
    "examples/identity-study/README.md",
    "examples/identity-study/cases.json",
}
TEST_PATH = re.compile(r"tests/(unit|integration)/test_[A-Za-z0-9_]+\.py")


def module(path):
    return path[:-3].replace("/", ".")


def modules(root, profile):
    groups = ("unit",) if profile == "unit" else ("unit", "integration")
    return sorted(module(p.relative_to(root).as_posix())
                  for group in groups for p in (root / "tests" / group).glob("test_*.py")
                  if p.is_file())


def git_paths(root, base):
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args],
                              check=True, capture_output=True).stdout

    resolved = git("rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode("ascii").strip()
    git("merge-base", "--is-ancestor", resolved, "HEAD")
    if git("ls-files", "--unmerged", "-z"):
        raise ValueError("unmerged index; resolve merge before narrowing")
    if git("rev-parse", "--show-prefix").strip():
        raise ValueError("run from the repository root")
    common = ("diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", "--no-textconv")
    # Keep all three views even when a staged change is cancelled in worktree.
    records = [git(*common, resolved, "HEAD", "--"), git(*common, "--cached", "HEAD", "--"),
               git(*common, "--"), git("ls-files", "--others", "--exclude-standard", "-z")]
    paths = {p for data in records for p in data.decode("utf-8").split("\0") if p}
    return sorted(paths), resolved


def reused_test(root, path):
    """Shared test fixtures may be imported by a different module; don't narrow those."""
    name = Path(path).stem
    qualified = module(path)
    for other in (root / "tests").rglob("*.py"):
        if other == root / path:
            continue
        tree = ast.parse(other.read_bytes(), filename=str(other))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(alias.name.endswith("." + name) or alias.name == name for alias in node.names):
                    return True
            elif isinstance(node, ast.ImportFrom):
                if node.module == name or (node.module or "").endswith("." + name) or any(alias.name == name for alias in node.names):
                    return True
            elif isinstance(node, ast.Call):
                # Catch literal dynamic imports as well as direct imports.
                fn = node.func
                if (getattr(fn, "id", "") == "__import__" or getattr(fn, "attr", "") == "import_module"):
                    if any(isinstance(arg, ast.Constant) and arg.value in (qualified, name) for arg in node.args):
                        return True
    return False


def plan(root, profile, base="HEAD"):
    if profile == "changed":
        try:
            paths, resolved = git_paths(root, base)
            return select_changed(root, paths, resolved)
        except (OSError, ValueError, subprocess.CalledProcessError, SyntaxError) as exc:
            return fallback(root, [], base, "git/path analysis failed: " + type(exc).__name__ + (f": {exc}" if isinstance(exc, ValueError) else ""))
    return {"requested": profile, "effective": profile, "base": None, "paths": [],
            "modules": list(SMOKE) if profile == "smoke" else modules(root, profile),
            "reasons": ["explicit " + profile + " profile"]}


def fallback(root, paths, base, reason):
    return {"requested": "changed", "effective": "full", "base": base, "paths": sorted(set(paths)),
            "modules": modules(root, "full"), "reasons": [reason]}


def select_changed(root, paths, base):
    selected, reasons = set(SMOKE), ["always include smoke"]
    for path in sorted(set(paths)):
        p = root / path
        if not p.is_file() or p.is_symlink():
            return fallback(root, paths, base, f"{path}: absent, deleted or non-regular path")
        if path in RESEARCH:
            selected.add("tests.integration.test_identity_study")
            reasons.append(f"{path}: isolated research")
        elif (path.startswith("src/ai_studio/web/static/") and p.suffix == ".css") or path in {
                "tests/unit/test_web_frontend.mjs", "tests/unit/test_workbench_shots.mjs",
                "tests/unit/test_studio_display_hierarchy.mjs"}:
            selected.update(("tests.unit.test_web_frontend", "tests.integration.test_web_workbench"))
            reasons.append(f"{path}: workbench presentation")
        elif path == "README.md" or (path.startswith("docs/") and path.endswith(".md")):
            reasons.append(f"{path}: documentation, smoke")
        elif TEST_PATH.fullmatch(path):
            if reused_test(root, path):
                return fallback(root, paths, base, f"{path}: reused test fixture")
            selected.add(module(path))
            reasons.append(f"{path}: direct test module")
        else:
            return fallback(root, paths, base, f"{path}: shared, high-risk or unrecognized path")
    missing = selected - set(modules(root, "full"))
    if missing:
        return fallback(root, paths, base, "selected module missing: " + ", ".join(sorted(missing)))
    return {"requested": "changed", "effective": "changed", "base": base, "paths": sorted(set(paths)),
            "modules": sorted(selected), "reasons": reasons}


def load_suite(root, selection):
    loader = unittest.TestLoader()
    effective = selection["effective"]
    if effective in ("unit", "full"):
        suite = loader.discover(str(root / "tests" / ("unit" if effective == "unit" else "")),
                                top_level_dir=str(root / "tests"))
    else:
        suite = loader.loadTestsFromNames(selection["modules"])
    if loader.errors:
        raise ValueError("test discovery failed:\n" + "\n".join(loader.errors))
    return suite


def run_suite(suite, all_timings=False):
    count = suite.countTestCases()
    if not count:
        print("Refusing to report success for an empty suite", file=sys.stderr)
        return 2

    class TimedResult(unittest.TextTestResult):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.timings = {}
            self.previous = None

        def startTest(self, test):
            name = type(test).__module__
            if all_timings and self.previous is not None and name != self.previous:
                n, seconds = self.timings[self.previous]
                print(f"Module completed: {self.previous} {n} tests {seconds:.3f}s ({self.testsRun}/{count})", flush=True)
            self.previous = name
            super().startTest(test)
            self.started = time.monotonic()

        def stopTest(self, test):
            name = type(test).__module__
            n, seconds = self.timings.get(name, (0, 0.0))
            self.timings[name] = (n + 1, seconds + time.monotonic() - self.started)
            super().stopTest(test)

    start = time.monotonic()
    result = unittest.TextTestRunner(verbosity=1, resultclass=TimedResult).run(suite)
    elapsed = time.monotonic() - start
    if all_timings and result.previous is not None:
        n, seconds = result.timings[result.previous]
        print(f"Module completed: {result.previous} {n} tests {seconds:.3f}s ({result.testsRun}/{count})")
    groups = {}
    for name, (n, seconds) in result.timings.items():
        group = name.removeprefix("tests.").split(".", 1)[0]
        group = group if group in ("unit", "integration") else "other"
        total, duration = groups.get(group, (0, 0.0))
        groups[group] = total + n, duration + seconds
    for group, (n, seconds) in sorted(groups.items()):
        print(f"Layer time: {group} {n} tests {seconds:.3f}s")
    for name, (n, seconds) in sorted(result.timings.items(), key=lambda item: -item[1][1])[:10]:
        print(f"Module time: {name} {n} tests {seconds:.3f}s")
    print(f"Executed {result.testsRun}/{count} tests in {elapsed:.3f}s", flush=True)
    return int(not result.wasSuccessful())


def manifest_preflight(root):
    """Check portable Skill hashes before discovering or running expensive tests."""
    print("Preflight: Skill manifest and versions (read-only)", flush=True)
    try:
        result = subprocess.run([sys.executable, "-B", str(root / "scripts/sync_versions.py"), "--check"],
                                cwd=root)
    except OSError as exc:
        print(f"Skill preflight could not run: {exc}", file=sys.stderr)
        return 2
    if result.returncode:
        print("Skill preflight failed; no regression tests were started.", file=sys.stderr)
        return 2
    return 0

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("smoke", "changed", "unit", "full"))
    parser.add_argument("--base", help="changed only: explicit ancestor commit (default HEAD)")
    parser.add_argument("--list", action="store_true", help="show selected modules and count without running")
    parser.add_argument("--timings", action="store_true", help="show completion and elapsed test time for every module")
    args = parser.parse_args(argv)
    if args.base is not None and args.profile != "changed":
        parser.error("--base is only supported for changed")
    os.chdir(ROOT)
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]
    if not args.list and manifest_preflight(ROOT):
        return 2
    selection = plan(ROOT, args.profile, args.base if args.base is not None else "HEAD")
    print(f"Profile: {selection['requested']} -> {selection['effective']}", flush=True)
    if selection["base"] is not None:
        print(f"Git base: {selection['base']}")
    for path in selection["paths"]:
        print(f"Changed: {path}")
    for reason in selection["reasons"]:
        print(f"Reason: {reason}")
    for name in selection["modules"]:
        print(f"Module: {name}")
    try:
        suite = load_suite(ROOT, selection)
    except (OSError, ValueError, ImportError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    count = suite.countTestCases()
    print(f"Selected {count} tests", flush=True)
    if not count:
        return 2
    return 0 if args.list else run_suite(suite, args.timings)


if __name__ == "__main__":
    raise SystemExit(main())
