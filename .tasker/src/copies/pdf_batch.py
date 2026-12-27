"""One local, supervised Docling process per invocation. No cross-batch cache."""

from contextlib import contextmanager
from contextvars import ContextVar
import gc
import time
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

from .store import atomic, canonical, read, require, safe, validated_runtime_settings

current = ContextVar("pdf_batch", default=None)


@contextmanager
def scope(names):
    if current.get() is not None or sum(str(n).lower().endswith(".pdf") for n in names) < 2:
        yield
        return
    batch = Batch()
    token = current.set(batch)
    try:
        yield
    finally:
        current.reset(token)
        batch.close()


class Batch:
    """The coordinator sends one short stage identifier at a time over a private pipe."""

    process = None

    def close(self, force=False):
        p = self.process
        if p is None:
            return
        self.process = None
        try:
            try:
                p.stdin.close()
            except BrokenPipeError:
                pass
            if not force:
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if p.poll() is None:
                import psutil

                try:
                    for child in psutil.Process(p.pid).children(recursive=True):
                        try:
                            child.kill()
                        except psutil.NoSuchProcess:
                            pass
                except psutil.NoSuchProcess:
                    pass
                p.kill()
            p.wait()
            self.output.close()
            self.journal.write(canonical(dict(source=self.output.source, worker_exit=p.returncode)) + "\n")
            self.journal.close()
            self.tmp.cleanup()

    def request(self, activity, stage, settings, deadline, diagnostic, source, runtime, env):
        from .core import WorkerOutput, monitor_child, profile

        key = (activity, runtime, profile(settings), settings)
        if self.process is not None and (self.key != key or self.process.poll() is not None):
            self.close()
        journal = diagnostic.open("a", encoding="utf8")
        try:
            if self.process is None:
                self.tmp = tempfile.TemporaryDirectory(
                    dir=safe(activity, activity / ".runtime"), ignore_cleanup_errors=True
                )
                home = Path(self.tmp.name)
                for k in ("TEMP", "TMP", "TMPDIR", "SQLITE_TMPDIR"):
                    env[k] = str(home)
                env.update(HF_HOME=str(home / "hf"), XDG_CACHE_HOME=str(home / "cache"))
                cmd = [
                    str(runtime["python"]),
                    "-B",
                    "-u",
                    str(Path(__file__).resolve().parents[2] / "copies.py"),
                    "_pdf_batch",
                ]
                self.interpreter = None
                self.key = key
                self.process = subprocess.Popen(
                    cmd,
                    cwd=home,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                )
                self.output = WorkerOutput(self.process.stdout, journal, source)
            else:
                self.output.drain()
                self.journal.close()
                self.output.journal = journal
                self.output.source = source
            self.journal = journal
            nonce = uuid.uuid4().hex
            receipt = Path(self.tmp.name) / nonce
            p = self.process
            p.stdin.write(f"{stage.name} {nonce}\n".encode("ascii"))
            p.stdin.flush()
            monitor_child(p, self.output, activity, settings, deadline, receipt)
            require(p.poll() is None and receipt.exists(), "PDF worker stopped. Inspect " + diagnostic.name)
            ack = read(safe(activity, receipt))
            # Windows virtual environments may launch the interpreter as a child.
            # Check direct ownership with the OS, then pin that interpreter for this batch.
            if os.name == "nt" and ack["pid"] != p.pid:
                import psutil

                try:
                    owned = psutil.Process(ack["pid"]).ppid() == p.pid
                except psutil.Error:
                    owned = False
                require(owned, "Unrelated PDF worker")
            else:
                require(ack["pid"] == p.pid, "Unexpected PDF worker")
            ack["launcher_pid"] = p.pid
            require(
                ack["nonce"] == nonce
                and ack["stage"] == stage.name
                and self.interpreter in (None, ack["pid"]),
                "Wrong PDF response",
            )
            self.interpreter = ack["pid"]
            receipt.unlink()
            journal.write(canonical(dict(source=source, pdf_batch=ack)) + "\n")
            journal.flush()
        except BaseException:
            try:
                self.close(force=True)
            finally:
                journal.close()
            raise


def serve():
    from .pdf import make_processor
    from .convert import run

    home = Path.cwd()
    root = home.parent / "staging"
    runtime = validated_runtime_settings()
    processor = None
    pipeline = None
    converter_key = uuid.uuid4().hex
    pipeline_key = None
    for line in sys.stdin.buffer:
        started = time.monotonic()
        stage_id, nonce = line.decode("ascii").split()
        require(
            len(stage_id) == 28
            and len(nonce) == 32
            and all(c in "0123456789abcdef" for c in stage_id + nonce),
            "Bad request",
        )
        stage = safe(root, root / stage_id)
        request = safe(stage, stage / "request.json")
        data = read(request)
        require(
            Path(data["source"]) == safe(stage, stage / "source.pdf")
            and Path(data["stage"]) == stage
            and Path(data["root"]) == runtime["asset_root"],
            "Invalid PDF stage",
        )
        temp = safe(stage, stage / "temp")
        for k in ("TEMP", "TMP", "TMPDIR", "SQLITE_TMPDIR"):
            os.environ[k] = str(temp)
        tempfile.tempdir = str(temp)
        os.chdir(stage)
        try:
            if processor is None:
                processor = make_processor(data)
            run(data, processor)
            active = list(processor.initialized_pipelines.values())
            require(len(active) <= 1, "Unexpected pipeline change")
            if active:
                require(pipeline is None or pipeline is active[0], "PDF pipeline was replaced")
                if pipeline is None:
                    pipeline_key = uuid.uuid4().hex
                pipeline = active[0]
        finally:
            gc.collect()
            os.chdir(home)
            tempfile.tempdir = str(home)
        for k in ("TEMP", "TMP", "TMPDIR", "SQLITE_TMPDIR"):
            os.environ[k] = str(home)
        atomic(
            home / nonce,
            dict(
                stage=stage_id,
                nonce=nonce,
                pid=os.getpid(),
                converter=converter_key,
                seconds=time.monotonic() - started,
                pipeline=pipeline_key,
            ),
        )
