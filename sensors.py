"""Sensor drivers for the Fleet Manager Pi logger.

Each sensor tries real hardware first and falls back to a simulator
(sensor.sim == True) so the app runs on any laptop or a bare Pi.
Set SIM=1 to force every sensor into simulator mode.
"""
import math, os, random, threading, time

try:
    import smbus2
except ImportError:
    smbus2 = None
try:
    import serial, pynmea2
except ImportError:
    serial = pynmea2 = None

FORCE_SIM = os.environ.get("SIM") == "1"
clamp = lambda x, a, b: max(a, min(b, x))


class GPS:
    """NMEA GPS on a serial port (default /dev/serial0, 9600 baud)."""
    def __init__(self, port=os.environ.get("GPS_PORT", "/dev/serial0")):
        self.fix = {"lat": None, "lon": None, "speed": 0.0, "ok": False}
        self.sim = True
        self._v, self._lat, self._lon = 0.0, 12.9716, 77.5946
        if FORCE_SIM or serial is None or pynmea2 is None:
            return
        try:
            self.ser = serial.Serial(port, 9600, timeout=1)
            self.sim = False
            threading.Thread(target=self._loop, daemon=True).start()
        except Exception:
            self.sim = True

    def _loop(self):
        while True:
            try:
                line = self.ser.readline().decode("ascii", "ignore").strip()
                if line[3:6] == "RMC":
                    m = pynmea2.parse(line)
                    if m.status == "A":
                        self.fix = {"lat": m.latitude, "lon": m.longitude,
                                    "speed": float(m.spd_over_grnd or 0) * 1.852, "ok": True}
                    else:
                        self.fix = dict(self.fix, ok=False, speed=0.0)
            except Exception:
                pass

    def read(self):
        if not self.sim:
            return dict(self.fix)
        self._v = clamp(self._v + random.uniform(-5, 5), 0, 55)
        self._lat += self._v * 1e-6
        self._lon += self._v * 1e-6
        return {"lat": self._lat, "lon": self._lon, "speed": self._v, "ok": True}


class IMU:
    """MPU-6050 accelerometer on I2C (address 0x68)."""
    def __init__(self, addr=0x68):
        self.sim, self.addr = True, addr
        if FORCE_SIM or smbus2 is None:
            return
        try:
            self.bus = smbus2.SMBus(1)
            self.bus.write_byte_data(addr, 0x6B, 0)  # wake from sleep
            self.sim = False
        except Exception:
            self.sim = True

    def _g(self):
        d = self.bus.read_i2c_block_data(self.addr, 0x3B, 6)
        v = [((d[i] << 8) | d[i + 1]) for i in (0, 2, 4)]
        v = [x - 65536 if x > 32767 else x for x in v]
        return math.sqrt(sum((x / 16384.0) ** 2 for x in v))

    def window(self, speed_kmh, seconds=1.0, hz=20):
        """Sample for `seconds`; return (vibration_g_std, peak_deviation_g)."""
        mags = []
        for _ in range(int(seconds * hz)):
            if self.sim:
                mags.append(random.gauss(1.0, 0.01 + speed_kmh * 0.0015)
                            + (0.6 if random.random() < 0.002 else 0))
            else:
                try:
                    mags.append(self._g())
                except Exception:
                    pass
            time.sleep(1.0 / hz)
        if len(mags) < 2:
            return 0.0, 0.0
        mean = sum(mags) / len(mags)
        std = math.sqrt(sum((m - mean) ** 2 for m in mags) / len(mags))
        return std, max(abs(m - 1.0) for m in mags)


class Voltmeter:
    """12V battery voltage via ADS1115 (0x48) behind a resistor divider.

    DIVIDER = (R1+R2)/R2. Default 4.733 = 56k top / 15k bottom, which keeps
    the input under 3.3V up to ~15.6V battery.
    """
    def __init__(self, addr=0x48, divider=float(os.environ.get("DIVIDER", 4.733))):
        self.sim, self.addr, self.div = True, addr, divider
        if FORCE_SIM or smbus2 is None:
            return
        try:
            self.bus = smbus2.SMBus(1)
            self.bus.read_i2c_block_data(addr, 0x00, 2)
            self.sim = False
        except Exception:
            self.sim = True

    def read(self):
        if self.sim:
            return round(random.gauss(12.6, 0.15), 2)
        try:
            # single-shot, AIN0 vs GND, +/-4.096V range, 128 SPS
            self.bus.write_i2c_block_data(self.addr, 0x01, [0xC2, 0x83])
            time.sleep(0.01)
            hi, lo = self.bus.read_i2c_block_data(self.addr, 0x00, 2)
            raw = (hi << 8) | lo
            raw = raw - 65536 if raw > 32767 else raw
            return round(raw * 4.096 / 32768 * self.div, 2)
        except Exception:
            return None
