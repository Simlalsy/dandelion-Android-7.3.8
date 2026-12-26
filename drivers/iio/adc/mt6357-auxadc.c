// SPDX-License-Identifier: GPL-2.0-only
/*
 * MediaTek MT6357 PMIC internal AUXADC IIO driver
 *
 * Ported from the MT6357 stock 4.19 driver:
 * - drivers/misc/mediatek/pmic/mt6357/v1/pmic_auxadc.c
 * - drivers/misc/mediatek/pmic/common/mt635x-auxadc.c
 * - drivers/misc/mediatek/thermal/mt6765/src/mtk_pmic_efuse.c
 */

#include <linux/bits.h>
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/err.h>
#include <linux/iio/iio.h>
#include <linux/mfd/mt6357/registers.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/property.h>
#include <linux/regmap.h>
#include <linux/stringify.h>
#include <linux/types.h>

/* Stock logical channel IDs: include/dt-bindings/iio/mt635x-auxadc.h:18-32 */
#define MT6357_LOGICAL_BATADC		0
#define MT6357_LOGICAL_ISENSE		1
#define MT6357_LOGICAL_VCDT		2
#define MT6357_LOGICAL_BAT_TEMP		3
#define MT6357_LOGICAL_CHIP_TEMP	5
#define MT6357_LOGICAL_VCORE_TEMP	6
#define MT6357_LOGICAL_VPROC_TEMP	7
#define MT6357_LOGICAL_ACCDET		9
#define MT6357_LOGICAL_TSX_TEMP		11
#define MT6357_LOGICAL_HPOFS_CAL	12
#define MT6357_LOGICAL_DCXO_TEMP	13
#define MT6357_LOGICAL_VBIF		14

/* Stock mt635x-auxadc.c:32-34 */
#define MT6357_VOLT_FULL_MV		1800
#define MT6357_AVG_TIME_US		10

#define MT6357_ADC_RDY_BIT		BIT(15)
#define MT6357_ADC_TIMEOUT_US		50000
#define MT6357_ADC_POLL_US		100

/* Channel mux bits from pmic_auxadc.c:520-534 (upmu_hw.h:7385-7387, 7478-7480) */
#define MT6357_DCXO_CH4_MUX_AP_SEL	BIT(4)
#define MT6357_BATON_TDET_EN		BIT(1)

enum mt6357_mux_type {
	MT6357_MUX_NONE = 0,
	MT6357_MUX_DCXO_TEMP,
	MT6357_MUX_VBIF,
};

enum mt6357_temp_kind {
	MT6357_TEMP_NONE = 0,
	MT6357_TEMP_CHIP,
	MT6357_TEMP_BUCK1,
	MT6357_TEMP_BUCK2,
};

struct mt6357_auxadc_hw_info {
	u8 logical_ch;
	u16 req_reg;
	u16 req_mask;
	u16 out_reg;
	u16 data_mask;
	u8 res;
	u8 r_num;
	u8 r_den;
	u16 avg_num;
	enum mt6357_mux_type mux;
	enum mt6357_temp_kind temp_kind;
};

struct mt6357_temp_cal {
	int slope1;
	int slope2;
	int intercept;
};

struct mt6357_auxadc {
	struct device *dev;
	struct regmap *regmap;
	struct mutex lock;
	struct mt6357_temp_cal chip_cal;
	struct mt6357_temp_cal buck1_cal;
	struct mt6357_temp_cal buck2_cal;
};

#define MT6357_IIO_CHAN(_name, _chan, _type, _nbits, _mask)			\
{										\
	.type = (_type),								\
	.channel = (_chan),							\
	.datasheet_name = __stringify(_name),					\
	.indexed = 1,								\
	.info_mask_separate = (_mask),						\
	.scan_type = {								\
		.sign = 'u',							\
		.realbits = (_nbits),						\
		.storagebits = 16,						\
		.endianness = IIO_CPU,						\
	},									\
}

#define MT6357_V_CHAN(_name, _ch, _nbits)					\
	MT6357_IIO_CHAN(_name, MT6357_LOGICAL_##_ch, IIO_VOLTAGE, _nbits,	\
			BIT(IIO_CHAN_INFO_RAW) | BIT(IIO_CHAN_INFO_SCALE) |	\
			BIT(IIO_CHAN_INFO_PROCESSED))

