"""Bounded process-local receipts for approvals and feedback. No client-supplied plan."""

from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from time import monotonic

from backend.agent.conversation import Snapshot
from backend.agent.intent import Intent
from backend.models import Run


@dataclass(frozen=True)
class Receipt:
    run: Run
    intent: Intent | None = None
    statements: tuple[tuple[str, str], ...] = ()
    previous: Snapshot | None = None


class Receipts:
    def __init__(self, capacity: int = 256, ttl: float = 1800):
        self.capacity, self.ttl = capacity, ttl
        self._items: OrderedDict[str, tuple[float, Receipt]] = OrderedDict()
        self._lock = Lock()

    def save(self, receipt: Receipt):
        with self._lock:
            self._items[receipt.run.id] = (monotonic() + self.ttl, receipt)
            self._items.move_to_end(receipt.run.id)
            while len(self._items) > self.capacity:
                self._items.popitem(last=False)

    def get(self, run_id: str, *, approve: bool = False) -> Receipt:
        with self._lock:
            item = self._items.get(run_id)
            if not item or item[0] <= monotonic():
                self._items.pop(run_id, None)
                raise LookupError("查询记录已过期，请重新运行。")
            receipt = item[1]
            if approve:
                if receipt.run.status != "pending":
                    raise LookupError("该查询没有待确认的计划。")
                del self._items[run_id]
            return receipt
