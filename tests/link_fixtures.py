"""Real filesystem links for temporary offline projects."""
import os
from pathlib import Path


def linked_path(link, target, *, fixed_file=False):
    """Prefer symlinks. Only Windows privilege denial permits an alternative."""
    target = Path(target).resolve(strict=True)
    directory = target.is_dir()
    try:
        link.symlink_to(target, target_is_directory=directory)
        return link
    except OSError as exc:
        if os.name != "nt" or exc.winerror != 1314:
            raise

    if fixed_file:
        # The reader separately rejects multiple links to a fixed file name.
        link.hardlink_to(target)
        return link

    # A junction exercises the same reparse-point check without admin rights.
    import _winapi
    folder = target if directory else target.parent
    if link.resolve().is_relative_to(folder):
        raise ValueError("A junction must not point back into its own ancestors")
    _winapi.CreateJunction(str(folder), str(link))
    return link if directory else link / target.name
