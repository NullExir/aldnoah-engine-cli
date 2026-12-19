# ae_cli.py
"""Aldnoah Engine command line (no GUI).

    python ae_cli.py status
    python ae_cli.py install-folder "C:\\Games\\Warriors All-Stars"
    python ae_cli.py swap --target 19 --source 31 --apply
    python ae_cli.py edit --set "19,119:Param 7=100" --name "my test" --apply
    python ae_cli.py mod disable "my test"

Run ``python ae_cli.py <command> --help`` for the options of each command.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    from Aldnoah_Logic import aldnoah_cli
except ImportError as exc:  # tkinter / Pillow are imported by the shared Aldnoah modules
    sys.exit(f"error: could not import Aldnoah Engine ({exc}).\nThe CLI needs the same Python that runs main.pyw: tkinter and Pillow must be installed.")

if __name__ == "__main__":
    sys.exit(aldnoah_cli.main())
