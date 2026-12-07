#include "tmc2209_proto.h"

#define TMC_SYNC 0x05

/* CRC8 as given in the TMC2209 datasheet (polynomial x^8+x^2+x+1, LSB first per byte). */
uint8_t tmc_crc8(const uint8_t *data, unsigned len)
{
    uint8_t crc = 0;
    for (unsigned i = 0; i < len; i++) {
        uint8_t b = data[i];
        for (int j = 0; j < 8; j++) {
            if (((crc >> 7) ^ (b & 0x01)) != 0) {
                crc = (uint8_t)((crc << 1) ^ 0x07);
            } else {
                crc = (uint8_t)(crc << 1);
            }
            b >>= 1;
        }
    }
    return crc;
}

void tmc_build_write(uint8_t out[8], uint8_t addr, uint8_t reg, uint32_t value)
{
    out[0] = TMC_SYNC;
    out[1] = addr;
    out[2] = (uint8_t)(reg | 0x80);
    out[3] = (uint8_t)(value >> 24);
    out[4] = (uint8_t)(value >> 16);
    out[5] = (uint8_t)(value >> 8);
    out[6] = (uint8_t)value;
    out[7] = tmc_crc8(out, 7);
}

void tmc_build_read_req(uint8_t out[4], uint8_t addr, uint8_t reg)
{
    out[0] = TMC_SYNC;
    out[1] = addr;
    out[2] = (uint8_t)(reg & 0x7F);
    out[3] = tmc_crc8(out, 3);
}

bool tmc_parse_reply(const uint8_t in[8], uint8_t expect_reg, uint32_t *value)
{
    if ((in[0] & 0x0F) != TMC_SYNC) return false; /* upper nibble reserved */
    if (in[1] != 0xFF) return false;
    if (in[2] != (expect_reg & 0x7F)) return false;
    if (tmc_crc8(in, 7) != in[7]) return false;
    *value = ((uint32_t)in[3] << 24) | ((uint32_t)in[4] << 16) | ((uint32_t)in[5] << 8) | in[6];
    return true;
}

/* I_rms = (CS+1)/32 * VFS/(Rsense + 20 mOhm) / sqrt(2)   [datasheet section 9]
 * Using integers: I_rms[mA] = (CS+1) * VFS[mV] * 1000 * 1000 / (32 * (R+20)[mOhm] * 1414) */
static uint32_t current_ma(uint8_t cs, bool vsense, uint32_t rsense_mohm)
{
    uint64_t vfs_mv = vsense ? 180 : 325;
    uint64_t num    = (uint64_t)(cs + 1) * vfs_mv * 1000000ull;
    uint64_t den    = 32ull * (rsense_mohm + 20) * 1414ull;
    return (uint32_t)(num / den);
}

static bool best_cs(uint32_t ma, bool vsense, uint32_t rsense, uint8_t *cs_out)
{
    for (int cs = 31; cs >= 0; cs--) {
        if (current_ma((uint8_t)cs, vsense, rsense) <= ma) {
            *cs_out = (uint8_t)cs;
            return true;
        }
    }
    return false;
}

bool tmc_current_from_ma(uint32_t ma_rms, uint32_t rsense_mohm, tmc_current_t *out)
{
    if (rsense_mohm == 0 || ma_rms == 0) return false;
    uint8_t cs;
    if (best_cs(ma_rms, false, rsense_mohm, &cs) && cs >= 16) {
        out->cs = cs;
        out->vsense = false;
    } else if (best_cs(ma_rms, true, rsense_mohm, &cs)) {
        out->cs = cs;
        out->vsense = true;
    } else {
        return false;
    }
    out->actual_ma_rms = current_ma(out->cs, out->vsense, rsense_mohm);
    return true;
}

bool tmc_mres_from_microsteps(uint16_t microsteps, uint8_t *mres)
{
    for (uint8_t m = 0; m <= 8; m++) {
        if ((256u >> m) == microsteps) {
            *mres = m;
            return true;
        }
    }
    return false;
}

uint32_t tmc_gconf_value(bool spreadcycle, bool shaft)
{
    /* VREF ignored (I_scale_analog=0): current set only through IHOLD_IRUN/CS.
     * PDN_UART used as UART (pdn_disable=1), microsteps from MRES register. */
    uint32_t v = TMC_GCONF_PDN_DISABLE | TMC_GCONF_MSTEP_REG_SEL | TMC_GCONF_MULTISTEP_FILT;
    if (spreadcycle) v |= TMC_GCONF_EN_SPREADCYCLE;
    if (shaft) v |= TMC_GCONF_SHAFT;
    return v;
}

uint32_t tmc_ihold_irun_value(uint8_t ihold, uint8_t irun, uint8_t iholddelay)
{
    return ((uint32_t)(ihold & 0x1F)) | ((uint32_t)(irun & 0x1F) << 8) | ((uint32_t)(iholddelay & 0x0F) << 16);
}

uint32_t tmc_chopconf_value(uint8_t mres, bool vsense)
{
    /* toff=3, hstrt=5, hend=0 (datasheet reset values), tbl=2, intpol=1 */
    uint32_t v = 3u | (5u << 4) | (0u << 7) | (2u << 15) | (1u << 28);
    if (vsense) v |= (1u << 17);
    v |= (uint32_t)(mres & 0x0F) << 24;
    return v;
}