#define MT6357_T_CAL_CHAN(_name, _ch, _nbits)					\
	MT6357_IIO_CHAN(_name, MT6357_LOGICAL_##_ch, IIO_TEMP, _nbits,		\
			BIT(IIO_CHAN_INFO_RAW) | BIT(IIO_CHAN_INFO_PROCESSED))

#define MT6357_T_RAW_CHAN(_name, _ch, _nbits)					\
	MT6357_IIO_CHAN(_name, MT6357_LOGICAL_##_ch, IIO_TEMP, _nbits,		\
			BIT(IIO_CHAN_INFO_RAW))

/*
 * Channel .channel uses the stock logical ID (mt635x-auxadc.h) so sysfs
 * indices and #io-channel-cells args match the 4.19 channel numbers.
 */
static const struct iio_chan_spec mt6357_auxadc_channels[] = {
	MT6357_V_CHAN(batadc, BATADC, 15),
	MT6357_V_CHAN(isense, ISENSE, 15),
	MT6357_V_CHAN(vcdt, VCDT, 12),
	MT6357_T_RAW_CHAN(bat_temp, BAT_TEMP, 12),
	MT6357_T_CAL_CHAN(chip_temp, CHIP_TEMP, 12),
	MT6357_T_CAL_CHAN(vcore_temp, VCORE_TEMP, 12),
	MT6357_T_CAL_CHAN(vproc_temp, VPROC_TEMP, 12),
	MT6357_V_CHAN(accdet, ACCDET, 12),
	MT6357_T_RAW_CHAN(tsx_temp, TSX_TEMP, 15),
	MT6357_V_CHAN(hpofs_cal, HPOFS_CAL, 15),
	MT6357_T_RAW_CHAN(dcxo_temp, DCXO_TEMP, 15),
	MT6357_V_CHAN(vbif, VBIF, 12),
};

/*
 * Register mappings from pmic_auxadc.c:575-672 (pmic_auxadc_regs_map) resolved
 * through upmu_hw.h (MT6765), bit masks and res from auxadc_chans in
 * common/mt635x-auxadc.c:80-94, ratios and avg-num from mt6357.dtsi:19-63.
 */
