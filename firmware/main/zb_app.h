/*
 * Zigbee sleepy end device: one endpoint representing BOTH door leaves.
 *
 *  Window Covering (0x0102)  UpOpen/DownClose/Stop/GoToLiftPercentage,
 *                            CurrentPositionLiftPercentage (only when position valid)
 *  Power Configuration       BatteryVoltage (100 mV units), BatteryPercentageRemaining (estimate)
 *  Multistate Input  (0x12)  PresentValue = door_state_t
 *  Binary Input      (0x0F)  PresentValue = obstruction latched
 *  Analog Input      (0x0C)  PresentValue = light sensor mV (relative, not lux)
 *  Multistate Output (0x13)  PresentValue = last fault code (door_fault_t), read-only by policy
 *  Multistate Value  (0x14)  write PresentValue: 1=ack, 2=reference closed, 3=reference open
 */
#pragma once

#include <stdint.h>

#include "door_ctrl.h"

#define COOP_ZB_ENDPOINT 1

/* ZCL Multistate PresentValue is 1..NumberOfStates, so every multistate
 * attribute carries (enum value + 1):
 *   Multistate Input  (door state)  = door_state_t + 1   (1..8)
 *   Multistate Output (fault code)  = door_fault_t + 1   (1..7)
 *   Multistate Value  (service cmd, written by the coordinator): */
#define ZB_SERVICE_IDLE       1
#define ZB_SERVICE_ACK        2
#define ZB_SERVICE_REF_CLOSED 3
#define ZB_SERVICE_REF_OPEN   4

void zb_app_start(uint32_t poll_ms);
void zb_app_publish(const door_snapshot_t *snap);
void zb_app_set_poll_interval(uint32_t ms);
void zb_app_factory_reset(void);
