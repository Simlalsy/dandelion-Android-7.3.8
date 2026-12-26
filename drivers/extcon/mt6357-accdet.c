// SPDX-License-Identifier: GPL-2.0
/*
 * MediaTek MT6357 3.5mm headset jack detection (ACCDET) driver.
 *
 * Standalone MFD child driver ported from the 4.19 MT6357 ACCDET state machine
 * (drivers/misc/mediatek/accdet/mt6357/accdet.c), using PMIC internal EINT0
 * (stock dandelion_defconfig: CONFIG_ACCDET_EINT_IRQ=y, ACCDET_SUPPORT_EINT0=y)
 * plus the ACCDET FSM AB state for 3-pole (no mic) vs 4-pole (with mic) detection
 * in SW mode (4.19 HW_MODE_SUPPORT is commented out on MT6357).
 *
 * Reports to userspace via both input switches and extcon:
 *   - SW_HEADPHONE_INSERT: 1 for both 3-pole and 4-pole, 0 on plug-out
 *   - SW_MICROPHONE_INSERT: 1 for 4-pole with mic, 0 for 3-pole / plug-out
 *   - EXTCON_JACK_HEADPHONE / EXTCON_JACK_MICROPHONE (extcon_set_state_sync)
 *
 * Scope boundary (phase 1): headset button (hook switch / volume keys) input
 * events, AUXADC key-voltage calibration (efuse HP offset), moisture detection
 * and line-out impedance callbacks are intentionally NOT implemented. FSM
 * transitions for AB_00 <-> AB_01 are preserved so button presses on a 4-pole
 * headset keep cable_type == HEADSET_MIC without spurious plug events.
 *
 * Coexistence: does not touch codec routing, AUD_TOP_CKPDN_CON0 bit0, or
 * ACCDET_CONTROL_RG (CON13), matching 4.19 MT6357 ACCDET. Micbias1 VREF bits
 * [6:4] on AUDENC_ANA_CON9 and analog fast-discharge bits on AUDENC_ANA_CON6
 * use RMW so MT6357 codec DAPM supplies / CLKSQ_EN (bit0) are preserved.
 */

#include <linux/delay.h>
#include <linux/extcon.h>
#include <linux/extcon-provider.h>
#include <linux/input.h>
#include <linux/interrupt.h>
#include <linux/irq.h>
#include <linux/mfd/mt6397/core.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/sysfs.h>
#include <linux/workqueue.h>

#include "mt6357-accdet.h"

#define DRIVER_NAME		"mt6357-accdet"
#define DEFAULT_ACCDET_NAME	"mt63xx-accdet"

/* Default stock dandelion ACCDET parameters (used if DT props absent) */
#define DEFAULT_MIC_VOL		0x06
#define DEFAULT_PLUGOUT_DEB	0x01
#define DEFAULT_MIC_MODE	MT6357_ACCDET_HEADSET_MODE_1

static const unsigned int mt6357_accdet_extcon_cables[] = {
	EXTCON_JACK_HEADPHONE,
	EXTCON_JACK_MICROPHONE,
	EXTCON_NONE,
};

/* Caller must hold priv->lock */
static void mt6357_accdet_report(struct mt6357_accdet *priv, bool force)
{
	bool hp = false, mic = false;
	u32 type = priv->cable_type;

	if (type == MT6357_ACCDET_HEADSET_MIC) {
		hp = true;
		mic = true;
	} else if (type == MT6357_ACCDET_HEADSET_NO_MIC) {
		hp = true;
	}

	if (!force && priv->reported_cable_type == type)
		return;

	priv->reported_cable_type = type;

	input_report_switch(priv->input_dev, SW_HEADPHONE_INSERT, hp);
	input_report_switch(priv->input_dev, SW_MICROPHONE_INSERT, mic);
	input_sync(priv->input_dev);

	extcon_set_state_sync(priv->edev, EXTCON_JACK_HEADPHONE, hp);
	extcon_set_state_sync(priv->edev, EXTCON_JACK_MICROPHONE, mic);

	dev_info(priv->dev, "jack report: %s hp=%d mic=%d (cable_type=%u)\n",
		 type == MT6357_ACCDET_HEADSET_MIC ? "4-pole headset" :
		 type == MT6357_ACCDET_HEADSET_NO_MIC ? "3-pole headphone" : "unplugged",
		 hp, mic, type);
}

static void mt6357_accdet_set_debounce(struct mt6357_accdet *priv,
				       enum mt6357_accdet_deb_id id,
				       unsigned int debounce)
{
	unsigned int reg;

	switch (id) {
	case MT6357_ACCDET_DEB_ID_0:
		reg = MT6357_ACCDET_DEBOUNCE0;
		break;
	case MT6357_ACCDET_DEB_ID_1:
		reg = MT6357_ACCDET_DEBOUNCE1;
		break;
	case MT6357_ACCDET_DEB_ID_2:
		reg = MT6357_ACCDET_DEBOUNCE2;
		break;
	case MT6357_ACCDET_DEB_ID_3:
		reg = MT6357_ACCDET_DEBOUNCE3;
		break;
	case MT6357_ACCDET_DEB_ID_AUXADC:
		reg = MT6357_ACCDET_DEBOUNCE4;
		break;
	default:
		return;
	}

	regmap_write(priv->regmap, reg, debounce);
}

/* 4.19 clear_accdet_int + clear_accdet_int_check (v_accdet.c:828-847) */
static void mt6357_accdet_clear_main_irq(struct mt6357_accdet *priv, bool queue_after_set)
{
	unsigned int val = 0;
	int ret;

	regmap_update_bits(priv->regmap, MT6357_ACCDET_IRQ_STS,
			   MT6357_ACCDET_IRQ_CLR_B8, MT6357_ACCDET_IRQ_CLR_B8);

	if (queue_after_set)
		mod_delayed_work(priv->wq, &priv->accdet_dwork,
				 msecs_to_jiffies(MT6357_ACCDET_FSM_DEBOUNCE_MS));

	ret = regmap_read_poll_timeout(priv->regmap, MT6357_ACCDET_IRQ_STS, val,
				       (val & MT6357_ACCDET_IRQ_B0) == 0, 0,
				       MT6357_ACCDET_IRQ_CLR_TIMEOUT_US);
	if (ret)
		dev_warn(priv->dev, "accdet IRQ clear timeout val=0x%x ret=%d\n", val, ret);

	regmap_update_bits(priv->regmap, MT6357_ACCDET_IRQ_STS,
			   MT6357_ACCDET_IRQ_CLR_B8, 0);
	regmap_write(priv->regmap, MT6357_ACCDET_AUD_TOP_INT_STATUS0,
		     MT6357_ACCDET_INT_STATUS_B5);
}

