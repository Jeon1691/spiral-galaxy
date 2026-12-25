// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#define MAX77865_CNFG_00   0xb7
#define MAX77865_MODE_CHG  (1u << 0)
#define MAX77865_MODE_BUCK (1u << 2)
#define MAX77865_WDTEN     (1u << 4)
#define MAX77865_CNFG_06   0xbd
#define MAX77865_WDTCLR    (1u << 0)

struct mock_i2c {
    int cnfg00_ret;
    int cnfg06_ret;
    int write_ret;
    int write_count;
    uint8_t last_reg;
    uint8_t last_val;
};

static int kick_wdt_policy(struct mock_i2c *m, int online, uint64_t *kicks) {
    int cnfg00 = m->cnfg00_ret;
    if (online <= 0 || cnfg00 < 0 || !(cnfg00 & MAX77865_WDTEN))
        return 0;
    int cnfg06 = m->cnfg06_ret;
    if (cnfg06 < 0)
        return 0;
    m->write_count++;
    m->last_reg = MAX77865_CNFG_06;
    m->last_val = (uint8_t)(cnfg06 | MAX77865_WDTCLR);
    if (m->write_ret == 0)
        (*kicks)++;
    return 1;
}

static int set_charging_enabled_policy(struct mock_i2c *m, bool enable) {
    int cnfg00 = m->cnfg00_ret;
    if (cnfg00 < 0)
        return cnfg00;
    uint8_t new_val;
    if (enable)
        new_val = (uint8_t)((cnfg00 | MAX77865_MODE_BUCK | MAX77865_MODE_CHG) & 0xff);
    else
        new_val = (uint8_t)(((cnfg00 & ~MAX77865_MODE_CHG) | MAX77865_MODE_BUCK) & 0xff);
    m->write_count++;
    m->last_reg = MAX77865_CNFG_00;
    m->last_val = new_val;
    if (m->write_ret == 0)
        m->cnfg00_ret = new_val;
    return m->write_ret;
}

int main(void) {
    uint64_t kicks = 0;

    /* 1. Online + WDTEN set -> kicks WDTCLR while preserving CHGPROT & upper bits */
    struct mock_i2c m1 = { .cnfg00_ret = 0x15, .cnfg06_ret = 0x6c, .write_ret = 0 };
    assert(kick_wdt_policy(&m1, 0x40, &kicks) == 1);
    assert(m1.write_count == 1 && m1.last_reg == 0xbd && m1.last_val == 0x6d && kicks == 1);

    /* 2. Offline -> no I2C write */
    struct mock_i2c m2 = { .cnfg00_ret = 0x15, .cnfg06_ret = 0x6c, .write_ret = 0 };
    assert(kick_wdt_policy(&m2, 0x00, &kicks) == 0);
    assert(m2.write_count == 0 && kicks == 1);

    /* 3. Online but WDTEN=0 -> no I2C write */
    struct mock_i2c m3 = { .cnfg00_ret = 0x05, .cnfg06_ret = 0x6c, .write_ret = 0 };
    assert(kick_wdt_policy(&m3, 0x40, &kicks) == 0);
    assert(m3.write_count == 0 && kicks == 1);

    /* 4. I2C error reading CNFG_00 or CNFG_06 -> fail safe, no write */
    struct mock_i2c m4 = { .cnfg00_ret = -5, .cnfg06_ret = 0x6c, .write_ret = 0 };
    assert(kick_wdt_policy(&m4, 0x40, &kicks) == 0);
    assert(m4.write_count == 0);

    struct mock_i2c m5 = { .cnfg00_ret = 0x15, .cnfg06_ret = -5, .write_ret = 0 };
    assert(kick_wdt_policy(&m5, 0x40, &kicks) == 0);
    assert(m5.write_count == 0);

    /* 5. Write error -> kicks counter does not increment */
    struct mock_i2c m6 = { .cnfg00_ret = 0x15, .cnfg06_ret = 0x60, .write_ret = -5 };
    assert(kick_wdt_policy(&m6, 0x20, &kicks) == 1);
    assert(m6.write_count == 1 && m6.last_val == 0x61 && kicks == 1);

    /* 6. Charge pause clears CHG while preserving WDTEN & forcing BUCK ON (0x15 -> 0x14) */
    struct mock_i2c c1 = { .cnfg00_ret = 0x15, .write_ret = 0 };
    assert(set_charging_enabled_policy(&c1, false) == 0);
    assert(c1.write_count == 1 && c1.last_reg == 0xb7 && c1.last_val == 0x14 && c1.cnfg00_ret == 0x14);

    /* 7. Charge resume restores CHG + BUCK + WDTEN (0x14 -> 0x15) */
    assert(set_charging_enabled_policy(&c1, true) == 0);
    assert(c1.write_count == 2 && c1.last_reg == 0xb7 && c1.last_val == 0x15 && c1.cnfg00_ret == 0x15);

    /* 8. Charge pause never allows BUCK=0 brownout even from 0x00 */
    struct mock_i2c c2 = { .cnfg00_ret = 0x00, .write_ret = 0 };
    assert(set_charging_enabled_policy(&c2, false) == 0);
    assert(c2.last_val == MAX77865_MODE_BUCK);

    /* 9. I2C read error during charge toggle fails closed with zero writes */
    struct mock_i2c c3 = { .cnfg00_ret = -5, .write_ret = 0 };
    assert(set_charging_enabled_policy(&c3, false) == -5);
    assert(c3.write_count == 0);

    puts("MAX77865_WDT_AND_CHARGE_PAUSE_UNIT_TESTS_OK");
    return 0;
}
