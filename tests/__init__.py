"""Test package. The exec log of every Blender the tests start goes to a temp folder, never to the user's real log
folder (logging stays on, so that path is exercised). An explicit VIBEBLEND_LOG_DIR wins."""
import atexit
import os
import shutil
import tempfile

if "VIBEBLEND_LOG_DIR" not in os.environ:
    os.environ["VIBEBLEND_LOG_DIR"] = tempfile.mkdtemp(prefix="vb_testlog_")
    atexit.register(shutil.rmtree, os.environ["VIBEBLEND_LOG_DIR"], ignore_errors=True)