/* Caller must hold priv->lock */
static void mt6357_accdet_disable(struct mt6357_accdet *priv)
{
	regmap_update_bits(priv->regmap, MT6357_ACCDET_IRQ_STS,
			   MT6357_ACCDET_IRQ_CLR_B8, MT6357_ACCDET_IRQ_CLR_B8);
	udelay(200);
	/* clear_accdet_int_check without re-setting CLR bit */
	{
		unsigned int val = 0;
		int ret;

		ret = regmap_read_poll_timeout(priv->regmap, MT6357_ACCDET_IRQ_STS, val,
					       (val & MT6357_ACCDET_IRQ_B0) == 0, 0,
					       MT6357_ACCDET_IRQ_CLR_TIMEOUT_US);
		if (ret)
			dev_warn(priv->dev, "disable IRQ clear timeout val=0x%x\n", val);
		regmap_update_bits(priv->regmap, MT6357_ACCDET_IRQ_STS,
				   MT6357_ACCDET_IRQ_CLR_B8, 0);
		regmap_write(priv->regmap, MT6357_ACCDET_AUD_TOP_INT_STATUS0,
			     MT6357_ACCDET_INT_STATUS_B5);
	}

	regmap_update_bits(priv->regmap, MT6357_ACCDET_CTRL,
			   MT6357_ACCDET_ENABLE_B0, 0);
	regmap_update_bits(priv->regmap, MT6357_ACCDET_STATE_SWCTRL,
			   MT6357_ACCDET_PWM_EN, 0);
}

/* 4.19 eint_polarity_reverse: target state after the interrupt edge (caller holds lock) */
static void mt6357_accdet_set_eint_pol(struct mt6357_accdet *priv, u32 target_state)
{
	u32 val = 0;

	if (target_state == MT6357_ACCDET_PIN_PLUG_IN) {
		/* plugged-in: arm for next plug-out edge (rising/high for LEVEL_LOW base) */
		if (priv->eint_pol != IRQ_TYPE_LEVEL_HIGH)
			val = priv->eint_irq_pol_bit;
	} else {
		/* unplugged: arm for next plug-in edge (falling/low for LEVEL_LOW base) */
		if (priv->eint_pol == IRQ_TYPE_LEVEL_HIGH)
			val = priv->eint_irq_pol_bit;
	}

	regmap_update_bits(priv->regmap, MT6357_ACCDET_IRQ_STS,
			   priv->eint_irq_pol_bit, val);
}

static void mt6357_accdet_eint_debounce_set(struct mt6357_accdet *priv, u32 debounce)
{
	regmap_update_bits(priv->regmap, priv->eint_ctl_reg,
			   priv->eint_deb_clr_mask, debounce & priv->eint_deb_clr_mask);
}

/* 4.19 enable_accdet (v_accdet.c:977-989, SW mode) — caller holds lock */
static void mt6357_accdet_enable(struct mt6357_accdet *priv, u32 state_swctrl)
{
	regmap_update_bits(priv->regmap, MT6357_ACCDET_STATE_SWCTRL,
			   state_swctrl, state_swctrl);
	regmap_update_bits(priv->regmap, MT6357_ACCDET_CTRL,
			   MT6357_ACCDET_ENABLE_B0, MT6357_ACCDET_ENABLE_B0);
}

/* 4.19 accdet_init (v_accdet.c:1885-1910) — caller holds lock */
static void mt6357_accdet_seq_init(struct mt6357_accdet *priv)
{
	regmap_update_bits(priv->regmap, MT6357_ACCDET_CTRL,
			   MT6357_ACCDET_SEQ_INIT_EN_B1, MT6357_ACCDET_SEQ_INIT_EN_B1);
	mdelay(2);
	regmap_update_bits(priv->regmap, MT6357_ACCDET_CTRL,
			   MT6357_ACCDET_SEQ_INIT_EN_B1, 0);
	mdelay(1);

	/* init the debounce time (debounce/32768 sec) */
	mt6357_accdet_set_debounce(priv, MT6357_ACCDET_DEB_ID_0, priv->debounce0);
	mt6357_accdet_set_debounce(priv, MT6357_ACCDET_DEB_ID_1, priv->debounce1);
	mt6357_accdet_set_debounce(priv, MT6357_ACCDET_DEB_ID_3, priv->debounce3);
	mt6357_accdet_set_debounce(priv, MT6357_ACCDET_DEB_ID_AUXADC, priv->debounce4);
}

/* 4.19 check_cable_type (v_accdet.c:1129-1276) without key press reporting.
 * Caller holds priv->lock.
 */
