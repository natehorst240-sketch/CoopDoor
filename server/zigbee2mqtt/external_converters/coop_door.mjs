// Zigbee2MQTT external converter for the Coop Carrier Rev D firmware.
// Matches firmware/main/zb_app.c (endpoint 1). Multistate values are 1-based
// (enum value + 1), see firmware/main/zb_app.h.
//
// The device sends unsolicited attribute reports to the coordinator, so no
// reporting is configured from here (reporting: false / configureReporting: false).
import * as m from "zigbee-herdsman-converters/lib/modernExtend";

export default {
    zigbeeModel: ["CoopDoorRevD"],
    model: "CoopDoorRevD",
    vendor: "CoopCarrier",
    description: "Coop door controller (Coop Carrier Rev D, ESP32-H2)",
    extend: [
        // Open/Close/Stop and position. ZCL lift 0 % = open; Z2M shows position 100 = open.
        // Movement commands are rejected by the device until it is commissioned
        // and has a position reference.
        m.windowCovering({controls: ["lift"], configureReporting: false}),
        m.battery({
            percentage: true,
            voltage: true,
            percentageReportingConfig: false,
            voltageReportingConfig: false,
        }),
        m.enumLookup({
            name: "door_state",
            cluster: "genMultistateInput",
            attribute: "presentValue",
            lookup: {unknown: 1, open: 2, closed: 3, opening: 4, closing: 5, stopped: 6, obstruction: 7, fault: 8},
            description: "Door state reported by the controller (unknown = no position reference)",
            access: "STATE_GET",
            reporting: false,
        }),
        m.binary({
            name: "obstruction",
            cluster: "genBinaryInput",
            attribute: "presentValue",
            valueOn: [true, 1],
            valueOff: [false, 0],
            description: "Obstruction latched; blocks closing until acknowledged or fully reopened",
            access: "STATE_GET",
            reporting: false,
        }),
        m.enumLookup({
            name: "fault",
            cluster: "genMultistateOutput",
            attribute: "presentValue",
            lookup: {
                none: 1,
                driver_uart: 2,
                driver_diag: 3,
                motion_timeout: 4,
                battery_critical: 5,
                internal: 6,
                power_sequence: 7,
            },
            description: "Last fault",
            access: "STATE_GET",
            reporting: false,
            entityCategory: "diagnostic",
        }),
        m.numeric({
            name: "light_mv",
            cluster: "genAnalogInput",
            attribute: "presentValue",
            unit: "mV",
            description: "Light sensor node voltage (relative, not calibrated to lux)",
            access: "STATE_GET",
            reporting: false,
            entityCategory: "diagnostic",
        }),
        // Write-only service command. reference_* sets the position reference and
        // must only be sent after visually confirming the door position.
        m.enumLookup({
            name: "service",
            cluster: "genMultistateValue",
            attribute: "presentValue",
            lookup: {acknowledge: 2, reference_closed: 3, reference_open: 4},
            description: "acknowledge = clear obstruction/fault; reference_closed/open = set position after visual check",
            access: "SET",
            reporting: false,
        }),
    ],
};
