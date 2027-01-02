"""Python programs that a test starts find this on PYTHONPATH and load it by themselves: they get the same guard."""
import importlib.util
import os

if os.environ.get("RESUME_FORGE_REAL_FILES"):
    _spec = importlib.util.spec_from_file_location("real_files", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "real_files.py"))
    _module = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_module)
    _module.install()