static void mt6357_accdet_check_cable_type(struct mt6357_accdet *priv)
{
	unsigned int val = 0, cur_ab;
	int ret;

	ret = regmap_read(priv->regmap, MT6357_ACCDET_STATE_RG, &val);
	if (ret) {
		dev_err(priv->dev, "read ACCDET_STATE_RG failed: %d\n", ret);
		return;
	}
	cur_ab = (val >> MT6357_ACCDET_STATE_MEM_IN_OFFSET) &
		 MT6357_ACCDET_STATE_AB_MASK;

	priv->pre_status = priv->accdet_status;

	switch (priv->accdet_status) {
	case MT6357_ACCDET_PLUG_OUT:
		if (cur_ab == MT6357_ACCDET_STATE_AB_00) {
			if (priv->eint_accdet_sync_flag) {
				priv->cable_type = MT6357_ACCDET_HEADSET_NO_MIC;
				priv->accdet_status = MT6357_ACCDET_HOOK_SWITCH;
			}
		} else if (cur_ab == MT6357_ACCDET_STATE_AB_01) {
			if (priv->eint_accdet_sync_flag) {
				priv->accdet_status = MT6357_ACCDET_MIC_BIAS;
				priv->cable_type = MT6357_ACCDET_HEADSET_MIC;
				/* ABC=110 debounce=30ms (debounce3 * 30) */
				mt6357_accdet_set_debounce(priv, MT6357_ACCDET_DEB_ID_3,
							  priv->debounce3 * 30);
			}
			mt6357_accdet_set_debounce(priv, MT6357_ACCDET_DEB_ID_0,
						  priv->button_press_debounce);
		} else if (cur_ab == MT6357_ACCDET_STATE_AB_11) {
			if (priv->eint_accdet_sync_flag) {
				priv->accdet_status = MT6357_ACCDET_PLUG_OUT;
				priv->cable_type = MT6357_ACCDET_NO_DEVICE;
			}
		}
		break;

	case MT6357_ACCDET_MIC_BIAS:
		if (cur_ab == MT6357_ACCDET_STATE_AB_00) {
			mt6357_accdet_set_debounce(priv, MT6357_ACCDET_DEB_ID_0,
						  priv->debounce0);
			if (priv->eint_accdet_sync_flag)
				priv->accdet_status = MT6357_ACCDET_HOOK_SWITCH;
		} else if (cur_ab == MT6357_ACCDET_STATE_AB_01) {
			if (priv->eint_accdet_sync_flag) {
				priv->accdet_status = MT6357_ACCDET_MIC_BIAS;
				priv->cable_type = MT6357_ACCDET_HEADSET_MIC;
			}
		} else if (cur_ab == MT6357_ACCDET_STATE_AB_11) {
			/* Don't report plugout on AB_11 alone; EINT confirms plugout */
			if (priv->eint_accdet_sync_flag)
				priv->accdet_status = MT6357_ACCDET_PLUG_OUT;
		}
		break;

	case MT6357_ACCDET_HOOK_SWITCH:
		if (cur_ab == MT6357_ACCDET_STATE_AB_00) {
			/* keep cable_type so button press does not change headset type */
		} else if (cur_ab == MT6357_ACCDET_STATE_AB_01) {
			if (priv->eint_accdet_sync_flag) {
				priv->accdet_status = MT6357_ACCDET_MIC_BIAS;
				priv->cable_type = MT6357_ACCDET_HEADSET_MIC;
			}
			mt6357_accdet_set_debounce(priv, MT6357_ACCDET_DEB_ID_0,
						  priv->button_press_debounce);
		} else if (cur_ab == MT6357_ACCDET_STATE_AB_11) {
			if (priv->eint_accdet_sync_flag)
				priv->accdet_status = MT6357_ACCDET_PLUG_OUT;
		}
		break;

	default:
		dev_dbg(priv->dev, "unexpected accdet_status=%u\n", priv->accdet_status);
		break;
	}
}

/* 4.19 eint_work_callback (v_accdet.c:1049-1101) */
static void mt6357_accdet_eint_work(struct work_struct *work)
{
	struct mt6357_accdet *priv = container_of(to_delayed_work(work),
						   struct mt6357_accdet, eint_dwork);

	mutex_lock(&priv->lock);
	if (priv->removing)
		goto out;

	if (priv->cur_eint_state == MT6357_ACCDET_PIN_PLUG_IN) {
		priv->eint_accdet_sync_flag = true;
		mt6357_accdet_seq_init(priv);

		/* set PWM IDLE on, enable PWM & ACCDET unit */
		regmap_update_bits(priv->regmap, MT6357_ACCDET_STATE_SWCTRL,
				   MT6357_ACCDET_PWM_IDLE, MT6357_ACCDET_PWM_IDLE);
		mt6357_accdet_enable(priv,
				     priv->eint_swctrl_pwm_idle_bit | MT6357_ACCDET_PWM_EN);

		mod_delayed_work(priv->wq, &priv->micbias_dwork,
				 msecs_to_jiffies(MT6357_ACCDET_MICBIAS_DISABLE_MS));
		/* ensure FSM state is evaluated even if FSM IRQ was coalesced */
		mod_delayed_work(priv->wq, &priv->accdet_dwork,
				 msecs_to_jiffies(MT6357_ACCDET_FSM_DEBOUNCE_MS));
	} else {
		priv->eint_accdet_sync_flag = false;
		cancel_delayed_work(&priv->micbias_dwork);

		/* clear PWM idle, disable ACCDET FSM/PWM (keeps PMIC EINT monitoring on) */
		regmap_update_bits(priv->regmap, MT6357_ACCDET_STATE_SWCTRL,
				   MT6357_ACCDET_PWM_IDLE, 0);
		mt6357_accdet_disable(priv);

		/* headset_plug_out (v_accdet.c:1013-1026) */
		priv->accdet_status = MT6357_ACCDET_PLUG_OUT;
		priv->cable_type = MT6357_ACCDET_NO_DEVICE;
		mt6357_accdet_report(priv, false);
	}
out:
	mutex_unlock(&priv->lock);
}

/* 4.19 accdet_work_callback (v_accdet.c:1278-1295) */
static void mt6357_accdet_fsm_work(struct work_struct *work)
{
	struct mt6357_accdet *priv = container_of(to_delayed_work(work),
						   struct mt6357_accdet, accdet_dwork);

	mutex_lock(&priv->lock);
	if (priv->removing)
		goto out;

	mt6357_accdet_check_cable_type(priv);
	if (priv->eint_accdet_sync_flag &&
	    priv->cur_eint_state == MT6357_ACCDET_PIN_PLUG_IN)
		mt6357_accdet_report(priv, false);
out:
	mutex_unlock(&priv->lock);
}

