import time
import serial

PORT = "COM6"  # change this if Device Manager shows another COM number

ser = serial.Serial(PORT, 115200, timeout=1)
time.sleep(2)  # the ESP32 restarts when the port opens

def send(text, wait):
    print("sending", repr(text))
    ser.write(text.encode())
    time.sleep(wait)

send("G", 2)                # green on
send("R", 2)                # red on
send("Y", 2)                # yellow on
send("B", 3)                # blinking red
send("L5,50,3,20\n", 3)     # screen: 5/50 motorcycles, 3/20 four-wheel
send("U", 4)                # entry gate up
send("D", 4)                # both gates down
send("X", 4)                # exit gate up
send("D", 4)                # both gates down
send("R", 1)                # back to red

ser.close()
print("done")