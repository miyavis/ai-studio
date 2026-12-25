"""Constrain workbench native requests to the selected loopback instance."""
from contextlib import contextmanager

from ai_studio.core.comfy.transport import scoped_loopback_transport


@contextmanager
def native_loopback_transport():
    from .monitor import _selected_endpoint

    with scoped_loopback_transport(_selected_endpoint()):
        yield
