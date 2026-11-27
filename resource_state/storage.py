"""One atomic JSON file in AstrBot's plugin data directory."""

import asyncio
import copy
import json
import os


class JsonStorage:
    def __init__(self, path):
        self.path = path
        self.lock = asyncio.Lock()

    async def load(self):
        def read():
            if not self.path.exists():
                return None
            with self.path.open(encoding="utf-8") as stream:
                return json.load(stream)

        return await asyncio.to_thread(read)

    async def save(self, state):
        value = copy.deepcopy(state)

        def write():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(value, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)

        async with self.lock:
            task = asyncio.create_task(asyncio.to_thread(write))
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                # Let the atomic replace finish before plugin termination returns.
                await task
                raise
