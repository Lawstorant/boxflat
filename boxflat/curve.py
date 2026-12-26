# Copyright (c) 2026, Boxflat Qt/KDE contributors
# Based on Boxflat by Tomasz Pakuła (GPL-3.0-only)
"""Validation and readback-reconciliation helpers for monotonic response curves."""

from __future__ import annotations

import math
from dataclasses import dataclass
from threading import Lock
from time import monotonic
from typing import Any, Mapping, Sequence


CURVE_POINT_COUNT = 5
CURVE_POINT_MIN = 0
CURVE_POINT_MAX = 100
DEFAULT_LINEAR_CURVE = (20, 40, 60, 80, 100)

# Response curves whose output points must be non-decreasing from 0% to 100% input.
CURVE_PREFIXES_BY_DEVICE = {
    "pedals": ("throttle-y", "brake-y", "clutch-y"),
    "handbrake": ("y",),
}


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _round_point(value: Any, lower: int = CURVE_POINT_MIN, upper: int = CURVE_POINT_MAX) -> int:
    return max(int(lower), min(int(upper), int(round(float(value)))))


def is_monotonic_curve(values: Sequence[float]) -> bool:
    """Return True when curve points never decrease as input increases."""
    numbers = [float(value) for value in values]
    return all(left <= right for left, right in zip(numbers, numbers[1:]))


def clamp_curve_point(
    values: Sequence[float],
    index: int,
    value: float,
    lower: int = CURVE_POINT_MIN,
    upper: int = CURVE_POINT_MAX,
) -> int:
    """Clamp one curve point so it stays between its immediate neighbors."""
    if not 0 <= index < len(values):
        raise IndexError("curve point index out of range")

    current = [_round_point(point, lower, upper) for point in values]
    candidate = _round_point(value, lower, upper)
    low = max(lower, current[index - 1] if index > 0 else lower)
    high = min(upper, current[index + 1] if index + 1 < len(current) else upper)

    if low > high:
        current = normalize_monotonic_curve(current, lower, upper)
        low = max(lower, current[index - 1] if index > 0 else lower)
        high = min(upper, current[index + 1] if index + 1 < len(current) else upper)

    return max(low, min(high, candidate))


def normalize_monotonic_curve(
    values: Sequence[float],
    lower: int = CURVE_POINT_MIN,
    upper: int = CURVE_POINT_MAX,
) -> list[int]:
    """Return rounded, bounded, non-decreasing curve points.

    Walking backwards and lowering any point that exceeds the next one repairs
    corruptions such as ``[66, 40, 60, 80, 100]`` into ``[40, 40, 60, 80, 100]``
    while preserving valid points after the violation.
    """
    result = [_round_point(value, lower, upper) for value in values]
    for index in range(len(result) - 2, -1, -1):
        if result[index] > result[index + 1]:
            result[index] = result[index + 1]
    return result


def sanitize_preset_curve_settings(
    device: str,
    settings: Mapping[str, Any],
    current_curves: Mapping[str, Sequence[float]] | None = None,
) -> dict[str, Any]:
    """Repair non-monotonic or invalid response curve values before writing a preset."""
    if not isinstance(settings, Mapping):
        return settings  # type: ignore[return-value]

    prefixes = CURVE_PREFIXES_BY_DEVICE.get(device)
    if not prefixes:
        return dict(settings)

    result = dict(settings)
    for prefix in prefixes:
        keys = [f"{prefix}{index}" for index in range(1, CURVE_POINT_COUNT + 1)]
        for key in keys:
            if key in result and not _is_number(result[key]):
                result.pop(key)

        present = [(key, result[key]) for key in keys if key in result]
        if not present:
            continue

        if len(present) < CURVE_POINT_COUNT and current_curves and prefix in current_curves:
            current = list(current_curves[prefix])
            if len(current) == CURVE_POINT_COUNT and all(_is_number(value) for value in current):
                merged = [
                    result[key] if key in result else current[index]
                    for index, key in enumerate(keys)
                ]
                values = [int(round(float(value))) for value in merged]
                repaired = normalize_monotonic_curve(values)
                for key, old_value, new_value in zip(keys, values, repaired):
                    if new_value != old_value:
                        result[key] = new_value
                continue

        values = [int(round(float(value))) for _, value in present]
        repaired = normalize_monotonic_curve(values)
        for (key, _original), old_value, new_value in zip(present, values, repaired):
            if new_value != old_value:
                result[key] = new_value
    return result