/* 4.19 dis_micbias_work_callback (v_accdet.c:1037-1047) */
static void mt6357_accdet_micbias_work(struct work_struct *work)
{
	struct mt6357_accdet *priv = container_of(to_delayed_work(work),
						   struct mt6357_accdet, micbias_dwork);

	mutex_lock(&priv->lock);
	if (priv->removing)
		goto out;

	if (priv->cable_type == MT6357_ACCDET_HEADSET_NO_MIC) {
		regmap_update_bits(priv->regmap, MT6357_ACCDET_STATE_SWCTRL,
				   MT6357_ACCDET_PWM_IDLE, 0);
		mt6357_accdet_disable(priv);
		dev_dbg(priv->dev, "3-pole idle >6s: ACCDET PWM/micbias auto off\n");
	}
out:
	mutex_unlock(&priv->lock);
}

/*
 * Shared threaded IRQ handler for ACCDET FSM IRQ and PMIC EINT IRQ.
 * Mirrors 4.19 accdet_irq_handle() + pmic_eint_queue_work() EINT0 path.
 */
static irqreturn_t mt6357_accdet_irq_thread(int irq, void *data)
{
	struct mt6357_accdet *priv = data;
	unsigned int irq_status = 0, val = 0;
	bool eint_pending;
	bool handled = false;
	u32 delay_ms;
	int ret;

	mutex_lock(&priv->lock);
	if (priv->removing) {
		mutex_unlock(&priv->lock);
		return IRQ_HANDLED;
	}

	ret = regmap_read(priv->regmap, MT6357_ACCDET_IRQ_STS, &irq_status);
	if (ret) {
		dev_err(priv->dev, "read ACCDET_IRQ_STS failed: %d\n", ret);
		mutex_unlock(&priv->lock);
		return IRQ_NONE;
	}

	eint_pending = !!(irq_status & priv->eint_irq_bit);

	if ((irq_status & MT6357_ACCDET_IRQ_B0) && !eint_pending) {
		/* v_accdet.c:1468-1473 */
		mt6357_accdet_clear_main_irq(priv, true);
		handled = true;
	} else if (eint_pending) {
		/* polarity reverse BEFORE toggling cur_eint_state (v_accdet.c:1506) */
		mt6357_accdet_set_eint_pol(priv,
			priv->cur_eint_state == MT6357_ACCDET_PIN_PLUG_OUT ?
			MT6357_ACCDET_PIN_PLUG_IN : MT6357_ACCDET_PIN_PLUG_OUT);

		/* clear_accdet_eint + clear_accdet_eint_check (v_accdet.c:850-892) */
		regmap_update_bits(priv->regmap, MT6357_ACCDET_IRQ_STS,
				   priv->eint_irq_clr_bit, priv->eint_irq_clr_bit);
		ret = regmap_read_poll_timeout(priv->regmap, MT6357_ACCDET_IRQ_STS, val,
					       (val & priv->eint_irq_bit) == 0, 0,
					       MT6357_ACCDET_IRQ_CLR_TIMEOUT_US);
		if (ret)
			dev_warn(priv->dev, "eint IRQ clear timeout val=0x%x\n", val);
		regmap_update_bits(priv->regmap, MT6357_ACCDET_IRQ_STS,
				   priv->eint_irq_clr_bit, 0);
		regmap_write(priv->regmap, MT6357_ACCDET_AUD_TOP_INT_STATUS0,
			     priv->eint_top_sts_bit);

		/* pmic_eint_queue_work (v_accdet.c:1317-1334 for EINT0; EINT1 analogous) */
		if (priv->cur_eint_state == MT6357_ACCDET_PIN_PLUG_IN) {
			mt6357_accdet_eint_debounce_set(priv, priv->eint_deb_in_256);
			mt6357_accdet_set_debounce(priv, MT6357_ACCDET_DEB_ID_3,
						  priv->debounce3);
			priv->cur_eint_state = MT6357_ACCDET_PIN_PLUG_OUT;
			delay_ms = MT6357_ACCDET_EINT_OUT_DEBOUNCE_MS;
		} else {
			mt6357_accdet_eint_debounce_set(priv, priv->eint_deb_out_012);
			priv->cur_eint_state = MT6357_ACCDET_PIN_PLUG_IN;
			delay_ms = MT6357_ACCDET_EINT_IN_DEBOUNCE_MS;
		}

		mod_delayed_work(priv->wq, &priv->eint_dwork, msecs_to_jiffies(delay_ms));
		handled = true;
	}

	mutex_unlock(&priv->lock);
	return handled ? IRQ_HANDLED : IRQ_NONE;
}

