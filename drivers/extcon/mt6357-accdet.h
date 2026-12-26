/* SPDX-License-Identifier: GPL-2.0 */
/*
 * MediaTek MT6357 ACCDET register and bitfield definitions.
 *
 * All addresses and bitfields are taken from the vendor 4.19 header
 * drivers/misc/mediatek/accdet/mt6357/reg_accdet.h (with the few shifts
 * used in mt6357/accdet.c explicitly noted) and prefixed with MT6357_ACCDET_
 * to avoid colliding with generic ACCDET_* macros in the kernel tree.
 * Values cross-checked against 7.3.8 include/linux/mfd/mt6357/registers.h.
 */

#ifndef _MT6357_ACCDET_REG_H_
#define _MT6357_ACCDET_REG_H_

#include <linux/bits.h>
#include <linux/mutex.h>
#include <linux/regmap.h>
#include <linux/types.h>
#include <linux/workqueue.h>

struct device;
struct extcon_dev;
struct input_dev;
struct workqueue_struct;

/* Audio top reset/interrupt registers (reg_accdet.h AUD_REG domain) */
#define MT6357_ACCDET_AUD_TOP_RST_CON0		0x209A
#define MT6357_ACCDET_AUD_TOP_INT_CON0		0x20A2
#define MT6357_ACCDET_AUD_TOP_INT_CON0_SET	0x20A4
#define MT6357_ACCDET_AUD_TOP_INT_CON0_CLR	0x20A6
#define MT6357_ACCDET_AUD_TOP_INT_MASK_CON0	0x20A8
#define MT6357_ACCDET_AUD_TOP_INT_STATUS0	0x20AE

/* Audio analog ACCDET registers (reg_accdet.h) */
#define MT6357_ACCDET_AUDENC_ANA_CON6		0x2194	/* ACCDET_FAST_DISCHARGE_REG */
#define MT6357_ACCDET_AUDENC_ANA_CON9		0x219A	/* ACCDET_MICBIAS1 / moisture */
#define MT6357_ACCDET_AUDENC_ANA_CON10		0x219C	/* ACCDET_MICBIAS mode */
#define MT6357_ACCDET_AUDENC_ANA_CON11		0x219E	/* ACCDET_ADC */

/* ACCDET digital registers (reg_accdet.h 0x2308..0x233E) */
#define MT6357_ACCDET_RSV			0x2308	/* ACCDET_RSV / CON0 */
#define MT6357_ACCDET_CTRL			0x230A	/* ACCDET_CTRL / CON1 */
#define MT6357_ACCDET_STATE_SWCTRL		0x230C	/* ACCDET_STATE_SWCTRL / CON2 */
#define MT6357_ACCDET_PWM_WIDTH			0x230E	/* ACCDET_PWM_WIDTH / CON3 */
#define MT6357_ACCDET_PWM_THRESH		0x2310	/* ACCDET_PWM_THRESH / CON4 */
#define MT6357_ACCDET_EN_DELAY_NUM		0x2312	/* ACCDET_EN_DELAY_NUM / CON5 */
#define MT6357_ACCDET_DEBOUNCE0			0x2314	/* ACCDET_DEBOUNCE0 / CON6 */
#define MT6357_ACCDET_DEBOUNCE1			0x2316	/* ACCDET_DEBOUNCE1 / CON7 */
#define MT6357_ACCDET_DEBOUNCE2			0x2318	/* ACCDET_DEBOUNCE2 / CON8 */
#define MT6357_ACCDET_DEBOUNCE3			0x231A	/* ACCDET_DEBOUNCE3 / CON9 */
#define MT6357_ACCDET_DEBOUNCE4			0x231C	/* ACCDET_DEBOUNCE4 / CON10 */
#define MT6357_ACCDET_DEFAULT_STATE_RG		0x231E	/* ACCDET_DEFAULT_STATE_RG / CON11 */
#define MT6357_ACCDET_IRQ_STS			0x2320	/* ACCDET_IRQ_STS / CON12 */
#define MT6357_ACCDET_CONTROL_RG		0x2322	/* ACCDET_CONTROL_RG / CON13 */
#define MT6357_ACCDET_STATE_RG			0x2324	/* ACCDET_STATE_RG / CON14 */
#define MT6357_ACCDET_EINT0_CTL			0x2326	/* ACCDET_EINT0_CTL / CON15 */
#define MT6357_ACCDET_EINT0_PWM_DELAY		0x2328	/* CON16 */
#define MT6357_ACCDET_EINT0_STATE		0x232C	/* ACCDET_EINT0_STATE / CON18 */
#define MT6357_ACCDET_HW_MODE_DFF		0x2338	/* ACCDET_HW_MODE_DFF / CON24 */
#define MT6357_ACCDET_EINT1_CTL			0x233A	/* ACCDET_EINT1_CTL / CON25 */
#define MT6357_ACCDET_EINT1_PWM_DELAY		0x233C	/* CON26 */
#define MT6357_ACCDET_EINT1_STATE		0x233E	/* ACCDET_EINT1_STATE / CON27 */

