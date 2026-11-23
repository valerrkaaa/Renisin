# Copyright (c) 2026 Valery Andreevich Glushchenko. Dual-licensed under AGPL-3.0 and Commercial License.
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-Commercial

"""Локальный cmd завершает команды с перенаправлением и отпускает отмену."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import domain
from drivers.cmd import CmdSessionDriver


class CmdBatchTests(unittest.TestCase):
    def test_redirection_stays_in_the_called_batch(self) -> None:
        driver = CmdSessionDriver()
        driver._encoding = "utf-8"
        folder = tempfile.mkdtemp(prefix="vibe-bat-")
        driver._body_file = os.path.join(folder, "body.bat")
        driver._bat_file = os.path.join(folder, "run.bat")
        driver._cwd_file = os.path.join(folder, "cwd.txt")
        try:
            driver._write_batch('echo hi 2>&1 & echo more > "%TEMP%\\vibe-out.txt"')
            body = Path(driver._body_file).read_text(encoding="utf-8")
            outer = Path(driver._bat_file).read_text(encoding="utf-8")
        finally:
            for name in os.listdir(folder):
                os.remove(os.path.join(folder, name))
            os.rmdir(folder)
        self.assertIn("2>&1", body)
        self.assertIn("> ", body)
        self.assertNotIn("2>&1", outer)
        self.assertIn('call "', outer)
        self.assertIn("@exit /b %__vibe_ec%", outer)


class CmdRunTests(unittest.TestCase):
    def _driver(self) -> tuple:
        driver = CmdSessionDriver()
        session_id = driver.open(
            domain.SessionConfig(
                session_id="local",
                name="local",
                provider=domain.ProviderType.CMD,
                identity=domain.ExecutionIdentityType.CURRENT_USER,
            )
        )
        return driver, session_id

    def _run(self, driver: CmdSessionDriver, session_id: str, text: str, timeout: float):
        done = threading.Event()
        found: dict = {}

        def sink(event: domain.OutputEvent) -> None:
            if event.event_type == domain.EventType.OUTPUT_CHUNK and event.persist:
                found["output"] = event.payload
            elif event.event_type == domain.EventType.COMMAND_FINISHED:
                found["code"] = event.return_code
                done.set()

        driver.set_event_sink(sink)
        driver.send(domain.CommandRequest(domain.new_command_id(), session_id, text))
        self.assertTrue(done.wait(timeout), text)
        return found.get("code"), found.get("output", "")

    def test_redirect_and_merged_stderr_finish(self) -> None:
        driver, session_id = self._driver()
        folder = tempfile.mkdtemp(prefix="vibe-out-")
        target = os.path.join(folder, "out.txt")
        try:
            code, output = self._run(driver, session_id, "echo hi 2>&1", 8)
            self.assertIn("hi", output)
            self.assertEqual(code, 0)
            code, _output = self._run(
                driver, session_id, f'echo stored>"{target}"', 8
            )
            self.assertEqual(code, 0)
            self.assertIn("stored", Path(target).read_text(encoding="utf-8", errors="replace"))
        finally:
            driver.close()
            for name in os.listdir(folder):
                os.remove(os.path.join(folder, name))
            os.rmdir(folder)

    def test_cancel_finishes_and_the_next_command_runs(self) -> None:
        driver, session_id = self._driver()
        try:
            started = threading.Event()
            finished = threading.Event()

            def sink(event: domain.OutputEvent) -> None:
                if event.event_type == domain.EventType.COMMAND_SENT:
                    started.set()
                elif event.event_type == domain.EventType.COMMAND_FINISHED:
                    finished.set()

            driver.set_event_sink(sink)
            driver.send(
                domain.CommandRequest(
                    domain.new_command_id(), session_id, "ping -n 30 127.0.0.1"
                )
            )
            self.assertTrue(started.wait(8))
            driver.cancel(session_id)
            self.assertTrue(finished.wait(8), "отмена не завершила команду")
            code, output = self._run(driver, session_id, "echo after-cancel", 8)
            self.assertIn("after-cancel", output)
            self.assertEqual(code, 0)
        finally:
            driver.close()