static const struct mt6357_auxadc_hw_info mt6357_hw_info[] = {
	[0] = { /* BATADC: RQST_CH0, RDY/OUT CH0_BY_AP (ADC25, 15-bit) */
		.logical_ch = MT6357_LOGICAL_BATADC,
		.req_reg = MT6357_AUXADC_RQST0,
		.req_mask = BIT(0),
		.out_reg = MT6357_AUXADC_ADC25,
		.data_mask = GENMASK(14, 0),
		.res = 15,
		.r_num = 3, .r_den = 1,
		.avg_num = 128,
		.mux = MT6357_MUX_NONE,
		.temp_kind = MT6357_TEMP_NONE,
	},
	[1] = { /* ISENSE: RQST_CH1, RDY/OUT CH1_BY_AP (ADC27, 15-bit) */
		.logical_ch = MT6357_LOGICAL_ISENSE,
		.req_reg = MT6357_AUXADC_RQST0,
		.req_mask = BIT(1),
		.out_reg = MT6357_AUXADC_ADC27,
		.data_mask = GENMASK(14, 0),
		.res = 15,
		.r_num = 3, .r_den = 1,
		.avg_num = 128,
		.mux = MT6357_MUX_NONE,
		.temp_kind = MT6357_TEMP_NONE,
	},
	[2] = { /* VCDT: RQST_CH2, RDY/OUT CH2 (ADC2, 12-bit) */
		.logical_ch = MT6357_LOGICAL_VCDT,
		.req_reg = MT6357_AUXADC_RQST0,
		.req_mask = BIT(2),
		.out_reg = MT6357_AUXADC_ADC2,
		.data_mask = GENMASK(11, 0),
		.res = 12,
		.r_num = 1, .r_den = 1,
		.avg_num = 8,
		.mux = MT6357_MUX_NONE,
		.temp_kind = MT6357_TEMP_NONE,
	},
	[3] = { /* BAT_TEMP: RQST_CH3, RDY/OUT CH3 (ADC3, 12-bit) */
		.logical_ch = MT6357_LOGICAL_BAT_TEMP,
		.req_reg = MT6357_AUXADC_RQST0,
		.req_mask = BIT(3),
		.out_reg = MT6357_AUXADC_ADC3,
		.data_mask = GENMASK(11, 0),
		.res = 12,
		.r_num = 1, .r_den = 1,
		.avg_num = 8,
		.mux = MT6357_MUX_NONE,
		.temp_kind = MT6357_TEMP_NONE,
	},
	[4] = { /* CHIP_TEMP (logical 5): RQST_CH4, RDY/OUT CH4 (ADC4, 12-bit) */
		.logical_ch = MT6357_LOGICAL_CHIP_TEMP,
		.req_reg = MT6357_AUXADC_RQST0,
		.req_mask = BIT(4),
		.out_reg = MT6357_AUXADC_ADC4,
		.data_mask = GENMASK(11, 0),
		.res = 12,
		.r_num = 1, .r_den = 1,
		.avg_num = 8,
		.mux = MT6357_MUX_NONE,
		.temp_kind = MT6357_TEMP_CHIP,
	},
	[5] = { /* VCORE_TEMP (logical 6): RQST_CH4_BY_THR1, ADC46, 12-bit */
		.logical_ch = MT6357_LOGICAL_VCORE_TEMP,
		.req_reg = MT6357_AUXADC_RQST2,
		.req_mask = BIT(5),
		.out_reg = MT6357_AUXADC_ADC46,
		.data_mask = GENMASK(11, 0),
		.res = 12,
		.r_num = 1, .r_den = 1,
		.avg_num = 8,
		.mux = MT6357_MUX_NONE,
		.temp_kind = MT6357_TEMP_BUCK1,
	},
	[6] = { /* VPROC_TEMP (logical 7): RQST_CH4_BY_THR2, ADC47, 12-bit */
		.logical_ch = MT6357_LOGICAL_VPROC_TEMP,
		.req_reg = MT6357_AUXADC_RQST2,
		.req_mask = BIT(6),
		.out_reg = MT6357_AUXADC_ADC47,
		.data_mask = GENMASK(11, 0),
		.res = 12,
		.r_num = 1, .r_den = 1,
		.avg_num = 8,
		.mux = MT6357_MUX_NONE,
		.temp_kind = MT6357_TEMP_BUCK2,
	},
	[7] = { /* ACCDET (logical 9): RQST_CH5, RDY/OUT CH5 (ADC5, 12-bit) */
		.logical_ch = MT6357_LOGICAL_ACCDET,
		.req_reg = MT6357_AUXADC_RQST0,
		.req_mask = BIT(5),
		.out_reg = MT6357_AUXADC_ADC5,
		.data_mask = GENMASK(11, 0),
		.res = 12,
		.r_num = 1, .r_den = 1,
		.avg_num = 8,
		.mux = MT6357_MUX_NONE,
		.temp_kind = MT6357_TEMP_NONE,
	},
	[8] = { /* TSX_TEMP (logical 11): RQST_CH7, RDY/OUT CH7 (ADC7, 15-bit) */
		.logical_ch = MT6357_LOGICAL_TSX_TEMP,
		.req_reg = MT6357_AUXADC_RQST0,
		.req_mask = BIT(7),
		.out_reg = MT6357_AUXADC_ADC7,
		.data_mask = GENMASK(14, 0),
		.res = 15,
		.r_num = 1, .r_den = 1,
		.avg_num = 128,
		.mux = MT6357_MUX_NONE,
		.temp_kind = MT6357_TEMP_NONE,
	},
	[9] = { /* HPOFS_CAL (logical 12): RQST_CH9, RDY/OUT CH9 (ADC9, 15-bit) */
		.logical_ch = MT6357_LOGICAL_HPOFS_CAL,
		.req_reg = MT6357_AUXADC_RQST0,
		.req_mask = BIT(9),
		.out_reg = MT6357_AUXADC_ADC9,
		.data_mask = GENMASK(14, 0),
		.res = 15,
		.r_num = 1, .r_den = 1,
		.avg_num = 256,
		.mux = MT6357_MUX_NONE,
		.temp_kind = MT6357_TEMP_NONE,
	},
	[10] = { /* DCXO_TEMP (logical 13): RQST_CH4, RDY/OUT DCXO_BY_AP (ADC40) */
		.logical_ch = MT6357_LOGICAL_DCXO_TEMP,
		.req_reg = MT6357_AUXADC_RQST0,
		.req_mask = BIT(4),
		.out_reg = MT6357_AUXADC_ADC40,
		.data_mask = GENMASK(14, 0),
		.res = 15,
		.r_num = 1, .r_den = 1,
		.avg_num = 16,
		.mux = MT6357_MUX_DCXO_TEMP,
		.temp_kind = MT6357_TEMP_NONE,
	},
	[11] = { /* VBIF (logical 14): RQST_CH11, RDY/OUT CH11 (ADC11, 12-bit) */
		.logical_ch = MT6357_LOGICAL_VBIF,
		.req_reg = MT6357_AUXADC_RQST0,
		.req_mask = BIT(11),
		.out_reg = MT6357_AUXADC_ADC11,
		.data_mask = GENMASK(11, 0),
		.res = 12,
		.r_num = 1, .r_den = 1,
		.avg_num = 8,
		.mux = MT6357_MUX_VBIF,
		.temp_kind = MT6357_TEMP_NONE,
	},
};