/* AUD_TOP_RST_CON0: RG_ACCDET_RST_B1 (reg_accdet.h:96) */
#define MT6357_ACCDET_RST_B1			BIT(1)

/* AUD_TOP_INT_CON0 / SET / CLR: RG_INT_EN_ACCDET_* (reg_accdet.h:99-101) */
#define MT6357_ACCDET_INT_EN_B5			BIT(5)
#define MT6357_ACCDET_INT_EN_EINT0_B6		BIT(6)
#define MT6357_ACCDET_INT_EN_EINT1_B7		BIT(7)

/* AUD_TOP_INT_STATUS0: RG_INT_STATUS_ACCDET_* (W1C, reg_accdet.h:111-113) */
#define MT6357_ACCDET_INT_STATUS_B5		BIT(5)
#define MT6357_ACCDET_INT_STATUS_EINT0_B6	BIT(6)
#define MT6357_ACCDET_INT_STATUS_EINT1_B7	BIT(7)

/* AUDENC_ANA_CON6 analog fast discharge (reg_accdet.h:118-119) */
#define MT6357_ACCDET_FSTDSCHRG_ANALOG_DIR_EN	BIT(5)
#define MT6357_ACCDET_FSTDSCHRG_IMPR_EN		BIT(7)

/* AUDENC_ANA_CON9: RG_AUDMICBIAS1_DCSW1PEN (reg_accdet.h:122) */
#define MT6357_ACCDET_MICBIAS1_DCSW1PEN		BIT(8)
/* AUDENC_ANA_CON9 micbias1 VREF written as (mic_vol << 4) in mt6357/accdet.c:1753 */
#define MT6357_ACCDET_MICBIAS1_VREF_SHIFT	4
#define MT6357_ACCDET_MICBIAS1_VREF_MASK		(0x07 << 4)

/* AUDENC_ANA_CON10 mic mode (reg_accdet.h:126-128) */
#define MT6357_ACCDET_MODE_ANA10_MODE1		0x0807
#define MT6357_ACCDET_MODE_ANA10_MODE2		0x0887
#define MT6357_ACCDET_MODE_ANA10_MODE6		0x0887

/* ACCDET_CTRL: CON1 bits (reg_accdet.h:174-180) */
#define MT6357_ACCDET_ENABLE_B0			BIT(0)
#define MT6357_ACCDET_SEQ_INIT_EN_B1		BIT(1)
#define MT6357_ACCDET_EINT0_EN_B2		BIT(2)
#define MT6357_ACCDET_EINT0_SEQ_INIT_EN_B3	BIT(3)
#define MT6357_ACCDET_EINT1_EN_B4		BIT(4)
#define MT6357_ACCDET_EINT1_SEQ_INIT_EN_B5	BIT(5)

/* ACCDET_STATE_SWCTRL: CON2 bits (reg_accdet.h:196-209) */
#define MT6357_ACCDET_EINT1_PWM_IDLE_B12		BIT(12)
#define MT6357_ACCDET_EINT0_PWM_IDLE_B11		BIT(11)
#define MT6357_ACCDET_EINT_PWM_IDLE_B11_12	(0x3 << 11)
#define MT6357_ACCDET_PWM_IDLE			(0x07 << 8)
#define MT6357_ACCDET_EINT1_PWM_EN_B4		BIT(4)
#define MT6357_ACCDET_EINT0_PWM_EN_B3		BIT(3)
#define MT6357_ACCDET_PWM_EN			0x07

/* ACCDET_STATE_RG: CON14 AB bits (reg_accdet.h:259-264) */
#define MT6357_ACCDET_STATE_MEM_IN_OFFSET	0x06
#define MT6357_ACCDET_STATE_AB_MASK		0x03
#define MT6357_ACCDET_STATE_AB_00		0x00
#define MT6357_ACCDET_STATE_AB_01		0x01
#define MT6357_ACCDET_STATE_AB_10		0x02
#define MT6357_ACCDET_STATE_AB_11		0x03

