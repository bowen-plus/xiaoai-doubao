import io
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import local_tutor as tutor


class LocalTutorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "progress.json"

    def test_mastery_and_privacy_across_restarts(self):
        for _ in range(3):
            tutor.record(self.path, "english", True, True)
        self.assertEqual(tutor.load_progress(self.path)["english"]["level"], 1)
        tutor.record(self.path, "english", False, True)
        self.assertEqual(tutor.load_progress(self.path)["english"]["level"], 1)
        tutor.record(self.path, "english", False, False)
        data = tutor.load_progress(self.path)
        self.assertEqual(data["english"], {"level": 0, "streak": 0, "tried": 5, "independent": 3})
        self.assertEqual(data["math"], tutor.initial()["math"])
        self.assertEqual(json.loads(self.path.read_text()), {"version": 1, "skills": data})

    def test_invalid_progress_recovers(self):
        for contents in (b"{", b"null", b"\xff", b'{"version": 1, "skills": {}}'):
            self.path.write_bytes(contents)
            self.assertEqual(tutor.current_progress(self.path), (tutor.initial(), False))
            tutor.record(self.path, "reading", True, True)
            self.assertEqual(tutor.load_progress(self.path)["reading"]["tried"], 1)

    def test_concurrent_sessions_preserve_counts(self):
        code = ('from pathlib import Path\nimport sys, local_tutor\n'
                'for i in range(5): local_tutor.record(Path(sys.argv[1]), "math", True, True)')
        processes = [subprocess.Popen([sys.executable, "-c", code, str(self.path)],
                                      cwd=Path(tutor.__file__).parent) for _ in range(3)]
        for p in processes:
            self.assertEqual(p.wait(timeout=25), 0)
        self.assertEqual(tutor.load_progress(self.path)["math"]["independent"], 15)

    def test_lessons_have_three_distinct_answers(self):
        for seed in range(20):
            rng = random.Random(seed)
            for skill in tutor.SUBJECTS:
                for level in range(len(tutor.LEVELS)):
                    card = tutor.choose_question(skill, level, set(), rng)
                    self.assertEqual(len(set((card.answer,) + card.others)), 3)
                    self.assertTrue(card.hint and card.why)

    def test_hint_retry_and_exit(self):
        rng = random.Random(0)
        rng.shuffle = lambda choices: None
        inp = ["1", "2", "8", "2", "1", "0"]
        with patch("builtins.input", side_effect=inp), redirect_stdout(io.StringIO()) as output:
            tutor.do_practice(self.path, Mock(), rng)
        self.assertIn("再试一次", output.getvalue())
        self.assertIn("刚才试过", output.getvalue())
        self.assertIn("答对了", output.getvalue())
        self.assertEqual(tutor.load_progress(self.path)["english"]["tried"], 1)
        self.assertEqual(tutor.load_progress(self.path)["english"]["independent"], 0)

    def test_full_mixed_session(self):
        rng = random.Random(20)
        rng.shuffle = lambda choices: None
        with patch("builtins.input", side_effect=["4"] + ["1"] * 5), redirect_stdout(io.StringIO()) as output:
            tutor.do_practice(self.path, Mock(), rng)
        data = tutor.load_progress(self.path)
        self.assertEqual(sum(v["tried"] for v in data.values()), 5)
        self.assertTrue(all(v["tried"] for v in data.values()))
        self.assertIn("完成啦", output.getvalue())


if __name__ == "__main__":
    unittest.main()
