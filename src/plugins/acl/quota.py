"""Daily quota, cooldown, and command-wide rolling rate limits."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .database import RATE_WINDOW_SECONDS, quota_clock, transaction

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True, slots=True)
class QuotaResult:
    allowed: bool
    message: str | None = None
    used: int = 0
    limit: int = 0
    remaining: int = 0


def evaluate_quota(
    path: Path,
    *,
    command: str,
    user_id: int,
    daily_limit: int,
    cooldown: float,
    per_minute: int,
    unlimited: bool,
    reserve: bool,
) -> QuotaResult:
    """Worker-thread transaction. Return usage *before* a successful reservation."""
    if unlimited and per_minute <= 0:
        return QuotaResult(allowed=True, remaining=-1)

    with transaction(path, write=reserve) as db:
        # Sample once after acquiring the writer lock, including at UTC midnight.
        now, day = quota_clock()
        count, last_ts = 0, 0.0
        if unlimited:
            daily_limit = 0
        else:
            row = db.execute(
                """SELECT count, last_ts FROM quota_usage
                   WHERE day = ? AND command = ? AND user_id = ?""",
                (day, command, user_id),
            ).fetchone()
            if row:
                count, last_ts = row

        remaining = max(daily_limit - count, 0) if daily_limit > 0 else -1
        if cooldown > 0 and last_ts > 0 and now - last_ts < cooldown:
            wait = int(cooldown - (now - last_ts)) + 1
            return QuotaResult(
                allowed=False,
                message=f"/{command} 冷却中，请 {wait} 秒后再试",
                used=count,
                limit=daily_limit,
                remaining=remaining,
            )
        if remaining == 0:
            return QuotaResult(
                allowed=False,
                message=(
                    f"今日 /{command} 额度已用完（{count}/{daily_limit}），UTC 零点重置"
                ),
                used=count,
                limit=daily_limit,
                remaining=0,
            )

        # Superusers skip personal limits but participate in the same window.
        if per_minute > 0:
            start = now - RATE_WINDOW_SECONDS
            used = db.execute(
                """SELECT count(*) FROM rate_limit_events
                   WHERE command = ? AND ts > ? AND ts <= ?""",
                (command, start, now),
            ).fetchone()[0]
            if used >= per_minute:
                return QuotaResult(
                    allowed=False,
                    message=(
                        f"/{command} 每分钟请求已达上限（{used}/{per_minute}），"
                        "请稍后再试"
                    ),
                    used=count,
                    limit=daily_limit,
                    remaining=remaining,
                )
            if reserve:
                db.execute(
                    "DELETE FROM rate_limit_events WHERE command = ? AND ts <= ?",
                    (command, start),
                )
                db.execute(
                    "INSERT INTO rate_limit_events VALUES (?, ?)", (command, now)
                )

        if reserve and not unlimited:
            db.execute("DELETE FROM quota_usage WHERE day < ?", (day,))
            db.execute(
                "INSERT OR REPLACE INTO quota_usage VALUES (?, ?, ?, ?, ?)",
                (day, command, user_id, count + 1, now),
            )
        return QuotaResult(
            allowed=True, used=count, limit=daily_limit, remaining=remaining
        )