/* ACCDET_IRQ_STS: CON12 polarity/clear/status bits (reg_accdet.h:234-246) */
#define MT6357_ACCDET_EINT1_IRQ_POL_B15		BIT(15)
#define MT6357_ACCDET_EINT0_IRQ_POL_B14		BIT(14)
#define MT6357_ACCDET_EINT1_IRQ_CLR_B11		BIT(11)
#define MT6357_ACCDET_EINT0_IRQ_CLR_B10		BIT(10)
#define MT6357_ACCDET_IRQ_CLR_B8		BIT(8)
#define MT6357_ACCDET_EINT1_IRQ_B3		BIT(3)
#define MT6357_ACCDET_EINT0_IRQ_B2		BIT(2)
#define MT6357_ACCDET_IRQ_B0			BIT(0)

/* ACCDET_EINT0_CTL / ACCDET_EINT1_CTL debounce & PWM fields (reg_accdet.h) */
#define MT6357_ACCDET_EINT0_DEB_CLR		(0x0F << 3)
#define MT6357_ACCDET_EINT0_DEB_BYPASS		(0x00 << 3)
#define MT6357_ACCDET_EINT0_DEB_OUT_012		(0x01 << 3)
#define MT6357_ACCDET_EINT0_DEB_IN_32		(0x0A << 3)
#define MT6357_ACCDET_EINT0_DEB_IN_64		(0x0C << 3)
#define MT6357_ACCDET_EINT0_DEB_IN_256		(0x0E << 3)
#define MT6357_ACCDET_EINT0_PWM_THRSH_MASK	(0x07 << 8)
#define MT6357_ACCDET_EINT0_PWM_WIDTH_MASK	(0x03 << 12)
#define MT6357_ACCDET_EINT0_PWM_THRSH		(0x06 << 8)
#define MT6357_ACCDET_EINT0_PWM_WIDTH		(0x02 << 12)

#define MT6357_ACCDET_EINT1_DEB_CLR		(0x0F << 3)
#define MT6357_ACCDET_EINT1_DEB_BYPASS		(0x00 << 3)
#define MT6357_ACCDET_EINT1_DEB_OUT_012		(0x01 << 3)
#define MT6357_ACCDET_EINT1_DEB_IN_32		(0x0A << 3)
#define MT6357_ACCDET_EINT1_DEB_IN_64		(0x0C << 3)
#define MT6357_ACCDET_EINT1_DEB_IN_256		(0x0E << 3)
#define MT6357_ACCDET_EINT1_PWM_THRSH_MASK	(0x07 << 8)
#define MT6357_ACCDET_EINT1_PWM_WIDTH_MASK	(0x03 << 12)
#define MT6357_ACCDET_EINT1_PWM_THRSH		(0x06 << 8)
#define MT6357_ACCDET_EINT1_PWM_WIDTH		(0x02 << 12)

/* ACCDET_HW_MODE_DFF: CON24 SW/HW selection (reg_accdet.h:326,328) */
#define MT6357_ACCDET_HWMODE_SEL		BIT(2)
#define MT6357_ACCDET_FAST_DISCHARGE		BIT(4) /* ACCDET_FAST_DISCAHRGE */

/* Timing constants from mt6357/accdet.c */
/* ACCDET_TIME_OUT = 0x61A80 ns = 400us (mt6357/accdet.c:68-69) */
#define MT6357_ACCDET_IRQ_CLR_TIMEOUT_US	400
/* MICBIAS_DISABLE_TIMER = 6 * HZ (mt6357/accdet.c:105) */
#define MT6357_ACCDET_MICBIAS_DISABLE_MS	6000
/* SW delayed_work debounce/settle intervals */
#define MT6357_ACCDET_EINT_IN_DEBOUNCE_MS	20
#define MT6357_ACCDET_EINT_OUT_DEBOUNCE_MS	10
#define MT6357_ACCDET_FSM_DEBOUNCE_MS		5

/* headset-mic-mode values (reg_accdet.h / accdet.h HEADSET_MODE_*) */
#define MT6357_ACCDET_HEADSET_MODE_1		1
#define MT6357_ACCDET_HEADSET_MODE_2		2
#define MT6357_ACCDET_HEADSET_MODE_6		6