static const struct mt6357_auxadc_hw_info *
mt6357_auxadc_get_info(const struct iio_chan_spec *chan)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(mt6357_hw_info); i++) {
		if (mt6357_hw_info[i].logical_ch == chan->channel)
			return &mt6357_hw_info[i];
	}
	return NULL;
}

/*
 * Caller holds adc->lock. Only touches AUXADC request bits and the channel
 * mux select bits; request bits are intentionally left set as in stock
 * mt635x-auxadc.c:222-243 (RQST0 bit 7 is shared with MD/GPS TSX requests).
 */
static int mt6357_auxadc_read_raw_adc(struct mt6357_auxadc *adc,
				      const struct mt6357_auxadc_hw_info *info,
				      int *out)
{
	struct regmap *map = adc->regmap;
	u16 mux_reg = 0, mux_mask = 0;
	u32 saved_mux = 0, val = 0;
	int ret, restore_ret;

	if (info->mux == MT6357_MUX_DCXO_TEMP) {
		mux_reg = MT6357_AUXADC_DCXO_MDRT_2;
		mux_mask = MT6357_DCXO_CH4_MUX_AP_SEL;
		/* Set DCXO mux to AP before sampling (pmic_auxadc.c:522-523). */
		val = mux_mask;
	} else if (info->mux == MT6357_MUX_VBIF) {
		mux_reg = MT6357_AUXADC_CHR_TOP_CON2;
		mux_mask = MT6357_BATON_TDET_EN;
		/* Clear BATON_TDET_EN before sampling VBIF (pmic_auxadc.c:531). */
		val = 0;
	}

	if (mux_reg) {
		ret = regmap_read(map, mux_reg, &saved_mux);
		if (ret)
			return ret;
		ret = regmap_update_bits(map, mux_reg, mux_mask, val);
		if (ret)
			return ret;
	}

	/* Set only this channel's request bit, preserving other RQST bits. */
	ret = regmap_update_bits(map, info->req_reg, info->req_mask, info->req_mask);
	if (ret)
		goto restore_mux;

	/* Stock settle delay: avg_num * AUXADC_AVG_TIME_US (mt635x-auxadc.c:224). */
	fsleep(info->avg_num * MT6357_AVG_TIME_US);

	/* Ready bit is bit 15 of the ADC output register; 50 ms hard timeout. */
	ret = regmap_read_poll_timeout(map, info->out_reg, val,
				       (val & MT6357_ADC_RDY_BIT), MT6357_ADC_POLL_US,
				       MT6357_ADC_TIMEOUT_US);
	if (ret) {
		if (ret == -ETIMEDOUT || ret == -ETIME)
			ret = -ETIMEDOUT;
		goto restore_mux;
	}

	ret = regmap_read(map, info->out_reg, &val);
	if (ret)
		goto restore_mux;

	*out = (int)(val & info->data_mask);

restore_mux:
	if (mux_reg) {
		restore_ret = regmap_update_bits(map, mux_reg, mux_mask,
						saved_mux & mux_mask);
		if (restore_ret && !ret)
			ret = restore_ret;
	}

	return ret;
}

