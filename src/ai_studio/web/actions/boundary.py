"""Strict project-local optional-path checks for observation."""
from __future__ import annotations


from ai_studio.web.reads import paths


def checked_optional(root, relative, *, directory=False):
    """Reject existing aliases and project boundaries; an absent output is OK."""
    rel = paths.relative(relative, authored=True)
    parts = rel.split('/')
    parent = root
    for idx, part in enumerate(parts):
        parent /= part
        try:
            paths._info(parent, directory=directory or idx < len(parts) - 1)
        except FileNotFoundError:
            # An existing symlink to a missing target is already rejected by lstat.
            return root.joinpath(*parts)
        if (directory or idx < len(parts) - 1) and (
                (parent / 'project.json').exists() or (parent / 'project.json').is_symlink()):
            raise paths.ReadBoundary('操作路径属于另一份嵌套工程')
    return parent
