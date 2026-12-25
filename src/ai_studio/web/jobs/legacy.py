"""Historical workbench receipt helper. Old still generation is disabled."""

from ai_studio.core.asset_tasks.ledger import storage
from . import records


def launch_marker(root, start):
    """Represent a previously launched receipt for legacy history/migration tests."""
    storage.publish(root, records.job_prefix(start["job_id"]) + "/launch.json",
                    storage.encoded({"legacy_launch": True}),
                    guard=lambda: records.require_revision(root, start["action"]))


if __name__ == "__main__":
    raise SystemExit("旧版图片生成已停用，请使用 ai_studio.cli.production 导演台。")