static int mt6357_auxadc_read_sample(struct mt6357_auxadc *adc,
				     const struct mt6357_auxadc_hw_info *info,
				     int *out)
{
	int ret;

	mutex_lock(&adc->lock);
	ret = mt6357_auxadc_read_raw_adc(adc, info, out);
	mutex_unlock(&adc->lock);

	return ret;
}

/* Stock formula (mt635x-auxadc.c:268-269): mV */
static int mt6357_auxadc_raw_to_mv(const struct mt6357_auxadc_hw_info *info, int raw)
{
	return (raw * info->r_num * MT6357_VOLT_FULL_MV / info->r_den) >> info->res;
}

/* Stock mV-to-mC formula (mtk_pmic_efuse.c:68, 80-81, 97-98), result in mC */
static int mt6357_auxadc_mv_to_mc(const struct mt6357_temp_cal *cal, int mv)
{
	return cal->intercept + (int)((s64)cal->slope1 * mv / cal->slope2);
}

static void mt6357_auxadc_calc_slope(struct mt6357_temp_cal *cal, int factor,
				     int o_vts, int o_slope, int o_slope_sign,
				     int degc_cali)
{
	int vbe_t;

	cal->slope1 = 100 * 1000 * 10;
	if (o_slope_sign == 0)
		cal->slope2 = -(factor + o_slope);
	else
		cal->slope2 = -(factor - o_slope);

	vbe_t = -((o_vts * 1800) / 4096) * 1000;
	if (o_slope_sign == 0)
		cal->intercept = (int)((s64)vbe_t * 1000 / -(factor + o_slope * 10));
	else
		cal->intercept = (int)((s64)vbe_t * 1000 / -(factor - o_slope * 10));
	cal->intercept += degc_cali * (1000 / 2);
}

/*
 * Stock calibration setup: mtk_pmic_efuse.c:108-253 and field definitions
 * in mt6765/include/mach/upmu_hw.h:9142-9197 (ELR shadow registers).
 */
static int mt6357_auxadc_init_cal(struct mt6357_auxadc *adc)
{
	struct regmap *map = adc->regmap;
	struct mt6357_temp_cal chip_cal, buck1_cal, buck2_cal;
	u32 elr6 = 0, elr7 = 0, elr8 = 0, elr9 = 0, elr10 = 0, elr11 = 0;
	s32 adc_cali_en, degc_cali, o_vts, o_vts_2, o_vts_3;
	s32 o_slope_sign, o_slope, id;
	int ret;

	ret = regmap_read(map, MT6357_AUXADC_DIG_3_ELR6, &elr6);
	if (ret)
		return ret;
	ret = regmap_read(map, MT6357_AUXADC_DIG_3_ELR7, &elr7);
	if (ret)
		return ret;
	ret = regmap_read(map, MT6357_AUXADC_DIG_3_ELR8, &elr8);
	if (ret)
		return ret;
	ret = regmap_read(map, MT6357_AUXADC_DIG_3_ELR9, &elr9);
	if (ret)
		return ret;
	ret = regmap_read(map, MT6357_AUXADC_DIG_3_ELR10, &elr10);
	if (ret)
		return ret;
	ret = regmap_read(map, MT6357_AUXADC_DIG_3_ELR11, &elr11);
	if (ret)
		return ret;

	adc_cali_en = (elr6 >> 8) & 0x1;
	degc_cali = (elr6 >> 0) & 0x3f;
	o_vts = (elr7 >> 0) & 0x1fff;
	o_slope_sign = (elr8 >> 8) & 0x1;
	o_slope = (elr8 >> 0) & 0x3f;
	id = (elr9 >> 4) & 0x1;
	o_vts_2 = (elr10 >> 0) & 0x1fff;
	o_vts_3 = (elr11 >> 0) & 0x1fff;

	/* mtktspmic_cali_prepare (mtk_pmic_efuse.c:145-162). */
	if (id == 0)
		o_slope = 0;

	if (adc_cali_en == 0) {
		o_vts = 1600;
		o_vts_2 = 1600;
		o_vts_3 = 1600;
		degc_cali = 50;
		o_slope = 0;
		o_slope_sign = 0;
	}

	if (degc_cali < 38 || degc_cali > 60)
		degc_cali = 53;

	/* mtktspmic_cali_prepare2 (mtk_pmic_efuse.c:180-253). */
	mt6357_auxadc_calc_slope(&chip_cal, 1681, o_vts, o_slope, o_slope_sign, degc_cali);
	mt6357_auxadc_calc_slope(&buck1_cal, 1863, o_vts_2, o_slope, o_slope_sign, degc_cali);
	mt6357_auxadc_calc_slope(&buck2_cal, 1863, o_vts_3, o_slope, o_slope_sign, degc_cali);

	adc->chip_cal = chip_cal;
	adc->buck1_cal = buck1_cal;
	adc->buck2_cal = buck2_cal;

	dev_info(adc->dev,
		 "efuse temp cal: cali_en=%d o_vts=%d/%d/%d slope=%d sign=%d degc=%d\n",
		 adc_cali_en, o_vts, o_vts_2, o_vts_3, o_slope, o_slope_sign,
		 degc_cali);

	return 0;
}

