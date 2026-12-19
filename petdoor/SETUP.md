# Dog door: Pi Zero 2 W setup

The Pi runs the camera, recognises the dog, reads the paw buttons and decides
when to open. A separate controller board runs the motor and lock and reports
the door's state over serial. The dashboard (the `Dog door` card) talks to the
Pi through the Mosquitto broker on the home server (topics `petdoor/...`).

## Hardware

- Raspberry Pi Zero 2 W with **Raspberry Pi OS Lite 64-bit** (the model runtime
  has no 32-bit build). A Pi **NoIR** camera on the CSI connector (the Zero needs
  the narrow 22-pin cable). Mount it outside, above the door, looking down at
  where he walks up.
- IR illuminator (850 nm LEDs): the NoIR camera sees nothing in the dark without
  one. Either use an IR board with its own light sensor, or let the Pi switch it:
  IR supply through a logic-level N-MOSFET (low side), gate from **GPIO27**
  (pin 13) through about 100 Ω, a 100 kΩ resistor from gate to GND, then set
  `[ir] gpio = 27`. Point it away from the lens or the camera sees glare off the
  door frame.
- Paw button: a momentary switch between **GPIO17** (pin 11) and **GND**. The
  internal pull-up is used. It must be held for 0.3 s to count. Add more buttons as
  `[[paw]]` blocks in the config.
- Controller: Pi **GPIO14 TXD** (pin 8) to controller RX, **GPIO15 RXD** (pin 10)
  from controller TX, and a common GND. The Pi pins are **3.3 V only**: a 5 V
  controller needs a level shifter on its TX line. In `raspi-config`, under
  Interface, Serial: login shell **no**, serial hardware **yes**.

Carrier board draft (not built): `carrier/petdoor_carrier.kicad_sch`, made by
`carrier/make_schematic.py`. It uses the pins above, plus GPIO23 (pin 16) for an
inside paw button (add a `[[paw]]` block with `gpio = 23`) and GPIO22 (pin 15),
which holds the Pico in reset while it is high. All parts are through-hole.

## Install on the Pi

```sh
sudo apt install -y python3-picamera2 python3-gpiozero python3-numpy python3-pil python3-venv
sudo useradd --system --home /opt/petdoor --groups video,gpio,dialout petdoor
sudo mkdir -p /opt/petdoor /etc/petdoor
sudo cp -r petdoor/pi /opt/petdoor/app        # this folder of the repo
sudo python3 -m venv --system-site-packages /opt/petdoor/venv
sudo /opt/petdoor/venv/bin/pip install -r /opt/petdoor/app/requirements.txt
sudo sh /opt/petdoor/app/fetch_models.sh /opt/petdoor/models
sudo cp /opt/petdoor/app/config.example.toml /etc/petdoor/config.toml   # then edit it
sudo cp /opt/petdoor/app/petdoor.service /etc/systemd/system/
sudo systemctl enable --now petdoor
journalctl -u petdoor -f
```

Bench test without the motor controller: add `--mock-controller` to the
`ExecStart` line, or run it by hand with
`/opt/petdoor/venv/bin/python -m petdoor --config /etc/petdoor/config.toml --mock-controller`.
To test without the camera, add `--camera-folder <dir of photos>`.

## Server

Rebuild the web container (`docker compose up -d --build web`). The card shows
up once the Pi has connected. `PET_TOPIC` (default `petdoor`) sets the topic
prefix, and an empty value hides the card. Snapshots are kept in the web
container's data volume, up to the last 1000 events.

## Teaching it

1. Leave the mode on **Auto** or **Locked**. Until enough visits are labelled,
   the camera only logs dogs and never opens the door.
2. Each time a dog comes up to the door, a **Dog seen** entry with a snapshot
   appears. Tap his name or **Not him**. Visits from different days and light,
   and from different angles, help the most.
3. Once 10 visits of him are labelled (`min_visits`), the camera may open the
   door. Watch the **Self-test** row. It shows how many of his labelled visits,
   and how many of the other dogs' visits, would be let in at the current
   threshold. Raise the threshold if any other dog gets in. Lower it if he is
   missed. Keep labelling the mistakes.

Label night visits (IR, grey pictures) as well as daytime ones. Matching
is done in black and white (`match_grayscale`) so the two look alike, but
they are still different pictures. With the IR light on Auto, check the
**light** value on the card at night with only IR lit, and set `lux_off`
well above it, otherwise the light switches itself off.

How well it tells him apart from other dogs is unknown until it is measured
on your dog with the self-test. It is a camera check, not a lock: use
**Locked** when nobody is home if that matters. The paw button works at night
as well, and you can switch it off from the dashboard.

## Controller protocol

The link runs at 115200 baud, 8N1, with ASCII lines ending in `\n`.

| Pi sends | Meaning |
|---|---|
| `OPEN` / `CLOSE` / `STOP` | Move the door. Unlock before opening. Lock after closing. |
| `STATUS` | Reply with the current `STATE` line |
| `PING` | Every 5 s. Reply `PONG` |

