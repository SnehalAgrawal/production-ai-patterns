"""Runs stage_units.py inside every stage, each in its own process."""

import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAGES = sorted(int(p.name.split("-")[1]) for p in (HERE.parent / "stages").glob("stage-*"))


class StageUnits(unittest.TestCase):
    def test_every_stage(self):
        for stage in STAGES:
            with self.subTest(stage=stage):
                proc = subprocess.run([sys.executable, "-I", str(HERE / "stage_units.py"), "--stage", str(stage)],
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr[-1500:])


if __name__ == "__main__":
    unittest.main()
