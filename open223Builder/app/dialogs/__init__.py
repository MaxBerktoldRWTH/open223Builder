"""Dialogs and dialog-like windows (Qt).

Compatibility: the former module ``open223Builder.app.dialogs`` is now ``app.dialogs.add_dialogs``;
``from open223Builder.app.dialogs import AddDatapointDialog`` still works through ``__getattr__``.
"""


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    import importlib
    try:
        return importlib.import_module(f"{__name__}.{name}")     # a submodule not imported yet
    except ModuleNotFoundError:
        pass
    add_dialogs = importlib.import_module(f"{__name__}.add_dialogs")
    try:
        return getattr(add_dialogs, name)
    except AttributeError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
