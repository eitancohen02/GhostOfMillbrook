"""JSON Lines run log: one file per run, one entry per line, flushed as it goes."""

import json
import threading
from datetime import datetime
from pathlib import Path

KINDS = {
    "event", "perceive", "wake", "think", "message", "tool",
    "model", "decide", "person", "memory", "error",
}


class RunLog:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d-%H-%M")
        path = folder / f"run-{stamp}.jsonl"
        n = 2
        while path.exists():  # two runs in the same minute keep separate files
            path = folder / f"run-{stamp}-{n}.jsonl"
            n += 1
        self.path = path
        self._file = open(path, "w", encoding="utf-8")
        self._lock = threading.Lock()
        self.turn = 0
        self.clock = ""
        self.listeners = []  # callables that receive each entry (e.g. console echo)

    def write(self, kind: str, who: str, text: str, **details) -> dict:
        if kind not in KINDS:
            raise ValueError(f"unknown log kind: {kind}")
        entry = {
            "time": datetime.now().strftime("%H:%M:%S"),
            "turn": self.turn,
            "clock": self.clock,
            "kind": kind,
            "who": who,
            "text": text,
            **details,
        }
        with self._lock:
            self._file.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self._file.flush()
        for listener in self.listeners:
            listener(entry)
        return entry

    def close(self):
        with self._lock:
            self._file.close()
