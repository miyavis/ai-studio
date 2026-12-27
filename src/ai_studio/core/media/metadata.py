"""Small per-thread cache of decoded properties, never media bytes or approvals."""
from threading import local

_local = local()


def measured(key, measure):
    """Callers must hash the current bytes and include all decoding options in key."""
    if not hasattr(_local, "values"):
        _local.values = {}
    values = _local.values
    if key not in values:
        result = measure()
        if len(values) >= 512:
            values.clear()
        values[key] = result
    return values[key]
