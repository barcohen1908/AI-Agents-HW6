import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "Inventory_Agent_Colab.ipynb"


class StandaloneNotebookTests(unittest.TestCase):
    def test_notebook_is_current_and_output_free(self):
        result = subprocess.run([sys.executable, "-B", str(ROOT / "build_notebook.py"), "--check"],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
        self.assertEqual((notebook["nbformat"], notebook["nbformat_minor"]), (4, 5))
        self.assertEqual(len({cell["id"] for cell in notebook["cells"]}), len(notebook["cells"]))
        for cell in notebook["cells"]:
            if cell["cell_type"] == "code":
                self.assertIsNone(cell["execution_count"])
                self.assertEqual(cell["outputs"], [])
                compile("".join(cell["source"]), cell["id"], "exec")

    def test_inline_graph_with_scripted_model_in_isolated_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            (target / NOTEBOOK.name).write_bytes(NOTEBOOK.read_bytes())
            worker = ROOT / "tests" / "standalone_notebook_worker.py"
            (target / worker.name).write_bytes(worker.read_bytes())
            environment = os.environ.copy()
            environment["PYTHONPATH"] = os.pathsep.join(
                entry for entry in environment.get("PYTHONPATH", "").split(os.pathsep)
                if entry and Path(entry).resolve() != ROOT
            )
            # The child has the notebook and harness, but no project Python modules or credentials.
            for secret in ("OPENAI_API_KEY", "OPENAI_MODEL", "SUPABASE_URL", "SUPABASE_KEY", "SUPABASE_DB_URI",
                           "SUPABASE_DB_URL", "TEST_DATABASE_URL"):
                environment.pop(secret, None)
            result = subprocess.run([sys.executable, "-B", worker.name], cwd=target, env=environment,
                                    capture_output=True, text=True, timeout=30, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Inline graph checks passed", result.stdout)
