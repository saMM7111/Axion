"""Fault injection and health transitions for simulated camera observations."""

from dataclasses import dataclass, field, replace
from math import isfinite

from .control import Observation

OUTAGE_JUNCTION = "nw"
OUTAGE_BEGIN = 60
OUTAGE_END = 150
SENSOR_FAULTS = ("missing", "frozen", "delayed", "corrupt", "low_quality", "timeout")
MAX_AGE_SECONDS = 2
BAD_READINGS_TO_FALLBACK = 3
GOOD_READINGS_TO_RECOVER = 5


@dataclass(frozen=True)
class SensorEvent:
    time_seconds: int
    junction: str
    mode: str
    reason: str


@dataclass
class SensorMonitor:
    fault: str
    last_good: tuple[Observation, ...] = ()
    events: list[SensorEvent] = field(default_factory=list)
    missed: int = 0
    healthy: int = 0

    @property
    def mode(self) -> str:
        return self.events[-1].mode if self.events else "normal"

    def read(self, second: int, true_readings: tuple[Observation, ...]) -> bool:
        packet = true_readings
        reason = ""
        timeout = False
        if OUTAGE_BEGIN <= second < OUTAGE_END:
            if self.fault == "missing":
                packet = ()
            elif self.fault == "frozen":
                packet = self.last_good
            elif self.fault == "delayed":
                packet = tuple(replace(item, age_seconds=MAX_AGE_SECONDS + 1) for item in packet)
            elif self.fault == "corrupt":
                packet = (replace(packet[0], queued=-1), *packet[1:])
            elif self.fault == "low_quality":
                packet = tuple(replace(item, quality=0.2) for item in packet)
            elif self.fault == "timeout":
                timeout = True
                reason = "Simulated controller deadline missed"

        if not reason:
            reason = self.reject_reason(second, packet, true_readings)
        mode = self.mode
        if reason:
            self.healthy = 0
            self.missed += 1
            if timeout or mode in {"fallback", "recovering"} or self.missed >= BAD_READINGS_TO_FALLBACK:
                new_mode = "fallback"
            else:
                new_mode = "degraded"
        else:
            self.missed = 0
            self.healthy += 1
            self.last_good = packet
            if mode in {"fallback", "recovering"} and self.healthy < GOOD_READINGS_TO_RECOVER:
                new_mode = "recovering"
                reason = "Checking consecutive fresh readings"
            else:
                new_mode = "normal"
                reason = "Fresh readings restored"
        if new_mode != mode:
            self.events.append(SensorEvent(second, OUTAGE_JUNCTION, new_mode, reason))
        return new_mode == "normal"

    def reject_reason(
        self, second: int, packet: tuple[Observation, ...], expected: tuple[Observation, ...],
    ) -> str:
        if len(packet) != len(expected) or {item.approach for item in packet} != {item.approach for item in expected}:
            return "Missing sensor readings"
        if self.last_good and any(item.time_seconds <= self.last_good[0].time_seconds for item in packet):
            return "Sensor timestamps stopped advancing"
        for item in packet:
            if (item.time_seconds > second or not isfinite(item.age_seconds) or item.age_seconds < 0
                or not 0 <= item.queued <= item.vehicles or item.arrivals < 0
                or not isfinite(item.wait_seconds) or item.wait_seconds < 0
                or not isfinite(item.quality) or not 0 <= item.quality <= 1):
                return "Invalid sensor reading"
            if max(second - item.time_seconds, item.age_seconds) > MAX_AGE_SECONDS:
                return "Delayed sensor reading"
            if item.quality < 0.5:
                return "Low-confidence sensor reading"
        return ""