/* EINT source selection */
enum mt6357_accdet_eint_src {
	MT6357_ACCDET_EINT_SRC_EINT0 = 0,
	MT6357_ACCDET_EINT_SRC_EINT1 = 1,
};

/* EINT pin plug state (mt6357/accdet.c:36-37 EINT_PIN_*) */
#define MT6357_ACCDET_PIN_PLUG_OUT		0
#define MT6357_ACCDET_PIN_PLUG_IN		1

/* Cable types reported by 4.19 (accdet.h enum accdet_report_state) */
enum mt6357_accdet_cable_type {
	MT6357_ACCDET_NO_DEVICE = 0,
	MT6357_ACCDET_HEADSET_MIC = 1,
	MT6357_ACCDET_HEADSET_NO_MIC = 2,
	MT6357_ACCDET_HEADSET_FIVE_POLE = 3,
	MT6357_ACCDET_LINE_OUT_DEVICE = 4,
};

/* ACCDET FSM states (accdet.h enum accdet_status) */
enum mt6357_accdet_fsm_status {
	MT6357_ACCDET_PLUG_OUT = 0,
	MT6357_ACCDET_MIC_BIAS = 1,
	MT6357_ACCDET_HOOK_SWITCH = 2,
	MT6357_ACCDET_BI_MIC_BIAS = 3,
	MT6357_ACCDET_LINE_OUT = 4,
	MT6357_ACCDET_STAND_BY = 5,
};

/* Debounce register selectors mapped to exact ACCDET_DEBOUNCE0..4 offsets */
enum mt6357_accdet_deb_id {
	MT6357_ACCDET_DEB_ID_0 = 0,	/* ACCDET_DEBOUNCE0 (accdet_state000) */
	MT6357_ACCDET_DEB_ID_1,		/* ACCDET_DEBOUNCE1 (accdet_state010) */
	MT6357_ACCDET_DEB_ID_2,		/* ACCDET_DEBOUNCE2 (accdet_state100) */
	MT6357_ACCDET_DEB_ID_3,		/* ACCDET_DEBOUNCE3 (accdet_state110) */
	MT6357_ACCDET_DEB_ID_AUXADC,	/* ACCDET_DEBOUNCE4 (accdet_auxadc) */
};

struct mt6357_accdet {
	struct device *dev;
	struct regmap *regmap;
	struct input_dev *input_dev;
	struct extcon_dev *edev;
	struct workqueue_struct *wq;
	struct delayed_work eint_dwork;
	struct delayed_work accdet_dwork;
	struct delayed_work micbias_dwork;
	struct mutex lock;		/* serializes FSM state & ACCDET register groups */
	bool removing;

	/* DTS settings */
	unsigned int mic_vol;
	unsigned int plugout_deb;
	unsigned int mic_mode;
	unsigned int eint_pol;		/* IRQ_TYPE_LEVEL_LOW (8) or IRQ_TYPE_LEVEL_HIGH (4) */
	unsigned int eint_src;		/* enum mt6357_accdet_eint_src */

	unsigned int pwm_width;
	unsigned int pwm_thresh;
	unsigned int fall_delay;
	unsigned int rise_delay;
	unsigned int debounce0;
	unsigned int debounce1;
	unsigned int debounce3;
	unsigned int debounce4;
	unsigned int button_press_debounce;

	/* Active EINT register/bit selectors derived from eint_src */
	unsigned int eint_ctl_reg;
	u32 eint_irq_bit;
	u32 eint_irq_clr_bit;
	u32 eint_irq_pol_bit;
	u32 eint_top_en_bit;
	u32 eint_top_sts_bit;
	u32 eint_ctrl_en_bit;
	u32 eint_swctrl_pwm_en_bit;
	u32 eint_swctrl_pwm_idle_bit;
	u32 eint_deb_clr_mask;
	u32 eint_deb_in_256;
	u32 eint_deb_out_012;
	u32 eint_pwm_thrsh_mask;
	u32 eint_pwm_width_mask;
	u32 eint_pwm_thrsh;
	u32 eint_pwm_width;

	/* FSM state (protected by lock) */
	u32 cur_eint_state;
	bool eint_accdet_sync_flag;
	u32 pre_status;
	u32 accdet_status;
	u32 cable_type;
	u32 reported_cable_type;

	/* IRQs */
	int accdet_irq;
	int eint0_irq;
	int eint1_irq;
	int eint_irq;			/* active EINT virq */
	bool accdet_irq_requested;
	bool eint_irq_requested;
};

#endif /* _MT6357_ACCDET_REG_H_ */