/* 4.19 accdet_init_once (v_accdet.c:1733-1883), PMIC EINT + SW mode */
static void mt6357_accdet_hw_init_once(struct mt6357_accdet *priv)
{
	unsigned int width = priv->pwm_width ? priv->pwm_width - 1 : 0;
	unsigned int thresh = priv->pwm_thresh ? priv->pwm_thresh - 1 : 0;
	unsigned int mode_val;

	/* reset ACCDET unit (RMW on bit1 only, preserving other audio reset bits) */
	regmap_update_bits(priv->regmap, MT6357_ACCDET_AUD_TOP_RST_CON0,
			   MT6357_ACCDET_RST_B1, MT6357_ACCDET_RST_B1);
	regmap_update_bits(priv->regmap, MT6357_ACCDET_AUD_TOP_RST_CON0,
			   MT6357_ACCDET_RST_B1, 0);

	/* open top ACCDET and EINT interrupt enables */
	regmap_write(priv->regmap, MT6357_ACCDET_AUD_TOP_INT_CON0_SET,
		     MT6357_ACCDET_INT_EN_B5 | priv->eint_top_en_bit);

	/* init pwm frequency, duty & rise/falling delay */
	regmap_write(priv->regmap, MT6357_ACCDET_PWM_WIDTH, width);
	regmap_write(priv->regmap, MT6357_ACCDET_PWM_THRESH, thresh);
	regmap_write(priv->regmap, MT6357_ACCDET_EN_DELAY_NUM,
		     (priv->fall_delay << 15) | priv->rise_delay);

	/* config micbias voltage on AUDENC_ANA_CON9 */
	regmap_update_bits(priv->regmap, MT6357_ACCDET_AUDENC_ANA_CON9,
			   MT6357_ACCDET_MICBIAS1_VREF_MASK,
			   priv->mic_vol << MT6357_ACCDET_MICBIAS1_VREF_SHIFT);

	/* mic mode setting on AUDENC_ANA_CON10 */
	switch (priv->mic_mode) {
	case MT6357_ACCDET_HEADSET_MODE_1:
		mode_val = MT6357_ACCDET_MODE_ANA10_MODE1;
		break;
	case MT6357_ACCDET_HEADSET_MODE_2:
		mode_val = MT6357_ACCDET_MODE_ANA10_MODE2;
		break;
	case MT6357_ACCDET_HEADSET_MODE_6:
	default:
		mode_val = MT6357_ACCDET_MODE_ANA10_MODE6;
		break;
	}
	regmap_update_bits(priv->regmap, MT6357_ACCDET_AUDENC_ANA_CON10,
			   mode_val, mode_val);
	if (priv->mic_mode == MT6357_ACCDET_HEADSET_MODE_6)
		regmap_update_bits(priv->regmap, MT6357_ACCDET_AUDENC_ANA_CON9,
				   MT6357_ACCDET_MICBIAS1_DCSW1PEN,
				   MT6357_ACCDET_MICBIAS1_DCSW1PEN);

	/* analog fast discharge support (v_accdet.c:39,1778-1782) */
	regmap_update_bits(priv->regmap, MT6357_ACCDET_AUDENC_ANA_CON6,
			   MT6357_ACCDET_FSTDSCHRG_IMPR_EN | MT6357_ACCDET_FSTDSCHRG_ANALOG_DIR_EN,
			   MT6357_ACCDET_FSTDSCHRG_IMPR_EN | MT6357_ACCDET_FSTDSCHRG_ANALOG_DIR_EN);

	/* SW mode: clear ACCDET_HWMODE_SEL, set ACCDET_FAST_DISCHARGE (v_accdet.c:1805-1807) */
	regmap_update_bits(priv->regmap, MT6357_ACCDET_HW_MODE_DFF,
			   MT6357_ACCDET_HWMODE_SEL | MT6357_ACCDET_FAST_DISCHARGE,
			   MT6357_ACCDET_FAST_DISCHARGE);

	/* EINT PWM width/thresh and EINT PWM idle/enable */
	regmap_update_bits(priv->regmap, priv->eint_ctl_reg,
			   priv->eint_pwm_thrsh_mask | priv->eint_pwm_width_mask,
			   priv->eint_pwm_thrsh | priv->eint_pwm_width);
	regmap_update_bits(priv->regmap, MT6357_ACCDET_STATE_SWCTRL,
			   priv->eint_swctrl_pwm_en_bit | priv->eint_swctrl_pwm_idle_bit,
			   priv->eint_swctrl_pwm_en_bit | priv->eint_swctrl_pwm_idle_bit);

	/* enable PMIC EINT0 (or EINT1) unit inside ACCDET_CTRL */
	regmap_update_bits(priv->regmap, MT6357_ACCDET_CTRL,
			   priv->eint_ctrl_en_bit, priv->eint_ctrl_en_bit);

	/* initial EINT debounce for unplugged state (0.12ms out) and polarity */
	mt6357_accdet_eint_debounce_set(priv, priv->eint_deb_out_012);
	mt6357_accdet_set_eint_pol(priv, MT6357_ACCDET_PIN_PLUG_OUT);
	mt6357_accdet_disable(priv);
}

/*
 * Initial state read at probe: enable FSM briefly to sample AB bits after HW
 * debounce (debounce0 = 0x800 / 32768 Hz ~ 62.5ms), then leave hardware in the
 * matching armed state so pre-plugged headsets are reported immediately.
 * Caller holds priv->lock.
 */
static void mt6357_accdet_initial_sync(struct mt6357_accdet *priv)
{
	unsigned int val = 0, cur_ab = MT6357_ACCDET_STATE_AB_11;

	mt6357_accdet_seq_init(priv);
	regmap_update_bits(priv->regmap, MT6357_ACCDET_STATE_SWCTRL,
			   MT6357_ACCDET_PWM_IDLE, MT6357_ACCDET_PWM_IDLE);
	mt6357_accdet_enable(priv,
			     priv->eint_swctrl_pwm_idle_bit | MT6357_ACCDET_PWM_EN);
	msleep(70);

	if (!regmap_read(priv->regmap, MT6357_ACCDET_STATE_RG, &val))
		cur_ab = (val >> MT6357_ACCDET_STATE_MEM_IN_OFFSET) &
			 MT6357_ACCDET_STATE_AB_MASK;

	if (cur_ab == MT6357_ACCDET_STATE_AB_00 || cur_ab == MT6357_ACCDET_STATE_AB_01) {
		priv->cur_eint_state = MT6357_ACCDET_PIN_PLUG_IN;
		priv->eint_accdet_sync_flag = true;
		mt6357_accdet_set_eint_pol(priv, MT6357_ACCDET_PIN_PLUG_IN);
		mt6357_accdet_eint_debounce_set(priv, priv->eint_deb_in_256);

		mt6357_accdet_seq_init(priv);
		mt6357_accdet_enable(priv,
				     priv->eint_swctrl_pwm_idle_bit | MT6357_ACCDET_PWM_EN);
		mod_delayed_work(priv->wq, &priv->micbias_dwork,
				 msecs_to_jiffies(MT6357_ACCDET_MICBIAS_DISABLE_MS));
		mt6357_accdet_check_cable_type(priv);
		mt6357_accdet_report(priv, false);
	} else {
		priv->cur_eint_state = MT6357_ACCDET_PIN_PLUG_OUT;
		priv->eint_accdet_sync_flag = false;
		mt6357_accdet_set_eint_pol(priv, MT6357_ACCDET_PIN_PLUG_OUT);
		mt6357_accdet_eint_debounce_set(priv, priv->eint_deb_out_012);

		regmap_update_bits(priv->regmap, MT6357_ACCDET_STATE_SWCTRL,
				   MT6357_ACCDET_PWM_IDLE, 0);
		mt6357_accdet_disable(priv);
		priv->accdet_status = MT6357_ACCDET_PLUG_OUT;
		priv->cable_type = MT6357_ACCDET_NO_DEVICE;
	}

	/* clear stale interrupts accumulated during initial sampling */
	mt6357_accdet_clear_main_irq(priv, false);
	regmap_update_bits(priv->regmap, MT6357_ACCDET_IRQ_STS,
			   priv->eint_irq_clr_bit, priv->eint_irq_clr_bit);
	regmap_update_bits(priv->regmap, MT6357_ACCDET_IRQ_STS,
			   priv->eint_irq_clr_bit, 0);
	regmap_write(priv->regmap, MT6357_ACCDET_AUD_TOP_INT_STATUS0,
		     priv->eint_top_sts_bit);

	dev_info(priv->dev, "initial sync: cur_ab=%u cable_type=%u eint_state=%u\n",
		 cur_ab, priv->cable_type, priv->cur_eint_state);
}

