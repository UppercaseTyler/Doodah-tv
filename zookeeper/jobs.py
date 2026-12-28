"""Run one bounded editor operation without putting camera URLs in argv."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


class WorkerJob:
    def __init__(self, action, value):
        env = os.environ.copy()
        if getattr(sys, "frozen", False):
            env["ZOOKEEPER_EXECUTABLE"] = sys.executable
            command = [sys.executable, "--worker"]
        else:
            env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
            command = [sys.executable, "-m", "zookeeper.worker"]
        self.started = time.monotonic()
        self.deadline = self.started + (45 if action == "preview" else 15)
        self.output = tempfile.TemporaryFile()
        self.process = None
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=self.output,
                                            stderr=subprocess.DEVNULL, start_new_session=True, env=env)
            with self.process.stdin as pipe:
                pipe.write(json.dumps([action, value]).encode())
        except Exception:
            self.stop()
            raise

    def poll(self):
        code = self.process.poll()
        if code is None and time.monotonic() < self.deadline:
            return None
        try:
            self.output.seek(0)
            return code, self.output.read() if code == 0 else b""
        finally:
            self.stop()

    def stop(self):
        if self.process and self.process.poll() is None:
            if os.name == "posix":
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                self.process.kill()
            self.process.wait(timeout=2)
        self.output.close()
