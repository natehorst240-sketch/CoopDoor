# Rev D firmware: build, flash, commission

## Versions (pinned)

- ESP-IDF **v5.5.6** (`main/idf_component.yml` requires `idf ==5.5.6`)
- `espressif/esp-zigbee-lib` **2.1.0**: SDK 2.x API (`ezb_*`, `esp_zigbee_*`). Do not mix in 1.x `esp_zb_*` code. Resolved versions are in `dependencies.lock`.
- Target `esp32h2`, Zigbee end device (sleepy), light sleep on.

## Build and host tests

```sh
. $IDF_PATH/export.sh
idf.py set-target esp32h2   # first time only
idf.py build
make -C test/host           # pure-C core tests (ASan/UBSan), run on the PC
```

## Flash and console

Use the module's **native USB** (GPIO26/27, USB-Serial-JTAG), not the UART bridge: UART0 pins are the manual switch and DIR on this carrier.

- Before connecting USB, **open J2**. The Olimex module's own charger U1 otherwise sits in parallel with the battery path (reference section 14). The only exception is if U1 has been removed.
- Flash with `idf.py -p /dev/ttyACM0 flash monitor`.
- The console prompt is `coop>`. Run `help` to list commands.
- `set` stages a value and applies it immediately, but it is lost on reboot until you run `save`.

## Before the first motor power-up

These cannot come from firmware; measure or confirm them on the hardware:

1. **TMC2209 module sense resistor**: read the resistor on your BIGTREETECH modules. The default `rsense_mohm 110` is an assumption, and the run current is calculated from it.
2. **Original Hall sensor interface**: identify its supply range, output type (open-drain or push-pull) and output voltage. J5 is 3.3 V and wired directly to GPIO10. A push-pull output above 3.3 V must not be connected as-is.
3. **Battery reading**: bridge BAT_SENS_E1 on the module and remove R26. Compare `status` against a multimeter, then set `batt_adc_corr_x10000`.
4. **Motor rail settle time**: measure on a scope how long the 12 V rail and driver logic take to come up after GPIO4 goes high. Set `motor_settle_ms` from that measurement (default 500 is a placeholder).
5. **Battery thresholds**: `batt_critical_mv`, `batt_low_mv` and `batt_move_min_mv` are placeholders. Choose them from the pack's protection specs and the loaded voltage sag you measure.
6. **Run current**: confirm `run_current_ma_rms` (default 450, capped at 670) moves the doors with margin, and decide whether the doors back-drive when unpowered.

## Commissioning sequence

Until every item below is set, `status` shows `commissioning: INCOMPLETE`. In that state, Zigbee, button and console open/close commands are refused, and only service jogs run.

Every jog monitors the anti-crush input, runs for at most two motor revolutions (or the configured travel), and leaves the position UNKNOWN afterwards.

1. **Anti-crush polarity**
   1. Run `hall 20` while you release the tab, press it, and unplug the sensor. If the line floats, set `hall_l_pull` (0 none, 1 up, 2 down).
   2. Set `hall_l_active_level` to the level read while the tab is pressed.
   3. Check whether a normal full closure presses the tab. If it does, measure how far before closed this happens and set `hall_closure_zone_steps` to that distance. Otherwise leave it at 0.
2. **Driver check**: run `drivers`. Both TMC2209s must answer (IOIN version 0x21) and read back their configuration. The motor rail is switched off afterwards.
3. **Direction**, decoupled from the door if you can, or with small step counts:
   1. `jog left 0 400`, then `jog left 1 400`. Set `dir_open_level` to the level that **opened** the left leaf.
   2. `jog right <that level> 400`. If the right leaf also opened, set `shaft_mode 1`, because the wiring already reverses it. If it closed, set `shaft_mode 3`, which inverts the right driver.
   3. `jog both open 400` and `jog both close 400`: both leaves must move the same way. Then set `motion_verified 1`.
4. **Travel**
   1. Close the door fully by eye.
   2. Jog each leaf open in steps until it is fully open, adding up the steps.
   3. Set `travel_steps_left` and `travel_steps_right` to those totals (in microsteps; `microsteps` defaults to 16).
5. **Release**: set `release_steps`, the bounded reopening distance after an obstruction. It must fully relieve the tab and spring.
6. Run `save`.
7. **Position reference**: there is no end-position sensor. After you confirm the door by eye (camera or in person), run `ref closed` or `ref open`. The same is available from the dashboard Service section and the Z2M `service` property.

The position becomes UNKNOWN after any reboot, fault or jog, and the door refuses to move until it is referenced again. An interrupted close is never resumed automatically.

## Runtime behaviour

- **Closing with anti-crush active**: both STEP outputs stop inside the step ISR after a 2-tick (80 µs) filter. The door then reopens by `release_steps` and latches OBSTRUCTION. Closing stays blocked until you send `ack` (only accepted with the tab released) or the door completes a full open.
- **J8 button**: a short press (under 3 s) toggles at rest and stops while moving. A long press (5 s or more) acknowledges. Holding BOOT for 10 s or more leaves the Zigbee network.
- **Battery**: moves are refused below `batt_move_min_mv` at rest. During motion, three loaded readings below `batt_critical_mv` abort the move with a fault.
- **Motor rail**: it is off whenever the door is not moving. Every exit path, including faults and timeouts, disables the drivers and turns GPIO4 off.

## Verified in software vs. still needed on hardware

Verified here:

- `idf.py build` for esp32h2 completes with `-Werror`.
- Host tests cover:
  - the door state machine: transitions, retargeting, stop and cancellation, obstruction inside and outside the closure zone, release, ack rules, battery guards, and gating on commissioning
  - the trapezoid profile, including the master/slave split and stop requests
  - TMC2209 CRC and datagrams, current and microstep encoding
  - battery hysteresis and the ADC scaling
- The Zigbee2MQTT converter was run against zigbee-herdsman-converters 26.140.0.

Still needed on hardware (untested):

- [ ] Detection-to-stop distance and force at the tab, at full speed
- [ ] The release fully relieves pressure
- [ ] Hall behaviour in every state, including unplugged
- [ ] Rail on/off timing on a scope; GPIO4 is low through reset, flashing and brownout
- [ ] Drivers answer on UART at addresses 0 and 1; DIAG behaviour during real motion
- [ ] Both leaves stay in step over the full travel; whether steps are lost at the chosen current and speed
- [ ] Loaded battery sag versus the thresholds; ADC against a meter
- [ ] Sleep current with the rail off; GPIO states held during light sleep
- [ ] Zigbee join, command latency at the poll interval, rejoin after coordinator loss, and whether changing the poll interval at runtime takes effect
- [ ] J8 and BOOT wake the chip from light sleep
