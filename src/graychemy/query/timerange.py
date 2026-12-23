"""Validate relative lookback durations and absolute UTC search intervals."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True, slots=True)
class RelativeRange:
    """Store a lookback duration resolved when execution begins.

    Attributes:
        duration: Positive interval ending at the execution start time.

    Raises:
        ValueError: The duration is zero or negative.
    """

    duration: timedelta

    def __post_init__(self) -> None:
        """Check that the lookback interval extends into the past.

        Raises:
            ValueError: The duration is zero or negative.
        """
        if self.duration <= timedelta(0):
            raise ValueError("last() requires a positive duration")


@dataclass(frozen=True, slots=True)
class AbsoluteRange:
    """Store a fixed search interval normalized to UTC.

    Attributes:
        start: Timezone-aware beginning of the interval.
        end: Timezone-aware end, strictly after start.

    Raises:
        ValueError: An endpoint is naive or the interval is empty or reversed.
    """

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        """Normalize endpoints to UTC and check their chronological order.

        Raises:
            ValueError: Either endpoint is naive or the start is not before the end.
        """
        if self.start.utcoffset() is None or self.end.utcoffset() is None:
            raise ValueError("between() requires timezone-aware datetimes")
        object.__setattr__(self, "start", self.start.astimezone(UTC))
        object.__setattr__(self, "end", self.end.astimezone(UTC))
        if self.start >= self.end:
            raise ValueError("between() requires start before end")


type TimeRange = RelativeRange | AbsoluteRange
