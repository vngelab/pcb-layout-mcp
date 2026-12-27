"""The .mcpb package holds what the server needs to run, and nothing else.

Run from server/:  python -m unittest tests.test_package -v
"""
import importlib.util
import json
import os
import tempfile
import unittest
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
spec = importlib.util.spec_from_file_location("build_package", os.path.join(ROOT, "dev", "build_package.py"))
build_package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_package)


class PackageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.path = build_package.build(cls.folder.name)
        with zipfile.ZipFile(cls.path) as package:
            cls.files = {n: package.read(n) for n in package.namelist()}

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_what_the_server_needs_is_in(self):
        manifest = json.loads(self.files["manifest.json"])
        self.assertIn(manifest["server"]["entry_point"], self.files)
        self.assertEqual(self.path.name, "pcb-layout-mcp-%s.mcpb" % manifest["version"])
        for name in ("requirements.txt", "LICENSE", "server/main.py", "server/symbol_placement_rules.txt",
                     "server/AltiumScript/Altium_API.PrjScr", "server/SandboxScript/Sandbox.PrjScr"):
            self.assertIn(name, self.files)

    def test_every_module_of_the_server_is_in(self):
        modules = {"server/" + n for n in os.listdir(os.path.join(ROOT, "server")) if n.endswith(".py")}
        self.assertEqual(sorted(modules - set(self.files)), [])

    def test_nothing_else_is_in(self):
        top = {n.split("/")[0] for n in self.files}
        self.assertEqual(sorted(top), ["LICENSE", "manifest.json", "requirements.txt", "server",
                                       "start_server.py"])
        extra = [n for n in self.files if "/tests/" in n or "__pycache__" in n
                 or n.endswith((".pyc", ".log")) or n.endswith("config.json")]
        self.assertEqual(extra, [])

    def test_altium_scripts_have_windows_line_endings(self):
        for name, data in self.files.items():
            if name.endswith((".pas", ".PrjScr")):
                self.assertEqual(data.count(b"\n"), data.count(b"\r\n"), name)

    def test_same_files_give_the_same_package(self):
        with tempfile.TemporaryDirectory() as folder:
            again = build_package.build(folder)
            self.assertEqual(again.read_bytes(), self.path.read_bytes())


if __name__ == "__main__":
    unittest.main()