static ssize_t accdet_state_show(struct device *dev,
				 struct device_attribute *attr, char *buf)
{
	struct mt6357_accdet *priv = dev_get_drvdata(dev);
	unsigned int irq_sts = 0, state_rg = 0, ctrl = 0, swctrl = 0, top_en = 0, top_sts = 0;
	u32 cable_type, status, eint_state;

	mutex_lock(&priv->lock);
	regmap_read(priv->regmap, MT6357_ACCDET_IRQ_STS, &irq_sts);
	regmap_read(priv->regmap, MT6357_ACCDET_STATE_RG, &state_rg);
	regmap_read(priv->regmap, MT6357_ACCDET_CTRL, &ctrl);
	regmap_read(priv->regmap, MT6357_ACCDET_STATE_SWCTRL, &swctrl);
	regmap_read(priv->regmap, MT6357_ACCDET_AUD_TOP_INT_CON0, &top_en);
	regmap_read(priv->regmap, MT6357_ACCDET_AUD_TOP_INT_STATUS0, &top_sts);
	cable_type = priv->cable_type;
	status = priv->accdet_status;
	eint_state = priv->cur_eint_state;
	mutex_unlock(&priv->lock);

	return sysfs_emit(buf,
		"cable_type=%u (%s) status=%u eint_state=%u cur_ab=%u\nregs: irq_sts=0x%04x state_rg=0x%04x ctrl=0x%04x swctrl=0x%04x top_int_en=0x%04x top_int_sts=0x%04x\n",
		cable_type,
		cable_type == MT6357_ACCDET_HEADSET_MIC ? "4pole-mic" :
		cable_type == MT6357_ACCDET_HEADSET_NO_MIC ? "3pole-no-mic" : "none",
		status, eint_state,
		(state_rg >> MT6357_ACCDET_STATE_MEM_IN_OFFSET) & MT6357_ACCDET_STATE_AB_MASK,
		irq_sts, state_rg, ctrl, swctrl, top_en, top_sts);
}
static DEVICE_ATTR_RO(accdet_state);

static int mt6357_accdet_parse_dt(struct mt6357_accdet *priv, struct device_node *np)
{
	u32 pwm_deb[8];
	u32 eint_id;
	const char *name = NULL;

	/* Stock defaults */
	priv->mic_vol = DEFAULT_MIC_VOL;
	priv->plugout_deb = DEFAULT_PLUGOUT_DEB;
	priv->mic_mode = DEFAULT_MIC_MODE;
	priv->eint_pol = IRQ_TYPE_LEVEL_LOW;
	priv->eint_src = MT6357_ACCDET_EINT_SRC_EINT0;
	priv->pwm_width = 0x500;
	priv->pwm_thresh = 0x500;
	priv->fall_delay = 0x01;
	priv->rise_delay = 0x1f0;
	priv->debounce0 = 0x800;
	priv->debounce1 = 0x800;
	priv->debounce3 = 0x20;
	priv->debounce4 = 0x44;
	priv->input_dev->name = DEFAULT_ACCDET_NAME;

	if (np) {
		of_property_read_u32(np, "accdet-mic-vol", &priv->mic_vol);
		of_property_read_u32(np, "accdet-plugout-debounce", &priv->plugout_deb);
		of_property_read_u32(np, "accdet-mic-mode", &priv->mic_mode);
		of_property_read_u32(np, "headset-eint-level-pol", &priv->eint_pol);

		if (!of_property_read_u32_array(np, "headset-mode-setting",
						pwm_deb, ARRAY_SIZE(pwm_deb))) {
			priv->pwm_width = pwm_deb[0];
			priv->pwm_thresh = pwm_deb[1];
			priv->fall_delay = pwm_deb[2];
			priv->rise_delay = pwm_deb[3];
			priv->debounce0 = pwm_deb[4];
			priv->debounce1 = pwm_deb[5];
			priv->debounce3 = pwm_deb[6];
			priv->debounce4 = pwm_deb[7];
		}

		if (!of_property_read_u32(np, "accdet-eint-id", &eint_id) ||
		    !of_property_read_u32(np, "mediatek,eint-num", &eint_id)) {
			if (eint_id == 1)
				priv->eint_src = MT6357_ACCDET_EINT_SRC_EINT1;
		}

		if (!of_property_read_string(np, "accdet-name", &name) && name)
			priv->input_dev->name = name;
	}

	priv->button_press_debounce = priv->debounce0 >> 1;

	if (priv->eint_src == MT6357_ACCDET_EINT_SRC_EINT1) {
		priv->eint_ctl_reg = MT6357_ACCDET_EINT1_CTL;
		priv->eint_irq_bit = MT6357_ACCDET_EINT1_IRQ_B3;
		priv->eint_irq_clr_bit = MT6357_ACCDET_EINT1_IRQ_CLR_B11;
		priv->eint_irq_pol_bit = MT6357_ACCDET_EINT1_IRQ_POL_B15;
		priv->eint_top_en_bit = MT6357_ACCDET_INT_EN_EINT1_B7;
		priv->eint_top_sts_bit = MT6357_ACCDET_INT_STATUS_EINT1_B7;
		priv->eint_ctrl_en_bit = MT6357_ACCDET_EINT1_EN_B4;
		priv->eint_swctrl_pwm_en_bit = MT6357_ACCDET_EINT1_PWM_EN_B4;
		priv->eint_swctrl_pwm_idle_bit = MT6357_ACCDET_EINT1_PWM_IDLE_B12;
		priv->eint_deb_clr_mask = MT6357_ACCDET_EINT1_DEB_CLR;
		priv->eint_deb_in_256 = MT6357_ACCDET_EINT1_DEB_IN_256;
		priv->eint_deb_out_012 = MT6357_ACCDET_EINT1_DEB_OUT_012;
		priv->eint_pwm_thrsh_mask = MT6357_ACCDET_EINT1_PWM_THRSH_MASK;
		priv->eint_pwm_width_mask = MT6357_ACCDET_EINT1_PWM_WIDTH_MASK;
		priv->eint_pwm_thrsh = MT6357_ACCDET_EINT1_PWM_THRSH;
		priv->eint_pwm_width = MT6357_ACCDET_EINT1_PWM_WIDTH;
	} else {
		priv->eint_src = MT6357_ACCDET_EINT_SRC_EINT0;
		priv->eint_ctl_reg = MT6357_ACCDET_EINT0_CTL;
		priv->eint_irq_bit = MT6357_ACCDET_EINT0_IRQ_B2;
		priv->eint_irq_clr_bit = MT6357_ACCDET_EINT0_IRQ_CLR_B10;
		priv->eint_irq_pol_bit = MT6357_ACCDET_EINT0_IRQ_POL_B14;
		priv->eint_top_en_bit = MT6357_ACCDET_INT_EN_EINT0_B6;
		priv->eint_top_sts_bit = MT6357_ACCDET_INT_STATUS_EINT0_B6;
		priv->eint_ctrl_en_bit = MT6357_ACCDET_EINT0_EN_B2;
		priv->eint_swctrl_pwm_en_bit = MT6357_ACCDET_EINT0_PWM_EN_B3;
		priv->eint_swctrl_pwm_idle_bit = MT6357_ACCDET_EINT0_PWM_IDLE_B11;
		priv->eint_deb_clr_mask = MT6357_ACCDET_EINT0_DEB_CLR;
		priv->eint_deb_in_256 = MT6357_ACCDET_EINT0_DEB_IN_256;
		priv->eint_deb_out_012 = MT6357_ACCDET_EINT0_DEB_OUT_012;
		priv->eint_pwm_thrsh_mask = MT6357_ACCDET_EINT0_PWM_THRSH_MASK;
		priv->eint_pwm_width_mask = MT6357_ACCDET_EINT0_PWM_WIDTH_MASK;
		priv->eint_pwm_thrsh = MT6357_ACCDET_EINT0_PWM_THRSH;
		priv->eint_pwm_width = MT6357_ACCDET_EINT0_PWM_WIDTH;
	}

	return 0;
}

