"""Dog door controller settings (Pico 2 W on the petdoor carrier board).
Edit here; values marked CHECK depend on the build and are not verified."""

# ---- pins (petdoor/carrier/petdoor_carrier.kicad_sch) ----
PIN_PI_TX = 0          # GP0 UART0 TX -> Pi RXD
PIN_PI_RX = 1          # GP1 UART0 RX <- Pi TXD
PIN_TMC_TX = 4         # GP4 UART1 TX -> 1k -> TMC_UART bus
PIN_TMC_RX = 5         # GP5 UART1 RX <- 1k <- TMC_UART bus
PIN_STEP = (6, 9)      # left, right
PIN_DIR = (7, 10)
PIN_EN_N = (8, 11)     # active low, pulled up on the board
PIN_DIAG = (12, 13)
PIN_LOCK = 14          # high = solenoid energised
PIN_TMR = (15, 16)     # closed sensors, left and right
PIN_LED = 18
PIN_VIN_ADC = 26       # 100k/22k divider from +12V

PI_BAUD = 115200
TMC_BAUD = 115200
TMC_ADDR = (0, 1)      # left MS1/MS2 = 0/0, right = 1/0

# ---- motors: 17HE08-1004S (1.8 deg), BTT TMC2209 V1.3 ----
RSENSE_MOHM = 110      # CHECK: sense resistor on your BTT modules
RUN_MA = 500           # RMS. Lower = less force on a dog; raise only if leaves stall when clear
HOLD_MA = 250          # RMS while holding open
MICROSTEPS = 16
FULL_STEPS_PER_REV = 200
OPEN_DEG = 90          # CHECK: swing from closed to open
SHAFT = (False, True)  # CHECK: flip one so both leaves open (mirror-image mounting)

START_SPS = 200
OPEN_SPS = 1000        # ~0.3 rev/s
CLOSE_SPS = 700        # slower closing
HOME_SPS = 400         # closing from an unknown position
ACCEL_SPS2 = 2000

# ---- closed sensors (TMR) ----
TMR_FITTED = (True, False)   # STEP model has one sensor, on the left leaf
TMR_CLOSED_LEVEL = 0         # CHECK: pin level when the magnet is at the sensor
CLOSE_OVERTRAVEL_DEG = 4     # keep closing this far past 0 looking for the sensor
CLOSE_SEAT_DEG = 1           # after the sensor trips, close this much more to seat the leaf

# ---- StallGuard (obstruction while closing) ----
STALL_DETECT = True
SGTHRS = 60             # CHECK: tune with the SG console command (SETUP.md)
DIAG_ACTIVE_LEVEL = 1   # CHECK
STALL_MIN_SPS = 300     # ignore DIAG below this speed (StallGuard is unreliable when slow)
STALL_BLANK_MS = 200    # and for this long after a move starts
STALL_FILTER = 2        # consecutive DIAG reads (~2 ms apart) that count as a stall
CLOSED_ZONE_DEG = 3     # stall this close to closed on a leaf without a sensor = at the stop

# ---- lock: Adafruit 412 push-pull solenoid, energised = pin pulled (unlocked) ----
LOCK_PULL_MS = 150      # energise this long before the leaves move
LOCK_CLEAR_DEG = 15     # release once the leaves are this far open
LOCK_ZONE_DEG = 15      # energise again for the last part of closing
LOCK_SETTLE_MS = 200    # after the sensor says closed, then release
LOCK_MAX_ON_MS = 4000   # CHECK: never energise longer than this at a time
LOCK_COOL_MS = 4000     # off time after a long pulse

# ---- safety ----
WATCHDOG_S = 30         # no line from the Pi for this long while not closed: close
RETRY_CLOSE_S = 15      # watchdog closes only: retry after an obstruction
MAX_CLOSE_TRIES = 3
MOVE_TIMEOUT_S = 8      # any single move longer than this is a fault
VIN_MIN = 10.5          # refuse to open below this (volts)
VIN_SCALE = 3.3 / 65535 * (100 + 22) / 22
DRIVER_RETRY_S = 5      # retry driver setup this often after it fails
