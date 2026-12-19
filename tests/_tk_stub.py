"""Install a throw-away tkinter stand-in when the real tkinter is missing.

Only meant for headless CI / sandboxes. The CLI never opens a window, but several Aldnoah modules
import tkinter at module level, so importing them needs *something* named tkinter.
"""
import sys
import types


def install_if_missing() -> bool:
    try:
        import tkinter  # noqa: F401
        return False
    except ImportError:
        pass

    class _Anything:
        def __init__(self, *a, **k):
            pass

        def __getattr__(self, name):
            return _Anything()

        def __call__(self, *a, **k):
            return _Anything()

    class _StubModule(types.ModuleType):
        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            cls = type(name, (_Anything,), {})
            setattr(self, name, cls)
            return cls

    for mod_name in ("tkinter", "tkinter.ttk", "tkinter.filedialog", "tkinter.messagebox", "tkinter.font", "tkinter.simpledialog"):
        sys.modules[mod_name] = _StubModule(mod_name)
    sys.modules["tkinter"].ttk = sys.modules["tkinter.ttk"]
    sys.modules["tkinter"].filedialog = sys.modules["tkinter.filedialog"]
    sys.modules["tkinter"].messagebox = sys.modules["tkinter.messagebox"]
    return True
