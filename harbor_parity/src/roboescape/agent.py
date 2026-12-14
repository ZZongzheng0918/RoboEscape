"""Run one task with a host-side model and an isolated shell."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path

from harbor.agents.base import BaseAgent

from .budget import MODEL, UNIT, cost
from .controller import VERSION, drive
from .sandbox import LAUNCH, Shell, query

RUN = "/run/roboescape/play"


async def start_robot(execute, path):
    if not re.fullmatch(
        r"(level|data/levels/(basic|easy|medium|hard|pro))/gen-\d+-\d+\.yaml", path
    ):
        raise ValueError("Invalid level")
    await execute(LAUNCH.format(path=path))
    for _ in range(480):
        status = await execute(
            'if grep -q ROBOT_API_READY /run/roboescape/sim.log; then echo yes; elif kill -0 "$(cat /run/roboescape/pid)" 2>/dev/null; then echo wait; else echo failed; fi'
        )
        if status.strip() == "yes":
            return
        if status.strip() != "wait":
            raise RuntimeError("The robot simulator did not start")
        await asyncio.sleep(3)
    raise TimeoutError("Simulator startup")


async def episode(execute, level_path, prompt, budget, trial, folder):
    """Use the same interaction loop on both sides. No source or answer files reach the model."""
    await start_robot(execute, level_path)
    loop = asyncio.get_running_loop()
    closed = False
    shell = await asyncio.to_thread(Shell)
    motor_calls = 0

    def dispatch(record):
        nonlocal motor_calls
        if closed:
            raise RuntimeError("Trial has ended")
        if record["tool"] == "shell":
            return shell.run(record["arguments"]["command"])
        motor_calls += 1
        if motor_calls > budget or (
            motor_calls == budget and record["tool"] != "finish"
        ):
            raise ValueError("Exceeded robot budget")
        future = asyncio.run_coroutine_threadsafe(execute(query(record)), loop)
        reply = json.loads(future.result(timeout=260))
        if record["tool"] == "finish":
            if not reply.get("finished"):
                raise RuntimeError("No finish event")
            reply.pop("escaped", None)
        else:
            reply["observation_directory"] = (
                f"observations/observation-{motor_calls:03d}"
            )
            shell.observe(reply)
        return reply

    try:
        counts = await asyncio.to_thread(drive, trial, prompt, budget, dispatch, folder)
        for _ in range(120):
            if (
                await execute(
                    "test -s " + RUN + "/verdict.json && echo ready || echo wait"
                )
            ).strip() == "ready":
                return counts
            await asyncio.sleep(1)
        raise TimeoutError("No simulator verdict")
    finally:
        closed = True
        await asyncio.to_thread(shell.close)


class Sol(BaseAgent):
    @staticmethod
    def name():
        return "roboescape-responses"

    def version(self):
        return VERSION

    async def setup(self, environment):
        if self.model_name not in (MODEL, "openai/" + MODEL):
            raise ValueError("Model mismatch")
        if not os.getenv("OPENAI_API_KEY"):
            raise ValueError("Set OPENAI_API_KEY on the controller host only")

    async def run(self, instruction, environment, context):
        async def execute(command):
            res = await environment.exec(command=command, timeout_sec=245)
            if res.return_code != 0:
                raise RuntimeError("Robot service returned an error")
            return res.stdout or ""

        level = (
            await execute("cd /opt/roboescape && basename level/*.yaml .yaml")
        ).strip()
        records = json.loads(Path(__file__).with_name("levels.json").read_bytes())
        record = next(r for r in records if r["id"] == level)
        folder = Path(self.logs_dir)
        folder.mkdir(exist_ok=True, parents=True)
        robot, shell = await episode(
            execute,
            "level/" + level + ".yaml",
            instruction,
            record["budget"],
            self.session_id or level,
            folder,
        )
        log = (folder / "trace.jsonl").read_text(encoding="utf8").splitlines()
        usage = [r["usage"] for r in map(json.loads, log) if "usage" in r]
        context.n_input_tokens = sum(r["input_tokens"] for r in usage)
        context.n_cache_tokens = sum(
            r["input_tokens_details"].get("cached_tokens", 0) for r in usage
        )
        context.n_output_tokens = sum(r["output_tokens"] for r in usage)
        context.cost_usd = sum(map(cost, usage)) / UNIT
        # The simulator counts actions only after argument validation.
        actions = int(await execute("wc -l < " + RUN + "/actions.jsonl"))
        if not 0 < actions <= robot:
            raise ValueError("Inconsistent request and simulator counts")
        context.metadata = {
            "robot_calls": actions,
            "robot_requests": robot,
            "shell_calls": shell,
            "controller": "host Responses API",
        }
