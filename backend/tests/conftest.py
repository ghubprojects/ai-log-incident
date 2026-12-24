"""Tiện ích và giả lập dùng chung cho bộ kiểm thử tự động."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class InMemoryPipeline:
    """Giả lập pipeline Redis trong bộ nhớ để kiểm thử không cần mạng."""

    def __init__(self, store: InMemoryRedis) -> None:
        self._store = store
        self._ops: list[tuple[str, tuple[Any, ...]]] = []

    def hincrby(self, key: str, field: str, amount: int = 1) -> InMemoryPipeline:
        self._ops.append(("hincrby", (key, field, amount)))
        return self

    def sadd(self, key: str, member: str) -> InMemoryPipeline:
        self._ops.append(("sadd", (key, member)))
        return self

    def expire(self, key: str, ttl: int) -> InMemoryPipeline:
        self._ops.append(("expire", (key, ttl)))
        return self

    def hgetall(self, key: str) -> InMemoryPipeline:
        self._ops.append(("hgetall", (key,)))
        return self

    def smembers(self, key: str) -> InMemoryPipeline:
        self._ops.append(("smembers", (key,)))
        return self

    def execute(self) -> list[Any]:
        results = [getattr(self._store, name)(*args) for name, args in self._ops]
        self._ops.clear()
        return results


class InMemoryRedis:
    """Giả lập tối giản Redis client phục vụ kiểm thử đơn vị và tích hợp."""

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.sets: dict[str, set[str]] = {}
        self.ttls: dict[str, int] = {}

    def pipeline(self) -> InMemoryPipeline:
        return InMemoryPipeline(self)

    def hincrby(self, key: str, field: str, amount: int = 1) -> int:
        bucket = self.hashes.setdefault(key, {})
        new_val = int(bucket.get(field, "0")) + amount
        bucket[field] = str(new_val)
        return new_val

    def sadd(self, key: str, member: str) -> int:
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.add(member)
        return len(bucket) - before

    def expire(self, key: str, ttl: int) -> bool:
        self.ttls[key] = ttl
        return True

    def hgetall(self, key: str) -> dict[str, str]:
        return dict(self.hashes.get(key, {}))

    def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    def ping(self) -> bool:
        return True


def load_simulator_module() -> Any:
    """Nạp mô-đun `simulator/generate_logs.py` phục vụ kiểm thử."""
    script_path = PROJECT_ROOT / "simulator" / "generate_logs.py"
    spec = importlib.util.spec_from_file_location("simulator_generate_logs", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_simulator_generator() -> Any:
    """Trả về hàm `generate_log_records` từ bộ sinh log giả lập."""
    return load_simulator_module().generate_log_records
