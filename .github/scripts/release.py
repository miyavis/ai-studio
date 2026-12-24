"""Publish a new stable version from main, or recover an explicitly pushed tag.

The CI job is a prerequisite. Existing tags/releases are immutable; no force push,
duplicate release or implicit edit. All GitHub work runs through one release job.
"""
import os
import re
import subprocess
import tempfile
from pathlib import Path

_VERSION = r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
_TAG = re.compile(rf"v?({_VERSION})")
_HEADING = re.compile(rf"^##\s+\[({_VERSION})\][^\n]*$", re.M)
_SHA = re.compile(r"[a-f0-9]{40}")


def version(tag):
    match = _TAG.fullmatch(tag)
    if not match:
        raise ValueError("Invalid stable version: " + tag)
    return tuple(map(int, match.group(1).split(".")))


def sections(text):
    matches = list(_HEADING.finditer(text))
    if not matches:
        raise ValueError("No stable version section in CHANGELOG.md")
    result = {}
    for i, match in enumerate(matches):
        key = match.group(1)
        if key in result:
            raise ValueError("Duplicate version section: " + key)
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[match.end():end].strip()
        if not body:
            raise ValueError("Empty release notes for " + key)
        result[key] = body + "\n"
    return result


def parse_remote_refs(output):
    main, tags = None, set()
    for line in output.splitlines():
        sha, ref = line.split()
        if not _SHA.fullmatch(sha):
            raise ValueError("Unexpected remote ref")
        if ref == "refs/heads/main":
            main = sha
        elif ref.startswith("refs/tags/") and _TAG.fullmatch(ref[10:]):
            tags.add(ref[10:])
    return main, tags


def plan_release(*, event, ref_type, ref_name, input_tag, head, remote_main, tags, text):
    """Pure release selection for offline regression tests."""
    notes = sections(text)
    tags = set(tags)
    stable_versions = {version(tag) for tag in tags if _TAG.fullmatch(tag)}
    if event == "push" and ref_type == "branch":
        if ref_name != "main" or remote_main != head:
            return {"action": "skip", "reason": "Not the current main commit"}
        tag = next(iter(notes))
        new_version = version(tag)
        if stable_versions and new_version <= max(stable_versions):
            return {"action": "skip", "reason": "Version is already tagged or older"}
        return {"action": "create", "tag": tag, "notes": notes[tag]}
    if event == "workflow_dispatch":
        tag = input_tag
    elif event == "push" and ref_type == "tag":
        tag = ref_name
    else:
        return {"action": "skip", "reason": "Unsupported trigger"}
    version(tag)
    if tag not in tags:
        raise ValueError("Tag does not already exist; main creates new versions")
    if tag.removeprefix("v") not in notes:
        raise ValueError("Missing selected version in tagged CHANGELOG")
    return {"action": "existing", "tag": tag, "notes": notes[tag.removeprefix("v")]}


def call(*args):
    return subprocess.check_output(args, text=True).strip()


def remote_refs():
    return parse_remote_refs(call("git", "ls-remote", "--refs", "origin", "refs/heads/main", "refs/tags/*"))


def publish(plan, head):
    if plan["action"] == "skip":
        print(plan["reason"])
        return
    tag = plan["tag"]
    if plan["action"] == "create":
        current_head, tags = remote_refs()
        stable = [version(t) for t in tags]
        if current_head != head or stable and version(tag) <= max(stable):
            print("Newer main or equivalent/newer tag appeared; skip")
            return
        # No force, so a competing tag on a different commit cannot be replaced.
        call("git", "push", "origin", f"{head}:refs/tags/{tag}")
    # Check the exact remote target, even for annotated tags. Never release a different SHA.
    actual = call("git", "rev-parse", f"refs/tags/{tag}^{{commit}}") if plan["action"] == "existing" else head
    if actual != head:
        raise RuntimeError("Tag does not identify the tested commit")
    # Verify the remote ref as well (with annotated-tag peeling).
    lines = call("git", "ls-remote", "origin", f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}").splitlines()
    target = {}
    for line in lines:
        digest, ref = line.split()
        target[ref] = digest
    if target.get(f"refs/tags/{tag}^{{}}", target.get(f"refs/tags/{tag}")) != head:
        raise RuntimeError("Remote tag does not identify the tested commit")
    existing = subprocess.run(["gh", "release", "view", tag, "--json", "url,isDraft"],
                              capture_output=True, text=True)
    if existing.returncode == 0:
        print("Release already exists; no edits performed.")
        return
    # A failed lookup may be transient; create itself is non-overwriting.
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "release-notes.md"
        path.write_text(plan["notes"], encoding="utf-8")
        call("gh", "release", "create", tag, "--verify-tag", "--title", tag, "--notes-file", str(path))
    print("Published release:", tag)


def main():
    head = call("git", "rev-parse", "HEAD")
    if not _SHA.fullmatch(head):
        raise ValueError("Invalid checkout commit")
    remote_main, tags = remote_refs()
    plan = plan_release(event=os.environ["EVENT"], ref_type=os.environ["REF_TYPE"],
                        ref_name=os.environ["REF_NAME"], input_tag=os.environ.get("INPUT_TAG", ""),
                        head=head, remote_main=remote_main, tags=tags,
                        text=Path("CHANGELOG.md").read_text(encoding="utf-8"))
    publish(plan, head)


if __name__ == "__main__":
    main()