@dataclass(frozen=True)
class CurveReadResult:
    """Outcome of reconciling one point read back from hardware."""

    accepted: bool
    point: int
    value: int
    repaired_values: list[int] | None = None
    repair_writes: tuple[tuple[int, int], ...] = ()
    complete_values: list[int] | None = None


class CurveGuard:
    """Track intended curve values and reconcile delayed/noisy hardware readbacks.

    Protection for a live curve needs to handle more than an ordinary slider drag:
    - polling responses can arrive after a local preset/slider write and carry the
      old value; those stale responses must not overwrite or "repair" the new curve;
    - a corrupt curve should only be judged from a fresh full round of all five
      points, never from a mix of old and new poll replies;
    - malformed numeric data must be ignored instead of throwing inside the serial
      callback thread.
    """

    # Ignore delayed responses/echoes briefly after a local write. After this
    # grace period a mismatching value is accepted as the actual device state.
    _STALE_GRACE_SECONDS = 1.5

    def __init__(self, point_count: int = CURVE_POINT_COUNT, clock=monotonic) -> None:
        self._point_count = max(1, int(point_count))
        self._clock = clock
        self._lock = Lock()
        self._values: list[int | None] = [None] * self._point_count
        self._pending: dict[int, tuple[int, float]] = {}
        self._round_values: list[int | None] = [None] * self._point_count
        self._round_mask = 0

    @property
    def _full_mask(self) -> int:
        return (1 << self._point_count) - 1

    def _reset_round_unlocked(self) -> None:
        self._round_values = [None] * self._point_count
        self._round_mask = 0

    def _complete_unlocked(self) -> list[int] | None:
        if any(value is None for value in self._values):
            return None
        return [int(value) for value in self._values]

    def snapshot(self) -> list[int] | None:
        with self._lock:
            return self._complete_unlocked()

    def clamp_local_point(self, index: int, value: float, fallback_values: Sequence[float]) -> int:
        with self._lock:
            if not 0 <= index < self._point_count:
                raise IndexError("curve point index out of range")
            if all(point is not None for point in self._values):
                values = [int(point) for point in self._values]
            else:
                values = [int(round(float(point))) for point in fallback_values]
            clamped = clamp_curve_point(values, index, value)
            self._values[index] = clamped
            self._pending[index] = (clamped, self._clock())
            self._reset_round_unlocked()
            return clamped

    def apply_local_curve(self, values: Sequence[float]) -> list[int]:
        normalized = normalize_monotonic_curve(values)
        with self._lock:
            now = self._clock()
            self._values = list(normalized)
            self._pending = {
                index: (value, now) for index, value in enumerate(normalized)
            }
            self._reset_round_unlocked()
        return normalized

    def receive(self, index: int, value: Any) -> CurveReadResult:
        if not 0 <= index < self._point_count:
            return CurveReadResult(False, index, 0)

        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return CurveReadResult(False, index, 0)
        numeric_float = float(value)
        if not math.isfinite(numeric_float):
            return CurveReadResult(False, index, 0)
        if numeric_float < 0:
            # Connection manager uses -1 as an unavailable/disconnected sentinel.
            return CurveReadResult(False, index, -1)
        numeric = max(
            CURVE_POINT_MIN,
            min(CURVE_POINT_MAX, int(round(numeric_float))),
        )

        with self._lock:
            pending = self._pending.get(index)
            if pending is not None:
                expected, written_at = pending
                if numeric != expected:
                    if self._clock() - written_at < self._STALE_GRACE_SECONDS:
                        return CurveReadResult(
                            False,
                            index,
                            numeric,
                            complete_values=self._complete_unlocked(),
                        )
                    self._pending.pop(index, None)
                else:
                    self._pending.pop(index, None)

            self._values[index] = numeric
            self._round_values[index] = numeric
            self._round_mask |= 1 << index

            repaired_values: list[int] | None = None
            repair_writes: tuple[tuple[int, int], ...] = ()
            if self._round_mask == self._full_mask:
                raw_values = [int(point) for point in self._round_values]
                self._reset_round_unlocked()
                normalized = normalize_monotonic_curve(raw_values)
                if normalized != raw_values:
                    repaired_values = normalized
                    repair_writes = tuple(
                        (point, new_value)
                        for point, (old_value, new_value) in enumerate(zip(raw_values, normalized))
                        if old_value != new_value
                    )
                    self._values = list(normalized)
                    now = self._clock()
                    for point, new_value in repair_writes:
                        self._pending[point] = (new_value, now)
                else:
                    self._values = list(raw_values)

            return CurveReadResult(
                True,
                index,
                numeric,
                repaired_values=repaired_values,
                repair_writes=repair_writes,
                complete_values=self._complete_unlocked(),
            )
