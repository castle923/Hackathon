import io
import json
from pathlib import Path
import runpy
import sys
import unittest


PROFILE = Path(__file__).resolve().parent
sys.path.insert(0, str(PROFILE.parent))
from demo_files import FILES, FIRST_CANDIDATE


@unittest.skipUnless(sys.platform == "linux", "Linux 프로파일")
class ProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = runpy.run_path(str(PROFILE / "verify"))
        cls.profile["isolate_supervisor"]()

    def test_independent_checks_pass_fixture_and_find_missing_diagnostics(self):
        checks = self.profile["suite"](FILES)
        self.assertTrue(all(checks.values()), checks)
        checks = self.profile["suite"](FIRST_CANDIDATE)
        self.assertEqual({name for name, passed in checks.items() if not passed},
                         {"mixed_exclusion", "reversed_exclusion"})

    def test_traversal_and_path_collision_rejected_before_materialization(self):
        for file in ("../escape.py", "sub/file.py", "SUMMARY_CLI.py", "/tmp/escape.py", "a\\b.py"):
            files = {"summary_cli.py": "", "sub": "", file: ""}
            with self.subTest(file=file), self.assertRaises(ValueError):
                self.profile["read_files"](io.BytesIO(json.dumps(files).encode()))

    def test_child_cannot_access_parent_output_or_spawn(self):
        code = """import os
try:
    os.stat(f'/proc/{os.getppid()}/fd/1')
except PermissionError:
    print('supervisor descriptor denied')
try:
    child = os.fork()
except BlockingIOError:
    print('process creation denied')
else:
    if child == 0:
        os._exit(4)
    os.waitpid(child, 0)
"""
        status, stdout, stderr = self.profile["run_case"]({"summary_cli.py": code}, None)
        self.assertEqual((status, stdout.splitlines(), stderr),
                         (0, ["supervisor descriptor denied", "process creation denied"], ""))

    def test_oversized_output_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "출력이 한도"):
            self.profile["run_case"]({"summary_cli.py": "print('x' * 40_000)"}, None)


if __name__ == "__main__":
    unittest.main()
