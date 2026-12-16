"""Temporary two-circuit control while boiler requests are wired separately."""

from dataclasses import dataclass
from math import isfinite

FLOORS = (1, 2)


@dataclass(frozen=True)
class Timing:
    temperature_age: float = 1200
    outlet_age: float = 60
    stable_request: float = 60
    priming: float = 10
    command_timeout: float = 15
    retry_delay: float = 30


@dataclass(frozen=True)
class Command:
    floor: int
    on: bool


@dataclass
class Outlet:
    on: bool
    observed_at: float
    on_since: float | None = None


class PumpOnlyController:
    """Use current-session evidence and never issue a normal last-pump OFF."""

    def __init__(self, timing: Timing | None = None) -> None:
        self.timing = timing or Timing()
        self.bridge_online = False
        self.temperatures: dict[int, tuple[float, float]] = {}
        self.heat_requests: set[int] = set()
        self.outlets: dict[int, Outlet] = {}
        self.pending: dict[int, tuple[Command, float]] = {}
        self.retry_after: dict[int, float] = {}
        self.candidate: int | None = None
        self.candidate_since = 0.0
        self.reason = "waiting_for_bridge"

    def bridge_changed(self, online: bool, *, new_session: bool = False) -> None:
        """Drop all confirmation at each loss or replacement of the MQTT session."""
        if new_session or online != self.bridge_online:
            self.temperatures.clear()
            self.heat_requests.clear()
            self.outlets.clear()
            self.pending.clear()
            self.retry_after.clear()
            self.candidate = None
        self.bridge_online = online

    def temperature(self, floor: int, value: float | None, now: float) -> None:
        """Input is a fresh temperature report, not a restored entity value."""
        if not self.bridge_online:
            return
        previous = self.temperatures.get(floor)
        if previous is not None and now < previous[1]:
            return
        if value is None or not isfinite(value):
            self.temperatures.pop(floor, None)
            self.heat_requests.clear()
            self.candidate = None
        else:
            if previous and not self._recent(previous[1], now, self.timing.temperature_age):
                self.heat_requests.clear()
                self.candidate = None
            self.temperatures[floor] = (value, now)

    def outlet(self, floor: int, on: bool, now: float) -> None:
        """Process physical relay reports even if a command has become obsolete."""
        if not self.bridge_online:
            return
        previous = self.outlets.get(floor)
        if previous is not None and now < previous.observed_at:
            return
        on_since = None
        if on:
            if previous and previous.on and self._recent(previous.observed_at, now, self.timing.outlet_age):
                on_since = previous.on_since
            else:
                on_since = now
        self.outlets[floor] = Outlet(on, now, on_since)
        pending = self.pending.get(floor)
        if pending and pending[0].on == on:
            self.pending.pop(floor)

    @staticmethod
    def _recent(at: float, now: float, maximum_age: float) -> bool:
        return 0 <= now - at <= maximum_age

    def _settle_timeouts(self, now: float) -> bool:
        timed_out = False
        for floor, (command, deadline) in tuple(self.pending.items()):
            if now >= deadline:
                self.pending.pop(floor)
                self.outlets.pop(floor, None)
                # A failed ON is delayed before retry. An uncertain OFF is
                # recovered by requesting circulation immediately.
                self.retry_after[floor] = now + self.timing.retry_delay if command.on else now
                timed_out = True
        return timed_out

    def _desired_single(self, now: float, target: float, lower_target: float | None) -> int | None:
        samples = [self.temperatures.get(floor) for floor in FLOORS]
        if not all(sample and self._recent(sample[1], now, self.timing.temperature_age) for sample in samples):
            self.heat_requests.clear()
            self.reason = "temperature_unverified"
            return None
        first, second = (sample[0] for sample in samples if sample is not None)
        self.reason = "both_requested"
        if lower_target is None:
            self.heat_requests.clear()
            if first < target and second < target:
                self.reason = "both_below_target"
                return None
        else:
            for floor, temperature in zip(FLOORS, (first, second), strict=True):
                if temperature <= lower_target:
                    self.heat_requests.add(floor)
                elif temperature >= target:
                    self.heat_requests.discard(floor)
            if len(self.heat_requests) == 2:
                self.reason = "both_below_target"
                return None
            if self.heat_requests:
                return next(iter(self.heat_requests))

        # With no heat request, preserve a running circuit for the manual boiler.
        if lower_target is not None or first == second:
            running = [floor for floor, outlet in self.outlets.items() if outlet.on]
            if len(running) == 1:
                return running[0]
        if first == second:
            return None
        return 1 if first < second else 2

    def plan(self, now: float, target: float, *, armed: bool, lower_target: float | None = None) -> Command | None:
        """Return at most one command. Readback and the next tick precede any OFF."""
        if not armed or not self.bridge_online:
            self.candidate = None
            self.reason = "disarmed" if not armed else "waiting_for_bridge"
            return None
        timed_out = self._settle_timeouts(now)
        verified = {
            floor for floor, outlet in self.outlets.items()
            if self._recent(outlet.observed_at, now, self.timing.outlet_age)
        }
        valid_targets = isfinite(target) and (
            lower_target is None or (isfinite(lower_target) and lower_target < target)
        )
        if valid_targets:
            desired = self._desired_single(now, target, lower_target)
        else:
            self.heat_requests.clear()
            self.reason = "invalid_target"
            desired = None
        if timed_out or len(verified) != len(FLOORS):
            self.reason = "outlet_unverified"
            desired = None
        if desired != self.candidate:
            self.candidate = desired
            self.candidate_since = now

        # Circulation wins over a temperature-based reduction during recovery.
        for floor in FLOORS if desired is None else (desired,):
            pending = self.pending.get(floor)
            if now < self.retry_after.get(floor, 0) or (pending and pending[0].on):
                continue
            if floor not in verified or not self.outlets[floor].on or pending:
                return Command(floor, True)
        if desired is None:
            return None

        self.reason = f"floor_{desired}_requested"
        other = 3 - desired
        replacement = self.outlets[desired]
        if (
            self.pending or len(verified) != len(FLOORS)
            or not replacement.on or replacement.on_since is None
            or now - replacement.on_since < self.timing.priming
            or now - self.candidate_since < self.timing.stable_request
            or now < self.retry_after.get(other, 0)
        ):
            return None
        return Command(other, False) if self.outlets[other].on else None

    def dispatched(self, command: Command, now: float) -> None:
        """An accepted transport call still requires a matching physical report."""
        self.pending[command.floor] = command, now + self.timing.command_timeout