static int mt6357_auxadc_read_raw(struct iio_dev *indio_dev,
				  const struct iio_chan_spec *chan,
				  int *val, int *val2, long mask)
{
	struct mt6357_auxadc *adc = iio_priv(indio_dev);
	const struct mt6357_auxadc_hw_info *info;
	const struct mt6357_temp_cal *cal = NULL;
	int mv, ret;

	info = mt6357_auxadc_get_info(chan);
	if (!info)
		return -EINVAL;

	switch (mask) {
	case IIO_CHAN_INFO_SCALE:
		if (chan->type != IIO_VOLTAGE)
			return -EINVAL;
		*val = info->r_num * MT6357_VOLT_FULL_MV;
		*val2 = info->r_den << info->res;
		return IIO_VAL_FRACTIONAL;

	case IIO_CHAN_INFO_PROCESSED:
		ret = mt6357_auxadc_read_sample(adc, info, val);
		if (ret)
			return ret;

		switch (info->temp_kind) {
		case MT6357_TEMP_CHIP:
			cal = &adc->chip_cal;
			break;
		case MT6357_TEMP_BUCK1:
			cal = &adc->buck1_cal;
			break;
		case MT6357_TEMP_BUCK2:
			cal = &adc->buck2_cal;
			break;
		default:
			break;
		}

		if (cal) {
			mv = mt6357_auxadc_raw_to_mv(info, *val);
			*val = mt6357_auxadc_mv_to_mc(cal, mv);
		} else {
			/* Stock IIO_PROCESSED for non-diode channels is mV. */
			*val = mt6357_auxadc_raw_to_mv(info, *val);
		}
		return IIO_VAL_INT;

	case IIO_CHAN_INFO_RAW:
		ret = mt6357_auxadc_read_sample(adc, info, val);
		if (ret)
			return ret;
		return IIO_VAL_INT;

	default:
		return -EINVAL;
	}
}

static int mt6357_auxadc_read_label(struct iio_dev *indio_dev,
				    const struct iio_chan_spec *chan,
				    char *label)
{
	return sysfs_emit(label, "%s\n", chan->datasheet_name);
}

/* Binding arg is the stock logical channel ID (e.g. 0, 1, 3, 5, 13, 14). */
static int mt6357_auxadc_fwnode_xlate(struct iio_dev *indio_dev,
				      const struct fwnode_reference_args *iiospec)
{
	unsigned int i;

	if (iiospec->nargs != 1)
		return -EINVAL;

	for (i = 0; i < indio_dev->num_channels; i++) {
		if (indio_dev->channels[i].channel == iiospec->args[0])
			return i;
	}

	return -EINVAL;
}

static const struct iio_info mt6357_auxadc_iio_info = {
	.read_raw = mt6357_auxadc_read_raw,
	.read_label = mt6357_auxadc_read_label,
	.fwnode_xlate = mt6357_auxadc_fwnode_xlate,
};