| Controller sends | Meaning |
|---|---|
| `STATE <door> [key=value ...]` | On **every** change, and in reply to `STATUS`. `<door>` is `closed`, `opening`, `open`, `closing`, `stopped`, `obstructed`, `fault` or `unknown` |
| `PONG` | Heartbeat reply |
| `OK <cmd>` / `ERR <cmd> <reason>` | Command accepted / refused. Refusals show on the dashboard |

The model (PetDoorV3.step) has two leaves that swing on 8 mm hinge shafts,
each turned directly by a 17HE08 pancake stepper, plus a pin lock motor and a
TMR sensor with a magnet on the left leaf. A leaf swinging shut can pin a dog
against the frame, and nothing in the model senses that, so:

- Limit the motor current, and use the TMC2209's StallGuard (or count missed
  steps) to detect a leaf that stops moving while closing.
- Report `closed` only when the TMR sensor confirms it, and engage the pin
  lock only after that.

The controller must keep the dog safe on its own:

- **Obstruction:** if the door is blocked while closing, it stops, reopens and
  reports `STATE obstructed`. The Pi retries the close 15 s later, up to 3 times,
  and then raises an alert.
- **Watchdog:** if no line arrives from the Pi for 30 s while the door is open,
  close it (with the same obstruction handling). Otherwise a crashed Pi would
  leave the door open.

## Pico controller

`pico/` is the controller firmware for the Pico 2 W on the carrier board
(MicroPython). Settings are in `pico/config.py`; lines marked `CHECK` depend on
your build and have not been verified.

Install: flash the Pico 2 W MicroPython firmware from micropython.org, then copy
the files (`mpremote` is on PyPI):

```sh
cd petdoor/pico
mpremote cp config.py tmc2209.py motion.py door.py hw.py main.py :
mpremote reset
```

`mpremote repl` shows its output and takes the same commands as the Pi, plus:

- `INFO`: each driver's IOIN, GSTAT, DRV_STATUS, StallGuard value, DIAG and sensor pins.
- `SG`: the StallGuard value (SG_RESULT) of both drivers right now.
- `JOG L 200` / `JOG R -200`: move one leaf by that many microsteps, with no
  safety checks. The door then needs a `CLOSE` to find closed again.

Commissioning, with nobody in the doorway:

1. With the 12 V on, `INFO` must show `ioin=0x21......` for both drivers.
   Otherwise the door stays in `fault reason=driver`.
2. Sensor: `INFO` with the left leaf closed, then open by hand. `tmr` must change;
   set `TMR_CLOSED_LEVEL` to the closed value.
3. Direction: `STOP`, then `JOG L 100` and `JOG R 100` must both swing the
   leaves towards open. Flip `SHAFT` for a leaf that goes the wrong way.
4. `CLOSE` homes the door (`reason=homing`). Then try `OPEN` and `CLOSE`.
5. StallGuard: the StallGuard register addresses (TCOOLTHRS 0x14, SGTHRS 0x40,
   SG_RESULT 0x41) and DIAG being active high come from memory: the datasheet
   could not be fetched when this was written. Confirm them in the TMC2209
   datasheet. Then, while a leaf closes, watch `SG` free and then with a hand
   gently holding the leaf. The stall trips when SG_RESULT drops below 2×SGTHRS,
   so set `SGTHRS` between the two. Test with something soft in the doorway:
   the door must stop and reopen (`STATE obstructed reason=stall`).
6. A leaf that is blocked and never reaches the sensor also counts as blocked
   (`reason=no_sensor`), even if StallGuard misses it.

Behaviour:
- **Opening:** pulls the lock pin first (`LOCK_PULL_MS`) and releases it once the leaves are 15° open.
- **Closing:** the lock pin is pulled again for the last 15°. The door reports
  `closed` only once the left sensor sees it. The leaf then closes 1° more to seat
  against the frame, and the pin drops in.
- **Solenoid timing:** the solenoid is never on longer than `LOCK_MAX_ON_MS`.
  This assumes the 412's spring pushes the pin out and power pulls it in. Swap
  the logic if your lock works the other way round.
- **Motors:** enabled while moving and while held open. They are off when closed and locked.
- **Restart:** after a restart, the door is `closed` if the left sensor sees it;
  otherwise it is `unknown` and must close once (homing) before it will open.
  The right leaf has no sensor: homing drives it into its stop.
- **Watchdog:** with no line from the Pi for 30 s, a door that is not closed
  closes. If it is blocked, it retries up to 3 times, 15 s apart.
- **Motor skipping:** with no encoder, steps lost while blocked make the reopen
  overshoot a little. The next close corrects it at the sensor.
- **`STATE` extras:** `lock=1` means the solenoid is off (pin in), `v` is the 12 V
  reading, and `pos` is each leaf's position in microsteps from closed.

Tests run on a PC (`python3 -m pytest petdoor/pico/tests`). They check the TMC2209
code against the coop firmware's C version, and run the door logic against a
simulated door. Nothing has been run on a real Pico yet.