static void mt6357_accdet_free_irqs(struct mt6357_accdet *priv)
{
	if (priv->eint_irq_requested) {
		free_irq(priv->eint_irq, priv);
		priv->eint_irq_requested = false;
	}
	if (priv->accdet_irq_requested) {
		free_irq(priv->accdet_irq, priv);
		priv->accdet_irq_requested = false;
	}
}

static void mt6357_accdet_hw_shutdown(struct mt6357_accdet *priv)
{
	mutex_lock(&priv->lock);
	regmap_update_bits(priv->regmap, MT6357_ACCDET_CTRL,
			   MT6357_ACCDET_ENABLE_B0 | MT6357_ACCDET_EINT0_EN_B2 |
			   MT6357_ACCDET_EINT1_EN_B4, 0);
	regmap_update_bits(priv->regmap, MT6357_ACCDET_STATE_SWCTRL,
			   MT6357_ACCDET_PWM_EN | MT6357_ACCDET_EINT_PWM_IDLE_B11_12, 0);
	regmap_write(priv->regmap, MT6357_ACCDET_AUD_TOP_INT_CON0_CLR,
		     MT6357_ACCDET_INT_EN_B5 | MT6357_ACCDET_INT_EN_EINT0_B6 |
		     MT6357_ACCDET_INT_EN_EINT1_B7);
	mutex_unlock(&priv->lock);
}

