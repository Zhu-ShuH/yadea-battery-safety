"""Synthetic long-term cycling history, independent of the six-minute charge replay."""
import hashlib
import math
import random

RATED_AH = 10.0
END_SOH = 80.0


class AgingCell:
    def __init__(self, key):
        seed = int.from_bytes(hashlib.sha256(("aging-sim-v1/" + key).encode()).digest()[:8], "big")
        self.rng = random.Random(seed)
        self.meter = random.Random(seed ^ 0xDC48)
        self.calendar = self.rng.uniform(0.005, 0.012)
        self.wear = self.rng.uniform(0.019, 0.040)
        self.daily_use = self.rng.uniform(0.45, 1.1)
        self.climate = self.rng.uniform(19, 32)
        self.soh = self.rng.uniform(98.8, 100)
        self.day = 0
        self.cumulative_cycles = 0.0
        self.observe_day = self.rng.randrange(6, 12) * 30

    def advance(self):
        self.day += 1
        temperature = self.climate + 3*math.sin(self.day/58) + self.rng.gauss(0, 1.5)
        cycles = max(0.1, self.daily_use + self.rng.gauss(0, 0.13))
        self.cumulative_cycles += cycles
        self.soh -= (self.calendar + self.wear*cycles) * (1 + 0.018*(temperature-25)) * (1 + self.day/2500)
        return cycles, temperature

    def observed_history(self):
        readings = []
        for _ in range(6):
            cycles, temperatures = [], []
            while self.day < self.observe_day - (5-len(readings))*30:
                c, t = self.advance()
                cycles.append(c)
                temperatures.append(t)
            # Simulated standard-condition discharge test with independent meter jitter.
            measured = RATED_AH*self.soh/100 + self.meter.gauss(0, 0.045)
            readings.append({"day": self.day, "discharge_ah": round(measured, 4),
                             "cycles_per_day": round(sum(cycles)/len(cycles), 4),
                             "temperature_c": round(sum(temperatures)/len(temperatures), 2)})
        return readings
