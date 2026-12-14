"""Run with python -m unittest discover -s tests in the adapter environment."""

import hashlib
import json
import tempfile
import tomllib
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from roboescape.adapter import RoboEscapeAdapter, selected
from roboescape.budget import BudgetStop, Ledger
from roboescape.controller import SCHEMAS, drive, motor_task, packet, tool_result


class AdapterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_release(self):
        records = selected("full")
        self.assertEqual(len({r["id"] for r in records}), 100)
        self.assertEqual(len({r["sha256"] for r in records}), 100)
        self.assertEqual(
            Counter(r["tier"] for r in records),
            {label: 20 for label in ["basic", "easy", "medium", "hard", "pro"]},
        )
        self.assertEqual(
            [r["id"] for r in selected("parity")],
            [
                "gen-602-0000",
                "gen-631-0000",
                "gen-632-0000",
                "gen-608-0000",
                "gen-605-0000",
            ],
        )
        with self.assertRaises(ValueError):
            selected("unknown")

    def test_offline_template(self):
        row = selected("parity")[0].copy()
        raw = b"fixture: offline\n"
        row["sha256"] = hashlib.sha256(raw).hexdigest()
        yaml = self.root / row["path"]
        yaml.parent.mkdir(parents=True)
        yaml.write_bytes(raw)
        output = self.root / "output"
        adapter = RoboEscapeAdapter(output, self.root)
        with patch("roboescape.adapter.selected", return_value=[row]):
            (name,) = adapter.run()
            task = output / name
            config = tomllib.loads((task / "task.toml").read_text())
            self.assertEqual(config["metadata"]["level_sha256"], row["sha256"])
            self.assertEqual(config["metadata"]["robot_budget"], row["budget"])
            self.assertFalse(config["environment"]["allow_internet"])
            self.assertNotIn(
                "BoardController", (task / "solution/solve.sh").read_text()
            )
            self.assertEqual(
                (task / "instruction.md").read_bytes(),
                motor_task(row["budget"]).encode(),
            )
            score = task / "tests" / "score.py"
            compile(score.read_text(), str(score), "exec")
            with self.assertRaises(FileExistsError):
                adapter.run()
            yaml.write_bytes(raw + b"changed")
            with self.assertRaises(ValueError):
                adapter.run(overwrite=True)

    def test_board_controller_only_changes_reference_solution(self):
        row = next(r.copy() for r in selected("full") if r["id"] == "gen-421-0173")
        raw = b"fixture: shape-board\n"
        row["sha256"] = hashlib.sha256(raw).hexdigest()
        yaml = self.root / row["path"]
        yaml.parent.mkdir(parents=True)
        yaml.write_bytes(raw)
        output = self.root / "output"
        with patch("roboescape.adapter.selected", return_value=[row]):
            (name,) = RoboEscapeAdapter(output, self.root).run()
        task = output / name
        script = (task / "solution/solve.sh").read_text()
        self.assertIn("--only gen-421-0173 ", script)
        self.assertIn("class BoardController", script)
        code = script.split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
        compile(code, "solution/solve.sh", "exec")
        self.assertNotIn("__LEVEL__", script)
        self.assertEqual(
            (task / "environment/level/gen-421-0173.yaml").read_bytes(), raw
        )
        self.assertEqual(
            (task / "instruction.md").read_bytes(), motor_task(row["budget"]).encode()
        )
        template = Path(__file__).parents[1] / "src/roboescape/task-template"
        for rel in ("tests/test.sh", "tests/score.py"):
            expected = (template / rel).read_text()
            expected = expected.replace("__LEVEL__", row["id"])
            expected = expected.replace("__SHA256__", row["sha256"])
            expected = expected.replace("__BUDGET__", str(row["budget"]))
            self.assertEqual((task / rel).read_text(), expected)

    def test_no_privileged_tool(self):
        self.assertEqual(
            [s["name"] for s in SCHEMAS],
            ["observe", "base", "arm", "gripper", "wait", "finish", "shell"],
        )
        with self.assertRaises(ValueError):
            packet("oracle", {})
        self.assertNotIn(
            "escaped", str(tool_result({"finished": True, "escaped": True}))
        )
        with self.assertRaises(ValueError):
            tool_result({"image": "ABC", "camera_order": ["unexpected"]})

    def test_controller(self):
        steps = iter(["observe", "shell", "wait"])
        calls = []

        def request(trial, history, tools):
            name = next(steps)
            self.assertEqual(history[1]["content"], motor_task(3))
            return {
                "id": name,
                "model": "gpt-6.2-sol",
                "usage": {"input_tokens": 1200},
                "output": [
                    {
                        "type": "function_call",
                        "call_id": name,
                        "name": name,
                        "arguments": "{}",
                    }
                ],
            }

        def robot(item):
            calls.append(item["tool"])
            return {}

        self.assertEqual(
            drive("offline", motor_task(3), 3, robot, self.root, request), (3, 1)
        )
        self.assertEqual(calls, ["observe", "shell", "wait", "finish"])
        trace = (self.root / "trace.jsonl").read_bytes().splitlines()
        self.assertEqual(json.loads(trace[-1])["termination"], "tool_budget")

    def test_unknown_cost_blocks_another_request(self):
        ledger = Ledger(self.root / "test.sqlite3")
        idx = ledger.reserve("offline")
        with self.assertRaises(BudgetStop):
            ledger.reserve("concurrent")
        ledger.settle(idx, {"input_tokens": 100, "output_tokens": 1}, "sample")
        self.assertLess(ledger.total(), 0.001)
        with self.assertRaises(BudgetStop):
            ledger.settle(idx, {"input_tokens": 100, "output_tokens": 1}, "duplicate")


if __name__ == "__main__":
    unittest.main()
