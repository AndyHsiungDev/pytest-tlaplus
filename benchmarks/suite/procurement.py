"""Purchase order application code that the benchmark suite observes."""

from dataclasses import dataclass


@dataclass
class Limits:
    max_lines: int
    quantity: int
    required: int


class PurchaseOrder:
    def __init__(self, limits: Limits):
        self.limits = limits
        self.status = "draft"
        self.lines = 0
        self.approvals = 0
        self.received = 0
        self.billed = 0

    @property
    def ordered(self) -> int:
        return self.lines * self.limits.quantity

    def snapshot(self) -> dict:
        return dict(status=self.status, lines=self.lines, approvals=self.approvals,
                    received=self.received, billed=self.billed)

    def available(self) -> list[str]:
        """Operations whose guards hold, in a stable order for seeded walks."""
        status = self.status
        guards = {
            "add_line": status == "draft" and self.lines < self.limits.max_lines,
            "remove_line": status == "draft" and self.lines > 0,
            "submit": status == "draft" and self.lines > 0,
            "approve": status == "submitted",
            "reject": status == "submitted",
            "revise": status == "rejected",
            "place": status == "approved",
            "receive": status == "ordered" and self.received < self.ordered,
            "bill": status == "ordered" and self.billed < self.received,
            "close": status == "ordered" and self.billed == self.ordered,
            "cancel": status in ("draft", "submitted", "rejected"),
        }
        return [name for name, enabled in guards.items() if enabled]

    def add_line(self):
        self.lines += 1

    def remove_line(self):
        self.lines -= 1

    def submit(self):
        self.status = "submitted"

    def approve(self):
        self.approvals += 1
        if self.approvals == self.limits.required:
            self.status = "approved"

    def reject(self):
        self.status = "rejected"

    def revise(self):
        self.status = "draft"
        self.approvals = 0

    def place(self):
        self.status = "ordered"

    def receive(self):
        self.received += 1

    def bill(self):
        self.billed += 1

    def close(self):
        self.status = "closed"

    def cancel(self):
        self.status = "cancelled"


OPERATIONS = ("add_line", "remove_line", "submit", "approve", "reject", "revise",
              "place", "receive", "bill", "close", "cancel")
