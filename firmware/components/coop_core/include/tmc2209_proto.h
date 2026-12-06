/*
 * TMC2209 UART datagram encoding and register value helpers.
 * Register layouts and formulas from the TMC2209 datasheet (rev 1.09).
 * Pure C: no I/O here.
 */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define TMC_REG_GCONF      0x00
#define TMC_REG_GSTAT      0x01
#define TMC_REG_IFCNT      0x02
#define TMC_REG_IOIN       0x06
#define TMC_REG_IHOLD_IRUN 0x10
#define TMC_REG_TPOWERDOWN 0x11
#define TMC_REG_CHOPCONF   0x6C
#define TMC_REG_DRV_STATUS 0x6F
#define TMC_REG_PWMCONF    0x70

#define TMC_IOIN_VERSION_2209 0x21

/* GCONF bits */
#define TMC_GCONF_I_SCALE_ANALOG  (1u << 0)
#define TMC_GCONF_INTERNAL_RSENSE (1u << 1)
#define TMC_GCONF_EN_SPREADCYCLE  (1u << 2)
#define TMC_GCONF_SHAFT           (1u << 3)
#define TMC_GCONF_INDEX_OTPW      (1u << 4)
#define TMC_GCONF_INDEX_STEP      (1u << 5)
#define TMC_GCONF_PDN_DISABLE     (1u << 6)
#define TMC_GCONF_MSTEP_REG_SEL   (1u << 7)
#define TMC_GCONF_MULTISTEP_FILT  (1u << 8)

uint8_t tmc_crc8(const uint8_t *data, unsigned len);
void    tmc_build_write(uint8_t out[8], uint8_t addr, uint8_t reg, uint32_t value);
void    tmc_build_read_req(uint8_t out[4], uint8_t addr, uint8_t reg);
/* Parse an 8-byte reply. Checks sync, master address 0xFF, register and CRC. */
bool    tmc_parse_reply(const uint8_t in[8], uint8_t expect_reg, uint32_t *value);

typedef struct {
    uint8_t cs;     /* current scale 0..31 */
    bool    vsense; /* true: high-sensitivity (VFS 0.180 V) */
    uint32_t actual_ma_rms;
} tmc_current_t;

/* Choose CS/vsense for a requested RMS current. Never exceeds the request.
 * Prefers vsense=0 when that yields CS >= 16 (datasheet recommendation). */
bool tmc_current_from_ma(uint32_t ma_rms, uint32_t rsense_mohm, tmc_current_t *out);
/* MRES field for a microstep count (256..1). Returns false if invalid. */
bool tmc_mres_from_microsteps(uint16_t microsteps, uint8_t *mres);

uint32_t tmc_gconf_value(bool spreadcycle, bool shaft);
uint32_t tmc_ihold_irun_value(uint8_t ihold, uint8_t irun, uint8_t iholddelay);
uint32_t tmc_chopconf_value(uint8_t mres, bool vsense);

#ifdef __cplusplus
}
#endif
