"""Shared workbench write preflight before dispatching older core entry points."""
from __future__ import annotations

from pathlib import Path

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


def preflight_mutation(root: Path, action_type: str, *, project=None):
    """Reuse workbench read constraints before any project-local core writes."""
    root = paths.root_dir(root)
    paths.checked(root, 'project.json')
    if project is None:
        project, _ = paths.document(root, 'project.json')
    from ai_studio.web.reads.model import _GROUPS, _declared

    authored = _declared(project)
    if len(authored) > 4096:
        raise paths.ReadBoundary('声明的工程输入路径超过枚举上限')
    for rel in authored:
        checked_optional(root, rel)

    ledger_groups = set()
    if action_type.startswith(('production_', 'edit_', 'storyboard_', 'director_')):
        ledger_groups |= {'quality', 'asset_tasks', 'production', 'storyboard'}
    if action_type.startswith(('music_', 'production_', 'storyboard_', 'director_')) or action_type.startswith('edit_music_'):
        ledger_groups |= {'music', 'music_timeline', 'music_analysis'}
    if action_type.startswith('analysis_'):
        ledger_groups |= {'music', 'music_timeline', 'music_analysis'}
    if action_type.startswith(('soundtrack_', 'production_', 'director_', 'edit_music_')) or action_type == 'edit_soundtrack':
        ledger_groups |= {'soundtrack'}
    if action_type.startswith('postprocess_'):
        ledger_groups |= {'postprocess', 'production'}
    if action_type.startswith('asset_'):
        ledger_groups.add('asset_tasks')
    if action_type.startswith('quality_'):
        ledger_groups |= {'quality', 'storyboard'}

    for group in sorted(ledger_groups):
        _check_tree(root, _GROUPS[group])
    # Check the native registry lock and the web work claim, even if this
    # action otherwise does not need to inspect their historical receipts.
    for lock in ('output/asset_tasks/registry/claim.lock', 'output/workbench/jobs/claim.lock'):
        checked_optional(root, lock)
    if action_type.startswith(('quality_', 'storyboard_', 'production_', 'edit_')):
        _check_tree(root, [('output/review/images', True), ('output/review/tails', True),
                           ('output/review/videos', True), ('output/tts', True),
                           ('output/previs', True), ('output/director', True)])
        shots = project.get('shots')
        legacy = [project.get('character_ref_image')]
        if isinstance(shots, list):
            legacy += [item.get('visual_ref_image') for item in shots if isinstance(item, dict)]
        for value in legacy:
            if value:
                # Do not allow the legacy renderer's repo-relative or absolute fallback.
                location = checked_optional(root, paths.relative(value, authored=True))
                if location != root / value or not location.is_file():
                    raise paths.ReadBoundary('旧版参考图缺失或不在允许的工程范围')
    return root


def _check_tree(root, sources):
    for rel, is_dir in sources:
        checked_optional(root, rel, directory=is_dir)
    for name, _ in paths.check_evidence(root, sources):
        if name.casefold().endswith('/project.json'):
            raise paths.ReadBoundary('工作台账本或媒体目录内包含另一份嵌套工程')
