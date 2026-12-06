# CoopDoor

Coop Carrier Rev D hardware for a solar-charged, battery-powered chicken-coop door with Zigbee control. The intended mechanism uses two NEMA 11 stepper motors moving both door leaves simultaneously in opposite rotations, with the existing spring-loaded Hall-sensor tab providing anti-crush detection.

## Project files

- `coop_carrierrevD.kicad_pro`, `.kicad_sch`, and `.kicad_pcb`: main KiCad project, schematic, and PCB.
- `CoopCarrier.kicad_sym` and `CoopCarrier.pretty/`: project symbol and footprint libraries.
- `3d/` and `Adafruit_BQ24074/`: component models and supporting hardware files.
- `coop_carrierrevDfinal.step`: final exported board assembly.
- `production/`: saved fabrication Gerbers, BOM, positions, and netlist.
- `Coop_Carrier_RevD_Firmware_Reference.txt`: component functions, verified pin map, power sequencing, firmware requirements, unresolved commissioning details, and an AI firmware-development prompt.
- `firmware/`: ESP-IDF application for the ESP32-H2 (see `firmware/COMMISSIONING.md`).
- `server/`: home-server stack (Mosquitto, Zigbee2MQTT + converter, go2rtc, web dashboard) via `server/docker-compose.yml`.
- `CoopUartSniffer/` and `CoopCmdTest/`: reverse-engineering sketches for the original door electronics; these are not the new stepper/Zigbee application firmware.
- `tools/`, `routing_review/`, `power_routing_review/`, and `sim_review/`: layout utilities and saved engineering analysis. Review directories include intermediate board versions; use the root project for the current design.

## Main hardware

Olimex ESP32-H2-DevKit-LiPo Rev A, two BIGTREETECH TMC2209 drivers, Pololu U3V70F12 12 V boost converter, and Adafruit BQ24074 solar charger with a single-cell Li-ion/LiPo battery.

Open the root `.kicad_pro` file in KiCad 10. Project library and primary board-model paths are relative so a clone can supply the custom dependencies.

The firmware reference distinguishes the current operating requirements from older schematic annotations. Original Hall-sensor electrical compatibility, travel calibration, loaded power behavior, and solar energy balance still require hardware commissioning. Firmware controls consumption and battery reserve; the charger handles charging autonomously.

Editor history, automatic backups, temporary files, and local settings are excluded from Git. The old `coop_carrierrevD.step` export and `Review_DRC.rpt` are unavailable OneDrive placeholders on the source computer and are excluded; the final STEP export and saved review outputs are included.
