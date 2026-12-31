"""Synchronize release documentation and the portable director manifest."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
NUMBER = r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}"


def document(text, version, path):
    if path.name == "SKILL.md":
        header, sep, body = text.partition("\n---\n")
        if not sep or not header.startswith("---\n"):
            raise ValueError(f"Missing front matter: {path}")
        lines = header.splitlines()
        indices = [i for i, line in enumerate(lines) if line.startswith("metadata:")]
        if not indices:
            indices.append(len(lines))
            lines.append("metadata:")
        if len(indices) != 1 or lines[indices[0]].rstrip() != "metadata:":
            raise ValueError(f"Expected one block-style metadata mapping: {path}")
        start = indices[0] + 1
        end = start
        while end < len(lines) and (not lines[end].strip() or lines[end].startswith((" ", "#"))):
            end += 1
        block = lines[start:end]
        indent = " " * min((len(line) - len(line.lstrip(" ")) for line in block
                            if line.strip() and not line.lstrip().startswith("#")), default=2)
        fields = {"version": version}
        if path.parent.name != "ai-studio-director":
            fields["parent"] = "ai-studio-director"
        for key, value in fields.items():
            block = [line for line in block if not line.startswith(f"{indent}{key}:")]
            block.insert(0, f'{indent}{key}: "{value}"')
        return "\n".join(lines[:start] + block + lines[end:]) + sep + body
    banner = f"> 适用于 AI Studio {version}"
    text, n = re.subn(r"^(# .+)(?:\n\n> 适用于 AI Studio [^\n]*)?",
                      rf"\1\n\n{banner}", text, count=1, flags=re.M)
    if not n:
        raise ValueError(f"Missing title: {path}")
    return text


def sync(root, write=False, tag=None):
    config = (root / "pyproject.toml").read_text(encoding="utf-8")
    project = config.partition("[project]\n")[2].split("\n[", 1)[0]
    versions = re.findall(rf'^version\s*=\s*"({NUMBER})"\s*$', project, re.M)
    log = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    headings = re.findall(rf"^##\s+\[({NUMBER})\]", log, re.M)
    if len(versions) != 1 or versions != headings[:1]:
        raise ValueError("project.version must match the first stable CHANGELOG heading")
    version = versions[0]
    if tag is not None and tag not in (version, "v" + version):
        raise ValueError(f"Tag {tag!r} does not match {version}")

    skill = root / "docs/ai-studio-director"
    manifest = skill / "manifest.json"
    data = json.loads(manifest.read_bytes())
    # Discover portable documentation, retaining explicit external source mappings.
    package = {}
    for path in sorted(skill.rglob("*")):
        if path == manifest or path.is_dir():
            continue
        name = path.relative_to(skill).as_posix()
        if (not path.resolve().is_relative_to(skill.resolve()) or path.is_symlink()
                or "secret" in name.casefold()
                or any(part.startswith(".") for part in path.relative_to(skill).parts)
                or not (name in {"LICENSE", "NOTICE"} or path.suffix == ".md"
                        or name.startswith("examples/") and path.suffix == ".json")):
            raise ValueError(f"Unsupported Skill file: {name}")
        package[name] = None
    data["package_files_sha256"] = package
    sources = data["source_sha256"]
    prefix = skill.relative_to(root).as_posix() + "/"
    for name in list(sources):
        if name.startswith(prefix) and name[len(prefix):] not in package:
            del sources[name]
    for name in package:
        if name.endswith(".md"):
            sources.setdefault(prefix + name, None)
    changes = {}
    links = 0
    for path in [root / "README.md", *root.glob("docs/**/*.md"), *root.glob("examples/**/README.md")]:
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()) or "secret" in path.name.casefold():
            raise ValueError(f"Unsupported document path: {path}")
        old = path.read_text(encoding="utf-8")
        new = document(old, version, path)
        if new != old:
            changes[path] = new.encode()
        if path.is_relative_to(skill):
            for link in re.findall(r"\[[^\]]*\]\(([^)]+)\)", new):
                if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:|^#", link):
                    continue
                target = (path.parent / unquote(link.split("#", 1)[0])).resolve()
                if not target.is_relative_to(skill.resolve()) or not target.exists():
                    raise ValueError(f"Broken relative link in {path}: {link}")
                links += 1

    data.update(source_version=version, relative_links_verified=links)
    for base, key in ((root, "source_sha256"), (skill, "package_files_sha256")):
        for name in data[key]:
            path = base / name
            if not path.resolve().is_relative_to(base.resolve()):
                raise ValueError(f"Invalid manifest path: {name}")
            content = changes[path] if path in changes else path.read_bytes()
            data[key][name] = hashlib.sha256(content).hexdigest()
    if data != json.loads(manifest.read_bytes()):
        changes[manifest] = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()
    if changes and not write:
        raise ValueError("Run scripts/sync_versions.py --write: " +
                         ", ".join(str(p.relative_to(root)) for p in changes))
    for path, payload in changes.items():
        path.write_bytes(payload)
    return version


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true", help="Read-only check (default)")
    parser.add_argument("--tag")
    args = parser.parse_args()
    try:
        print(sync(ROOT, args.write, args.tag))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
