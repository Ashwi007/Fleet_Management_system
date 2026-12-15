# Raspberry Pi setup: power bank, GPS and accelerometer

> Using the Nokia for GPS and motion instead of a GPS module? Skip the GPS and accelerometer wiring and follow `PHONE_SETUP.md` after Step 5.

## What you need
- Raspberry Pi with a microSD card (16 GB or more)
- Power bank with a USB cable that fits your Pi (USB-C for Pi 4/5, micro-USB for Pi 3/Zero)
- GPS module with a serial (TX/RX) output, for example NEO-6M
- MPU-6050 accelerometer board (often sold as GY-521)
- 8 female-to-female jumper wires
- Your laptop on Wi-Fi

Power bank tips: use a good cable, since cheap ones cause low-voltage resets. If the Pi shows a lightning-bolt symbol or reboots randomly, the bank or cable cannot supply enough current. Some banks switch off when the draw is low; if yours does, look for an "always on" or low-current mode.

## Step 1: Put the operating system on the SD card
1. On your laptop, install **Raspberry Pi Imager** (raspberrypi.com/software).
2. Choose your Pi model, then **Raspberry Pi OS Lite (64-bit)**, then your SD card.
3. Click Next, then **Edit Settings**:
   - Hostname: `fleetpi`
   - Username and password: pick and note them
   - Wi-Fi: your network name and password, and your country
   - Services tab: **Enable SSH**, use password authentication
4. Save and write the card.

## Step 2: First boot
1. Put the card in the Pi and plug it into the power bank. Wait 2 minutes.
2. On your laptop, open a terminal in VS Code and run:

       ssh yourusername@fleetpi.local

   Type yes to the question and enter your password. If `fleetpi.local` is not found, check your router for the Pi's IP address and use that.
3. Update it:

       sudo apt update && sudo apt full-upgrade -y

## Step 3: Turn on I2C and serial
1. Run `sudo raspi-config`
2. **Interface Options > I2C > Yes**
3. **Interface Options > Serial Port**: answer **No** to "login shell over serial", then **Yes** to "serial port hardware enabled"
4. Finish and reboot: `sudo reboot`. Wait a minute and SSH in again.

## Step 4: Wire the sensors
Power the Pi off first (unplug it). Pin numbers are the physical pins on the 40-pin header, with pin 1 at the corner nearest the SD card slot.

| Sensor pin | Pi pin |
|---|---|
| MPU-6050 VCC | Pin 1 (3.3V) |
| MPU-6050 GND | Pin 6 (GND) |
| MPU-6050 SDA | Pin 3 (GPIO2) |
| MPU-6050 SCL | Pin 5 (GPIO3) |
| GPS VCC | Pin 2 (5V), or pin 17 (3.3V) if your module is marked 3.3V only |
| GPS GND | Pin 9 (GND) |
| GPS TX | Pin 10 (GPIO15, the Pi's RX) |
| GPS RX | Pin 8 (GPIO14, the Pi's TX) |

TX goes to RX and RX goes to TX. They are crossed on purpose. Most GPS boards run on 5V and have a regulator, but check the markings on yours. Always double-check VCC and GND before plugging in.

## Step 5: Install the logger
1. Copy the folder from your laptop (run this in a laptop terminal, in the folder that contains `fleet_pi`):

       scp -r fleet_pi yourusername@fleetpi.local:~/

2. On the Pi:

       cd ~/fleet_pi
       python3 -m venv --system-site-packages venv
       source venv/bin/activate
       pip install -r requirements.txt

   Use the venv, because newer Raspberry Pi OS refuses plain `pip install`. Each time you log in again, run `source venv/bin/activate` from the `fleet_pi` folder first.

> Shortcut: instead of the manual commands above, run `sudo bash install.sh` in the `fleet_pi` folder. It creates the venv, installs the packages and makes the logger start at every boot. See `QUICKSTART.md`.

## Step 6: Test each sensor
Run these one at a time from `~/fleet_pi`:

1. `python3 check_sensors.py i2c` should list `0x68  MPU-6050 accelerometer`.
2. `python3 check_sensors.py imu` should show a total near **1.00 g** when still, and change when you tilt or shake it.
3. `python3 check_sensors.py gps` should print lines. Do this near a window or outdoors. "No fix yet" is normal for the first few minutes. When it works you will see `FIX` with latitude and longitude, and a satellite count of 4 or more.

If something fails:
- **No I2C device:** re-check SDA and SCL are not swapped, and that I2C is enabled.
- **GPS prints garbled text:** wrong baud rate. Most modules use 9600; some use 38400.
- **GPS prints nothing:** TX and RX not crossed, serial not enabled, or no power. A blinking LED on the module usually means it has a fix.
- **Permission denied on the serial port:** run `sudo usermod -aG dialout $USER`, then log out and back in.

## Step 7: Run the full logger
    python3 app.py

On your phone or laptop (same Wi-Fi), open `http://fleetpi.local:5000`. The page should now say `gps hardware, imu hardware, voltage simulated`. The voltmeter stays simulated until you add it later.

## Riding with it
Your home Wi-Fi will not be there on the road. The logger keeps recording without any network, because it saves to the Pi's own card. To view the dashboard while out, turn on your phone's hotspot and add it as a Wi-Fi network on the Pi. Otherwise, check the data when you get home.

Always shut the Pi down properly before cutting power, or the SD card can corrupt: `sudo shutdown now`, wait for the green light to stop, then unplug.

## Optional: start automatically on boot
Create the file `/etc/systemd/system/fleetlogger.service` with `sudo nano`, replacing `yourusername`:

    [Unit]
    Description=Fleet logger
    After=network-online.target

    [Service]
    User=yourusername
    WorkingDirectory=/home/yourusername/fleet_pi
    ExecStart=/home/yourusername/fleet_pi/venv/bin/python app.py
    Restart=always

    [Install]
    WantedBy=multi-user.target

Then run `sudo systemctl enable --now fleetlogger`. The logger will start every time the Pi gets power.
