"""Test the GPS and accelerometer on their own, before running the full logger.

    python3 check_sensors.py i2c    # which I2C devices does the Pi see?
    python3 check_sensors.py imu    # read the accelerometer for 10 seconds
    python3 check_sensors.py gps    # read the GPS for 60 seconds (do this near a window or outside)
"""
import math, os, sys, time

PORT = os.environ.get("GPS_PORT", "/dev/serial0")


def i2c():
    import smbus2
    bus = smbus2.SMBus(1)
    names = {0x68: "MPU-6050 accelerometer", 0x48: "ADS1115 voltage reader"}
    found = []
    for a in range(0x03, 0x78):
        try:
            bus.read_byte(a)
            found.append(a)
        except OSError:
            pass
    if not found:
        print("Nothing found. Check I2C is enabled (sudo raspi-config) and the SDA/SCL wires.")
    for a in found:
        print(f"Found device at 0x{a:02X}  {names.get(a, '')}")


def imu():
    import smbus2
    bus = smbus2.SMBus(1)
    bus.write_byte_data(0x68, 0x6B, 0)  # wake the sensor
    print("Keep it still for the first 5 seconds (total should be about 1.00 g), then tilt and shake it.")
    for i in range(20):
        d = bus.read_i2c_block_data(0x68, 0x3B, 6)
        v = [(d[k] << 8) | d[k + 1] for k in (0, 2, 4)]
        x, y, z = [(n - 65536 if n > 32767 else n) / 16384.0 for n in v]
        print(f"x={x:+.2f}  y={y:+.2f}  z={z:+.2f}  total={math.sqrt(x*x + y*y + z*z):.2f} g")
        time.sleep(0.5)


def gps():
    import serial
    try:
        import pynmea2
    except ImportError:
        pynmea2 = None
    ser = serial.Serial(PORT, 9600, timeout=1)
    print(f"Listening on {PORT} for 60 seconds. A first fix can take 1 to 5 minutes outdoors.")
    end, seen = time.time() + 60, 0
    while time.time() < end:
        line = ser.readline().decode("ascii", "ignore").strip()
        if not line:
            continue
        seen += 1
        if not line.startswith("$") or pynmea2 is None:
            print("raw:", line)
            continue
        try:
            m = pynmea2.parse(line)
        except Exception:
            print("raw:", line)
            continue
        if line[3:6] == "GGA":
            print(f"satellites in use: {m.num_sats}   fix quality: {m.gps_qual}")
        elif line[3:6] == "RMC":
            if m.status == "A":
                print(f"FIX  lat={m.latitude:.5f} lon={m.longitude:.5f} speed={float(m.spd_over_grnd or 0) * 1.852:.1f} km/h")
            else:
                print("GPS is talking but has no fix yet. Move it near a window or outside.")
    if seen == 0:
        print("No data at all. Check TX/RX are crossed, serial is enabled, and the GPS has power.")


if __name__ == "__main__":
    fn = {"i2c": i2c, "imu": imu, "gps": gps}.get(sys.argv[1] if len(sys.argv) > 1 else "")
    if not fn:
        sys.exit(__doc__)
    fn()
