def __getattr__(name):
    """Load the GUI only when it is asked for (``from Aldnoah_Logic import Core_Tools``), so command line tools stay light."""
    if name == "Core_Tools":
        from .aldnoah_gui import Core_Tools

        return Core_Tools
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
