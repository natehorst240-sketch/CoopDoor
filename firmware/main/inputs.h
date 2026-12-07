/*
 * Local buttons. J8 manual switch (GPIO23, active low, hardware RC filter):
 *   short press (< 3 s): toggle open/close at rest, stop during motion
 *   long press (>= 5 s): acknowledge obstruction / fault
 * Module BOOT button (GPIO9): hold >= 10 s to leave the Zigbee network and
 * factory-reset network data (does not erase door configuration).
 * Both are light-sleep wake sources.
 */
#pragma once

void inputs_start(void);
