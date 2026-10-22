"""自动登录的退避。连续拒绝后暂停，避免把错误密码打到锁号。"""

from __future__ import annotations


class RetryPolicy:
    def __init__(
        self,
        *,
        base: float = 5,
        factor: float = 2,
        cap: float = 300,
        reject_limit: int = 3,
        pause: float = 900,
    ) -> None:
        self.base = base
        self.factor = factor
        self.cap = cap
        self.reject_limit = reject_limit
        self.pause = pause
        self.network_failures = 0
        self.rejections = 0
        self.paused_until = 0.0

    def note_success(self) -> None:
        self.network_failures = 0
        self.rejections = 0
        self.paused_until = 0.0

    def note_rejection(self, now: float) -> None:
        self.rejections += 1
        self.network_failures = 0
        if self.rejections >= self.reject_limit:
            self.paused_until = now + self.pause

    def note_network_failure(self) -> None:
        self.network_failures += 1

    def network_delay(self) -> float:
        step = max(0, self.network_failures - 1)
        return min(self.cap, self.base * (self.factor ** step))

    def is_paused(self, now: float) -> bool:
        return now < self.paused_until

    def remaining_pause(self, now: float) -> float:
        return max(0.0, self.paused_until - now)