static int mt6357_accdet_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct mt6397_chip *mt6397 = dev_get_drvdata(pdev->dev.parent);
	struct mt6357_accdet *priv;
	int ret;

	priv = devm_kzalloc(dev, sizeof(*priv), GFP_KERNEL);
	if (!priv)
		return -ENOMEM;

	priv->dev = dev;
	if (mt6397 && mt6397->regmap)
		priv->regmap = mt6397->regmap;
	else
		priv->regmap = dev_get_regmap(pdev->dev.parent, NULL);
	if (!priv->regmap)
		return -ENODEV;

	mutex_init(&priv->lock);
	priv->cur_eint_state = MT6357_ACCDET_PIN_PLUG_OUT;
	priv->eint_accdet_sync_flag = false;
	priv->accdet_status = MT6357_ACCDET_PLUG_OUT;
	priv->cable_type = MT6357_ACCDET_NO_DEVICE;
	priv->reported_cable_type = MT6357_ACCDET_NO_DEVICE;
	platform_set_drvdata(pdev, priv);

	priv->input_dev = input_allocate_device();
	if (!priv->input_dev)
		return -ENOMEM;

	priv->input_dev->id.bustype = BUS_HOST;
	priv->input_dev->dev.parent = dev;
	__set_bit(EV_SW, priv->input_dev->evbit);
	__set_bit(SW_HEADPHONE_INSERT, priv->input_dev->swbit);
	__set_bit(SW_MICROPHONE_INSERT, priv->input_dev->swbit);

	ret = mt6357_accdet_parse_dt(priv, dev->of_node);
	if (ret)
		goto err_input_free;

	priv->input_dev->phys = "mt6357-accdet/input0";
	ret = input_register_device(priv->input_dev);
	if (ret) {
		dev_err(dev, "failed to register input device: %d\n", ret);
		goto err_input_free;
	}

	priv->edev = devm_extcon_dev_allocate(dev, mt6357_accdet_extcon_cables);
	if (IS_ERR(priv->edev)) {
		ret = PTR_ERR(priv->edev);
		goto err_input_unreg;
	}
	ret = devm_extcon_dev_register(dev, priv->edev);
	if (ret) {
		dev_err(dev, "failed to register extcon: %d\n", ret);
		goto err_input_unreg;
	}

	priv->wq = create_singlethread_workqueue("mt6357-accdet");
	if (!priv->wq) {
		ret = -ENOMEM;
		goto err_input_unreg;
	}
	INIT_DELAYED_WORK(&priv->eint_dwork, mt6357_accdet_eint_work);
	INIT_DELAYED_WORK(&priv->accdet_dwork, mt6357_accdet_fsm_work);
	INIT_DELAYED_WORK(&priv->micbias_dwork, mt6357_accdet_micbias_work);

	/* Named IRQs from MT6357 MFD cell (same names as mt6359-accdet) */
	priv->accdet_irq = platform_get_irq_byname(pdev, "accdet_irq");
	if (priv->accdet_irq < 0) {
		ret = priv->accdet_irq;
		goto err_wq;
	}
	priv->eint0_irq = platform_get_irq_byname(pdev, "accdet_eint0");
	if (priv->eint0_irq < 0) {
		ret = priv->eint0_irq;
		goto err_wq;
	}
	priv->eint1_irq = platform_get_irq_byname(pdev, "accdet_eint1");
	if (priv->eint1_irq < 0) {
		ret = priv->eint1_irq;
		goto err_wq;
	}
	priv->eint_irq = (priv->eint_src == MT6357_ACCDET_EINT_SRC_EINT1) ?
			 priv->eint1_irq : priv->eint0_irq;

	mt6357_accdet_hw_init_once(priv);

	ret = request_threaded_irq(priv->accdet_irq, NULL, mt6357_accdet_irq_thread,
				   IRQF_TRIGGER_HIGH | IRQF_ONESHOT, "mt6357-accdet", priv);
	if (ret) {
		dev_err(dev, "request accdet IRQ %d failed: %d\n", priv->accdet_irq, ret);
		goto err_wq;
	}
	priv->accdet_irq_requested = true;

	ret = request_threaded_irq(priv->eint_irq, NULL, mt6357_accdet_irq_thread,
				   IRQF_TRIGGER_HIGH | IRQF_ONESHOT, "mt6357-accdet-eint", priv);
	if (ret) {
		dev_err(dev, "request eint IRQ %d failed: %d\n", priv->eint_irq, ret);
		goto err_free_irqs;
	}
	priv->eint_irq_requested = true;

	ret = device_create_file(dev, &dev_attr_accdet_state);
	if (ret)
		goto err_free_irqs;

	/* initial switch/extcon sync (0/0) and read current physical plug state */
	mutex_lock(&priv->lock);
	mt6357_accdet_report(priv, true);
	mt6357_accdet_initial_sync(priv);
	mutex_unlock(&priv->lock);

	dev_info(dev, "MT6357 ACCDET ready (mic_mode=%u mic_vol=0x%x eint_src=%s)\n",
		 priv->mic_mode, priv->mic_vol,
		 priv->eint_src == MT6357_ACCDET_EINT_SRC_EINT1 ? "EINT1" : "EINT0");
	return 0;

err_free_irqs:
	mt6357_accdet_free_irqs(priv);
	cancel_delayed_work_sync(&priv->eint_dwork);
	cancel_delayed_work_sync(&priv->accdet_dwork);
	cancel_delayed_work_sync(&priv->micbias_dwork);
	mutex_lock(&priv->lock);
	priv->removing = true;
	mutex_unlock(&priv->lock);
	goto err_wq_destroy;
err_wq:
	cancel_delayed_work_sync(&priv->eint_dwork);
	cancel_delayed_work_sync(&priv->accdet_dwork);
	cancel_delayed_work_sync(&priv->micbias_dwork);
err_wq_destroy:
	destroy_workqueue(priv->wq);
err_input_unreg:
	input_unregister_device(priv->input_dev);
	return ret;
err_input_free:
	input_free_device(priv->input_dev);
	return ret;
}

static void mt6357_accdet_remove(struct platform_device *pdev)
{
	struct mt6357_accdet *priv = platform_get_drvdata(pdev);

	mutex_lock(&priv->lock);
	priv->removing = true;
	mutex_unlock(&priv->lock);

	/* Stop IRQ handlers first, then drain all delayed works */
	mt6357_accdet_free_irqs(priv);
	cancel_delayed_work_sync(&priv->eint_dwork);
	cancel_delayed_work_sync(&priv->accdet_dwork);
	cancel_delayed_work_sync(&priv->micbias_dwork);

	device_remove_file(&pdev->dev, &dev_attr_accdet_state);
	mt6357_accdet_hw_shutdown(priv);
	destroy_workqueue(priv->wq);

	input_unregister_device(priv->input_dev);
	/* extcon is devm-registered and unregistered by devres on detach */
}

static const struct of_device_id mt6357_accdet_of_match[] = {
	{ .compatible = "mediatek,mt6357-accdet" },
	{ }
};
MODULE_DEVICE_TABLE(of, mt6357_accdet_of_match);

static const struct platform_device_id mt6357_accdet_id_table[] = {
	{ DRIVER_NAME, 0 },
	{ }
};
MODULE_DEVICE_TABLE(platform, mt6357_accdet_id_table);

static struct platform_driver mt6357_accdet_driver = {
	.probe = mt6357_accdet_probe,
	.remove = mt6357_accdet_remove,
	.driver = {
		.name = DRIVER_NAME,
		.of_match_table = mt6357_accdet_of_match,
	},
	.id_table = mt6357_accdet_id_table,
};
module_platform_driver(mt6357_accdet_driver);

MODULE_DESCRIPTION("MediaTek MT6357 PMIC ACCDET headphone/headset jack detection");
MODULE_LICENSE("GPL");
