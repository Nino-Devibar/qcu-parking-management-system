"""Drives the ESP32 (lights, gates, slot screen) from the parking backend.
Run with: python gate_lights.py   (backend and station.py must be running)
Only this program may use COM6 while it runs. Close Arduino Serial Monitor first.
"""
import time
import serial
import requests

BACKEND = "http://127.0.0.1:5000"
PORT = "COM6"
USERNAME = "admin"
PASSWORD = "12345678"   # use your new password if you changed it
POLL = 1.0                 # seconds between checks
LIGHT_HOLD = 5             # seconds a green or red result stays on

ser = serial.Serial(PORT, 115200, timeout=1)
time.sleep(2)              # the ESP32 restarts when the port opens

s = requests.Session()
r = s.post(BACKEND + "/api/login", json={"username": USERNAME, "password": PASSWORD, "role": "admin"})
if r.status_code != 200:
    raise SystemExit("Login failed: " + r.text)

def send(text):
    ser.write(text.encode())

first = True
last_id = {"ENTRY": None, "EXIT": None}
last_barrier = {"ENTRY": "CLOSED", "EXIT": "CLOSED"}
light_color, hold_until = "R", 0
last_slots = None
last_slots_sent = 0

while True:
    try:
        d = s.get(BACKEND + "/api/stations").json()
        dash = s.get(BACKEND + "/api/dashboard").json()
        if "stations" not in d:
            print("Not logged in or session ended:", d)
            time.sleep(3)
            continue
    except requests.RequestException as e:
        print("Backend unreachable:", e)
        time.sleep(3)
        continue

    now = time.time()
    pending = False

    for name, gate_letter in (("ENTRY", "U"), ("EXIT", "X")):
        st = d["stations"][name]
        ev = st["last_event"]

        # a new transaction at this gate
        if ev and ev["id"] != last_id[name]:
            last_id[name] = ev["id"]
            if not first:
                opened = not ev["result"].startswith("DENIED")
                light_color = "G" if opened else "R"
                hold_until = now + LIGHT_HOLD
                print(name, ev["plate"], ev["result"])

        # gate follows the backend barrier state
        if st["barrier"] != last_barrier[name]:
            if st["barrier"] == "OPEN":
                send(gate_letter)
                print(name, "gate up")
            else:
                send("D")
                print(name, "gate down")
            last_barrier[name] = st["barrier"]

        if st["pending"]:
            pending = True

    if first:
        first = False

    # light: yellow while a plate needs typing, else the last result, else red
    if pending:
        color = "Y"
    elif now < hold_until:
        color = light_color
    else:
        color = "R"
    send(color)  # sent every second so the ESP32 never times out to red by itself

    # slot screen: send when the numbers change, and at least every 10 seconds
    slots = (dash["motorcycles_inside"], dash["motorcycle_capacity"],
             dash["fourwheel_inside"], dash["fourwheel_capacity"])
    if slots != last_slots or now - last_slots_sent > 10:
        send("L%d,%d,%d,%d\n" % slots)
        last_slots, last_slots_sent = slots, now

    time.sleep(POLL)