/*
 * Our DT node is a sibling of the MFD node directly under pwrap, so
 * dev->parent already owns the pwrap regmap. Keep fallbacks for placement
 * under another wrapper layout.
 */
static struct regmap *mt6357_auxadc_get_regmap(struct device *dev)
{
	struct platform_device *pwrap_pdev;
	struct device_node *np;
	struct regmap *regmap = NULL;

	if (dev->parent) {
		regmap = dev_get_regmap(dev->parent, NULL);
		if (regmap)
			return regmap;
		if (dev->parent->parent) {
			regmap = dev_get_regmap(dev->parent->parent, NULL);
			if (regmap)
				return regmap;
		}
	}

	np = of_find_compatible_node(NULL, NULL, "mediatek,mt6765-pwrap");
	if (!np)
		return NULL;
	pwrap_pdev = of_find_device_by_node(np);
	of_node_put(np);
	if (!pwrap_pdev)
		return NULL;
	regmap = dev_get_regmap(&pwrap_pdev->dev, NULL);
	platform_device_put(pwrap_pdev);

	return regmap;
}

static int mt6357_auxadc_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct mt6357_auxadc *adc;
	struct iio_dev *indio_dev;
	struct regmap *regmap;
	int ret;

	regmap = mt6357_auxadc_get_regmap(dev);
	if (!regmap)
		return dev_err_probe(dev, -ENODEV, "failed to get PMIC regmap\n");

	indio_dev = devm_iio_device_alloc(dev, sizeof(*adc));
	if (!indio_dev)
		return -ENOMEM;

	adc = iio_priv(indio_dev);
	adc->dev = dev;
	adc->regmap = regmap;

	ret = devm_mutex_init(dev, &adc->lock);
	if (ret)
		return ret;

	/* Read-only calibration setup; never resets the ADC at probe. */
	if (mt6357_auxadc_init_cal(adc)) {
		/* Fall back to stock uncalibrated defaults (adc_cali_en=0 branch). */
		mt6357_auxadc_calc_slope(&adc->chip_cal, 1681, 1600, 0, 0, 50);
		mt6357_auxadc_calc_slope(&adc->buck1_cal, 1863, 1600, 0, 0, 50);
		mt6357_auxadc_calc_slope(&adc->buck2_cal, 1863, 1600, 0, 0, 50);
		dev_warn(dev, "failed to read temperature efuse, using default cal\n");
	}

	indio_dev->name = "mt6357-auxadc";
	indio_dev->info = &mt6357_auxadc_iio_info;
	indio_dev->modes = INDIO_DIRECT_MODE;
	indio_dev->channels = mt6357_auxadc_channels;
	indio_dev->num_channels = ARRAY_SIZE(mt6357_auxadc_channels);

	ret = devm_iio_device_register(dev, indio_dev);
	if (ret)
		return dev_err_probe(dev, ret, "failed to register IIO device\n");

	dev_info(dev, "registered %zu MT6357 PMIC AUXADC channels\n",
		 ARRAY_SIZE(mt6357_auxadc_channels));
	return 0;
}

static const struct of_device_id mt6357_auxadc_of_match[] = {
	{ .compatible = "mediatek,mt6357-auxadc" },
	{ }
};
MODULE_DEVICE_TABLE(of, mt6357_auxadc_of_match);

static const struct platform_device_id mt6357_auxadc_id_table[] = {
	{ "mt6357-auxadc", 0 },
	{ }
};
MODULE_DEVICE_TABLE(platform, mt6357_auxadc_id_table);

static struct platform_driver mt6357_auxadc_driver = {
	.probe = mt6357_auxadc_probe,
	.driver = {
		.name = "mt6357-auxadc",
		.of_match_table = mt6357_auxadc_of_match,
	},
	.id_table = mt6357_auxadc_id_table,
};
module_platform_driver(mt6357_auxadc_driver);

MODULE_AUTHOR("MT6357 AUXADC port for Linux 7.3");
MODULE_DESCRIPTION("MediaTek MT6357 PMIC AUXADC IIO driver");
MODULE_LICENSE("GPL");
