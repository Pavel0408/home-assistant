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

    def temperature(
        self, floor: int, value: float | None, now: float, *,
        target: float | None = None, lower_target: float | None = None,
    ) -> None:
        """Input is a fresh temperature report, not a restored entity value."""
        if not self.bridge_online:
            return
        previous = self.temperatures.get(floor)
        if previous is not None and now < previous[1]:
            return
        if target is not None:
            # At a schedule boundary the previous, still fresh readings apply
            # under the new thresholds until this reading replaces one of them.
            self._remember_candidate(self._desired_single(now, target, lower_target), now)
        if value is None or not isfinite(value):
            self.temperatures.pop(floor, None)
            self.heat_requests.discard(floor)
            self.candidate = None
        else:
            if previous and not self._recent(previous[1], now, self.timing.temperature_age):
                self.heat_requests.discard(floor)
                self.candidate = None
            self.temperatures[floor] = (value, now)
        if target is not None:
            self._remember_candidate(self._desired_single(now, target, lower_target), now)

    def outlet_off_hint(self, floor: int, now: float) -> bool:
        """Revoke readiness and signal when a new read is needed."""
        previous = self.outlets.get(floor)
        pending = self.pending.get(floor)
        if previous is not None:
            if now < previous.observed_at:
                return False
            if not previous.on:
                return bool(pending and pending[0].on)
            del self.outlets[floor]
            self.candidate = None
        return True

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
        if not isfinite(target) or (lower_target is not None and not (
            isfinite(lower_target) and lower_target < target
        )):
            self.heat_requests.clear()
            self.reason = "invalid_target"
            return None
        current = {
            floor: temperature for floor, (temperature, reported_at) in self.temperatures.items()
            if self._recent(reported_at, now, self.timing.temperature_age)
        }
        if lower_target is None:
            self.heat_requests.clear()
        else:
            self.heat_requests.intersection_update(current)
            for floor, temperature in current.items():
                if temperature <= lower_target:
                    self.heat_requests.add(floor)
                elif temperature >= target:
                    self.heat_requests.discard(floor)
        if len(current) != len(FLOORS):
            self.reason = "temperature_unverified"
            return None
        first, second = current[1], current[2]
        self.reason = "both_requested"
        if lower_target is None:
            if first < target and second < target:
                self.reason = "both_below_target"
                return None
        else:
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

    def _remember_candidate(self, desired: int | None, now: float) -> None:
        if desired != self.candidate:
            self.candidate = desired
            self.candidate_since = now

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
        desired = self._desired_single(now, target, lower_target)
        if timed_out or len(verified) != len(FLOORS):
            self.reason = "outlet_unverified"
            desired = None
        self._remember_candidate(desired, now)

        # Circulation wins over a temperature-based reduction during recovery.
        if desired is None:
            start_order = FLOORS
        elif any(self.outlets[floor].on for floor in verified):
            start_order = (desired,)
        else:
            start_order = (desired, 3 - desired)
        for floor in start_order:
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
