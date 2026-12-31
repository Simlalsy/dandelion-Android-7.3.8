// SPDX-License-Identifier: GPL-2.0
/*
 * GalaxyCore GC5035 RAW10 sensor (Redmi 9A / dandelion front camera)
 *
 * Register tables and the exposure/gain algorithm are taken from the stock
 * Android 4.19 driver gc_gc5035_i/gc_gc5035_i_Sensor.c (MediaTek BSP,
 * GPL-2.0); the V4L2 subdevice skeleton follows this tree's drivers/media/
 * i2c/hi1337.c.  No binary firmware or OTP blob is loaded: the stock OTP
 * (DPC/LSC/AWB) read is intentionally omitted.
 *
 * Wiring (from arch/arm64/boot/dts/mediatek/dandelion/cust_mt6765_camera.dtsi):
 *   I2C bus i2c4 @ 0x11011000, 7-bit address 0x3f (stock 8-bit write 0x7e)
 *   reset  GPIO102 (physical low = reset, active-low reset signal)
 *   MCLK   GPIO100 / CMMCLK1, CAMTG1 (CLK_TOP_CAMTG1_SEL = 103) + CAMTG gate
 *   MIPI   2 data lanes + 1 clock lane, CSI port 2 (SENINF_5)
 *   rails  AVDD 2.8 V (vcama), DVDD 1.2 V (vcamd), DOVDD 1.8 V (vcamio)
 *
 * DT supplies: "avdd", "dovdd", "dvdd"
 * DT clocks:   "mclk" (24 MHz gate of CAMTG1), "camtg" (camsys CLK_CAMTG)
 * DT reset-gpios: MUST use flag 0 (GPIO_ACTIVE_HIGH) - the driver drives the
 *   physical level directly to match stock Vol_Low / Vol_High, and parks it
 *   low on power-off.
 *
 * 8-bit register addresses with page select 0xfe.  Stream on: page 0, 0x3e =
 * 0x91; stream off: 0x3e = 0x01.  Bayer order RGGB (stock RAW_R,
 * MIRROR_FLIP_ENABLE = 0, init table writes 0x17 = 0x80).
 *
 * V4L2_CID_CAMERA_SENSOR_ROTATION is exposed as 90 (anticlockwise), which
 * libcamera reports as the stock ANDROID_SENSOR_ORIENTATION of 270 degrees
 * (getSensorOrientation(idx 1) = 270, clockwise).  This is a static value from
 * the stock tables; verify against the real device before trusting it.
 */

#include <linux/clk.h>
#include <linux/delay.h>
#include <linux/err.h>
#include <linux/gpio/consumer.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/pinctrl/consumer.h>
#include <linux/pm_runtime.h>
#include <linux/regulator/consumer.h>
#include <media/media-entity.h>
#include <media/v4l2-async.h>
#include <media/v4l2-common.h>
#include <media/v4l2-ctrls.h>
#include <media/v4l2-fwnode.h>
#include <media/v4l2-subdev.h>

#define GC5035_MBUS_CODE		MEDIA_BUS_FMT_SRGGB10_1X10
#define GC5035_LANES		2
#define GC5035_LINK_FREQ_224MHZ	224250000ULL
#define GC5035_LINK_FREQ_448MHZ	448500000ULL
#define GC5035_PIXEL_RATE_MAX	179400000ULL
#define GC5035_CHIP_ID		0x5035
#define GC5035_MARGIN		16
#define GC5035_NATIVE_WIDTH	2592
#define GC5035_NATIVE_HEIGHT	1944
#define GC5035_VTS_MAX		(0x3fff & ~3U)
#define GC5035_EXP_MIN		4
#define GC5035_GAIN_MIN		64
#define GC5035_GAIN_MAX		1024
#define GC5035_GAIN_STEP		1
#define GC5035_GAIN_DEF		64
#define GC5035_VBLANK_STEP		4
#define GC5035_MCLK_RATE		26000000
/* Swap the two text tokens if the front preview turns out upside down. */
#define GC5035_ORIENTATION		V4L2_CAMERA_ORIENTATION_FRONT
#define GC5035_SENSOR_ROTATION		90

/*
 * VTS must be a multiple of 4 (set_dummy writes frame_length & ~3); the stock
 * preview/capture VTS 2036 and heights 972/1944 keep every valid VBLANK on the
 * 4-line grid with step 4.  exp_def is half the frame time, as in the stock
 * tables (0x258 .. 0x3f3).
 */
struct gc5035_mode {
	const char *name;
	u32 width;
	u32 height;
	u32 hts_def;
	u32 vts_def;
	u32 exp_def;
	u32 crop_left;
	u32 crop_top;
	u32 crop_width;
	u32 crop_height;
	u64 pixel_rate;
	u32 link_freq_idx;
	const struct reg8 *regs;
	u32 num_regs;
};

struct reg8 {
	u8 reg;
	u8 val;
};

static const struct reg8 gc5035_init_regs[] = {
	{ 0xfc, 0x01 }, { 0xf4, 0x40 }, { 0xf5, 0xe9 }, { 0xf6, 0x14 }, { 0xf8, 0x45 }, { 0xf9, 0x82 },
	{ 0xfa, 0x00 }, { 0xfc, 0x81 }, { 0xfe, 0x00 }, { 0x36, 0x01 }, { 0xd3, 0x87 }, { 0x36, 0x00 },
	{ 0x33, 0x00 }, { 0xfe, 0x03 }, { 0x01, 0xe7 }, { 0xf7, 0x01 }, { 0xfc, 0x8f }, { 0xfc, 0x8f },
	{ 0xfc, 0x8e }, { 0xfe, 0x00 }, { 0xee, 0x30 }, { 0x87, 0x18 }, { 0xfe, 0x01 }, { 0x8c, 0x90 },
	{ 0xfe, 0x00 }, { 0xfe, 0x00 }, { 0x05, 0x02 }, { 0x06, 0xde }, { 0x9d, 0x34 }, { 0x09, 0x00 },
	{ 0x0a, 0x04 }, { 0x0b, 0x00 }, { 0x0c, 0x03 }, { 0x0d, 0x07 }, { 0x0e, 0xa8 }, { 0x0f, 0x0a },
	{ 0x10, 0x30 }, { 0x11, 0x02 }, { 0x17, 0x80 }, { 0x19, 0x05 }, { 0xfe, 0x02 }, { 0x30, 0x03 },
	{ 0x31, 0x03 }, { 0xfe, 0x00 }, { 0xd9, 0xc0 }, { 0x1b, 0x20 }, { 0x21, 0x48 }, { 0x28, 0x22 },
	{ 0x29, 0x58 }, { 0x44, 0x20 }, { 0x4b, 0x10 }, { 0x4e, 0x1a }, { 0x50, 0x11 }, { 0x52, 0x33 },
	{ 0x53, 0x44 }, { 0x55, 0x10 }, { 0x5b, 0x11 }, { 0xc5, 0x02 }, { 0x8c, 0x1a }, { 0xfe, 0x02 },
	{ 0x33, 0x05 }, { 0x32, 0x38 }, { 0xfe, 0x00 }, { 0x91, 0x80 }, { 0x92, 0x28 }, { 0x93, 0x20 },
	{ 0x95, 0xa0 }, { 0x96, 0xe0 }, { 0xd5, 0xfc }, { 0x97, 0x28 }, { 0x16, 0x0c }, { 0x1a, 0x1a },
	{ 0x1f, 0x11 }, { 0x20, 0x10 }, { 0x46, 0x83 }, { 0x4a, 0x04 }, { 0x54, 0x02 }, { 0x62, 0x00 },
	{ 0x72, 0x8f }, { 0x73, 0x89 }, { 0x7a, 0x05 }, { 0x7d, 0xcc }, { 0x90, 0x00 }, { 0xce, 0x18 },
	{ 0xd0, 0xb2 }, { 0xd2, 0x40 }, { 0xe6, 0xe0 }, { 0xfe, 0x01 }, { 0x87, 0x51 }, { 0xfe, 0x02 },
	{ 0x12, 0x01 }, { 0x13, 0x01 }, { 0x14, 0x01 }, { 0x15, 0x02 }, { 0x22, 0x7c }, { 0x91, 0x00 },
	{ 0x92, 0x00 }, { 0x93, 0x00 }, { 0x94, 0x00 }, { 0xfe, 0x00 }, { 0xfc, 0x88 }, { 0xfe, 0x10 },
	{ 0xfe, 0x00 }, { 0xfc, 0x8e }, { 0xfe, 0x00 }, { 0xfe, 0x00 }, { 0xfe, 0x00 }, { 0xfc, 0x88 },
	{ 0xfe, 0x10 }, { 0xfe, 0x00 }, { 0xfc, 0x8e }, { 0xfe, 0x00 }, { 0xb0, 0x6e }, { 0xb1, 0x01 },
	{ 0xb2, 0x00 }, { 0xb3, 0x00 }, { 0xb4, 0x00 }, { 0xb6, 0x00 }, { 0xfe, 0x01 }, { 0x53, 0x00 },
	{ 0x89, 0x03 }, { 0x60, 0x40 }, { 0xfe, 0x01 }, { 0x42, 0x21 }, { 0x49, 0x03 }, { 0x4a, 0xff },
	{ 0x4b, 0xc0 }, { 0x55, 0x00 }, { 0xfe, 0x01 }, { 0x41, 0x28 }, { 0x4c, 0x00 }, { 0x4d, 0x00 },
	{ 0x4e, 0x3c }, { 0x44, 0x08 }, { 0x48, 0x02 }, { 0xfe, 0x01 }, { 0x91, 0x00 }, { 0x92, 0x08 },
	{ 0x93, 0x00 }, { 0x94, 0x07 }, { 0x95, 0x07 }, { 0x96, 0x98 }, { 0x97, 0x0a }, { 0x98, 0x20 },
	{ 0x99, 0x00 }, { 0xfe, 0x03 }, { 0x02, 0x57 }, { 0x03, 0xb7 }, { 0x15, 0x14 }, { 0x18, 0x0f },
	{ 0x21, 0x22 }, { 0x22, 0x07 }, { 0x23, 0x48 }, { 0x24, 0x12 }, { 0x25, 0x28 }, { 0x26, 0x09 },
	{ 0x29, 0x06 }, { 0x2a, 0x58 }, { 0x2b, 0x09 }, { 0xfe, 0x01 }, { 0x8c, 0x10 }, { 0xfe, 0x00 },
	{ 0x3e, 0x01 },
};

static const struct reg8 gc5035_preview_regs[] = {
	{ 0xfe, 0x00 }, { 0x3e, 0x01 }, { 0xfc, 0x01 }, { 0xf4, 0x40 }, { 0xf5, 0xe4 }, { 0xf6, 0x14 },
	{ 0xf8, 0x45 }, { 0xf9, 0x12 }, { 0xfa, 0x01 }, { 0xfc, 0x81 }, { 0xfe, 0x00 }, { 0x36, 0x01 },
	{ 0xd3, 0x87 }, { 0x36, 0x00 }, { 0x33, 0x20 }, { 0xfe, 0x03 }, { 0x01, 0x87 }, { 0xf7, 0x11 },
	{ 0xfc, 0x8f }, { 0xfc, 0x8f }, { 0xfc, 0x8e }, { 0xfe, 0x00 }, { 0xee, 0x30 }, { 0x87, 0x18 },
	{ 0xfe, 0x01 }, { 0x8c, 0x90 }, { 0xfe, 0x00 }, { 0xfe, 0x00 }, { 0x05, 0x02 }, { 0x06, 0xde },
	{ 0x9d, 0x34 }, { 0x09, 0x00 }, { 0x0a, 0x04 }, { 0x0b, 0x00 }, { 0x0c, 0x03 }, { 0x0d, 0x07 },
	{ 0x0e, 0xa8 }, { 0x0f, 0x0a }, { 0x10, 0x30 }, { 0x21, 0x60 }, { 0x29, 0x30 }, { 0x44, 0x18 },
	{ 0x4e, 0x20 }, { 0x8c, 0x20 }, { 0x91, 0x15 }, { 0x92, 0x3a }, { 0x93, 0x20 }, { 0x95, 0x45 },
	{ 0x96, 0x35 }, { 0xd5, 0xf0 }, { 0x97, 0x20 }, { 0x1f, 0x19 }, { 0xce, 0x18 }, { 0xd0, 0xb3 },
	{ 0xfe, 0x02 }, { 0x14, 0x02 }, { 0x15, 0x00 }, { 0xfe, 0x00 }, { 0xfc, 0x88 }, { 0xfe, 0x10 },
	{ 0xfe, 0x00 }, { 0xfc, 0x8e }, { 0xfe, 0x00 }, { 0xfe, 0x00 }, { 0xfe, 0x00 }, { 0xfc, 0x88 },
	{ 0xfe, 0x10 }, { 0xfe, 0x00 }, { 0xfc, 0x8e }, { 0xfe, 0x01 }, { 0x49, 0x00 }, { 0x4a, 0x01 },
	{ 0x4b, 0xf8 }, { 0xfe, 0x01 }, { 0x4e, 0x06 }, { 0x44, 0x02 }, { 0xfe, 0x01 }, { 0x91, 0x00 },
	{ 0x92, 0x04 }, { 0x93, 0x00 }, { 0x94, 0x03 }, { 0x95, 0x03 }, { 0x96, 0xcc }, { 0x97, 0x05 },
	{ 0x98, 0x10 }, { 0x99, 0x00 }, { 0xfe, 0x03 }, { 0x02, 0x58 }, { 0x22, 0x03 }, { 0x26, 0x06 },
	{ 0x29, 0x03 }, { 0x2b, 0x06 }, { 0xfe, 0x01 }, { 0x8c, 0x10 }, { 0xfe, 0x00 }, { 0x3e, 0x91 },
};

static const struct reg8 gc5035_capture_regs[] = {
	{ 0xfe, 0x00 }, { 0x3e, 0x01 }, { 0xfc, 0x01 }, { 0xf4, 0x40 }, { 0xf5, 0xe9 }, { 0xf6, 0x14 },
	{ 0xf8, 0x45 }, { 0xf9, 0x82 }, { 0xfa, 0x00 }, { 0xfc, 0x81 }, { 0xfe, 0x00 }, { 0x36, 0x01 },
	{ 0xd3, 0x87 }, { 0x36, 0x00 }, { 0x33, 0x00 }, { 0xfe, 0x03 }, { 0x01, 0xe7 }, { 0xf7, 0x01 },
	{ 0xfc, 0x8f }, { 0xfc, 0x8f }, { 0xfc, 0x8e }, { 0xfe, 0x00 }, { 0xee, 0x30 }, { 0x87, 0x18 },
	{ 0xfe, 0x01 }, { 0x8c, 0x90 }, { 0xfe, 0x00 }, { 0xfe, 0x00 }, { 0x05, 0x02 }, { 0x06, 0xde },
	{ 0x9d, 0x34 }, { 0x09, 0x00 }, { 0x0a, 0x04 }, { 0x0b, 0x00 }, { 0x0c, 0x03 }, { 0x0d, 0x07 },
	{ 0x0e, 0xa8 }, { 0x0f, 0x0a }, { 0x10, 0x30 }, { 0x21, 0x48 }, { 0x29, 0x58 }, { 0x44, 0x20 },
	{ 0x4e, 0x1a }, { 0x8c, 0x1a }, { 0x91, 0x80 }, { 0x92, 0x28 }, { 0x93, 0x20 }, { 0x95, 0xa0 },
	{ 0x96, 0xe0 }, { 0xd5, 0xfc }, { 0x97, 0x28 }, { 0x1f, 0x11 }, { 0xce, 0x18 }, { 0xd0, 0xb2 },
	{ 0xfe, 0x02 }, { 0x14, 0x01 }, { 0x15, 0x02 }, { 0xfe, 0x00 }, { 0xfc, 0x88 }, { 0xfe, 0x10 },
	{ 0xfe, 0x00 }, { 0xfc, 0x8e }, { 0xfe, 0x00 }, { 0xfe, 0x00 }, { 0xfe, 0x00 }, { 0xfc, 0x88 },
	{ 0xfe, 0x10 }, { 0xfe, 0x00 }, { 0xfc, 0x8e }, { 0xfe, 0x01 }, { 0x49, 0x03 }, { 0x4a, 0xff },
	{ 0x4b, 0xc0 }, { 0xfe, 0x01 }, { 0x4e, 0x3c }, { 0x44, 0x08 }, { 0xfe, 0x01 }, { 0x91, 0x00 },
	{ 0x92, 0x08 }, { 0x93, 0x00 }, { 0x94, 0x07 }, { 0x95, 0x07 }, { 0x96, 0x98 }, { 0x97, 0x0a },
	{ 0x98, 0x20 }, { 0x99, 0x00 }, { 0xfe, 0x03 }, { 0x02, 0x57 }, { 0x22, 0x07 }, { 0x26, 0x09 },
	{ 0x29, 0x06 }, { 0x2b, 0x09 }, { 0xfe, 0x01 }, { 0x8c, 0x10 }, { 0xfe, 0x00 }, { 0x3e, 0x91 },
};

static const s64 gc5035_link_freq_menu[] = {
	GC5035_LINK_FREQ_224MHZ,
	GC5035_LINK_FREQ_448MHZ,
};

static const struct gc5035_mode gc5035_modes[] = {
	/*
	 * Stock winsize[IMGSENSOR_MODE_PREVIEW] bins the full 2592x1944 array
	 * 2x2 to 1296x972; this is the mode the simple pipeline picks for
	 * 1280x960 and smaller preview sizes.
	 */
	{
		.name = "preview_1296x972_30fps",
		.width = 1296,
		.height = 972,
		.hts_def = 1468,
		.vts_def = 2036,
		.exp_def = 1018,
		.crop_left = 0,
		.crop_top = 0,
		.crop_width = 1296,
		.crop_height = 972,
		.pixel_rate = 89700000ULL,
		.link_freq_idx = 0,
		.regs = gc5035_preview_regs,
		.num_regs = ARRAY_SIZE(gc5035_preview_regs),
	},
	/*
	 * Stock winsize[IMGSENSOR_MODE_CAPTURE]: full 2592x1944, cap1 branch
	 * (currefps != 240) of capture_setting().
	 */
	{
		.name = "capture_2592x1944_30fps",
		.width = 2592,
		.height = 1944,
		.hts_def = 2936,
		.vts_def = 2036,
		.exp_def = 1018,
		.crop_left = 0,
		.crop_top = 0,
		.crop_width = 2592,
		.crop_height = 1944,
		.pixel_rate = 179400000ULL,
		.link_freq_idx = 1,
		.regs = gc5035_capture_regs,
		.num_regs = ARRAY_SIZE(gc5035_capture_regs),
	},
};

/* Stock hs_video / slim_video / normal_video modes are not exposed: the first
 * two read a cropped / downscaled window through the sensor's own scaler and
 * the camera sensor core does not model that; normal_video equals preview. */

enum gc5035_pw_pin {
	PIN_DOVDD = 0,
	PIN_DVDD,
	PIN_AVDD,
	PIN_MCLK,
	PIN_RST,
};

struct gc5035_pw_step {
	u8 pin;
	bool high;
	u32 uv;
	u16 delay_ms;
};

static const struct gc5035_pw_step gc5035_power_seq[] = {
	{ PIN_RST, 0, 0, 1 },
	{ PIN_DOVDD, 0, 1800000, 1 },
	{ PIN_DVDD, 0, 1200000, 1 },
	{ PIN_AVDD, 0, 2800000, 1 },
	{ PIN_RST, 1, 0, 1 },
	{ PIN_MCLK, 0, 0, 1 },
};

struct gc5035_sensor {
	struct device *dev;
	struct i2c_client *client;
	struct v4l2_subdev subdev;
	struct media_pad pad;
	struct v4l2_ctrl_handler ctrl_handler;
	struct mutex mutex;

	struct clk *mclk;
	struct clk *camtg;
	bool mclk_on;
	bool pins_active;
	struct regulator *avdd;
	bool avdd_on;
	struct regulator *dvdd;
	bool dvdd_on;
	bool dvdd_voted;
	struct regulator *dovdd;
	bool dovdd_on;
	struct gpio_desc *rst;
	struct pinctrl *pinctrl;
	struct pinctrl_state *pins_mclk_on;
	struct pinctrl_state *pins_mclk_off;

	bool powered;
	bool streaming;
	const struct gc5035_mode *cur_mode;
	u32 cur_vts;
	int cur_exp;
	int cur_gain;

	struct v4l2_ctrl *ctrl_exposure;
	struct v4l2_ctrl *ctrl_vblank;
	struct v4l2_ctrl *ctrl_hblank;
	struct v4l2_ctrl *ctrl_pixel_rate;
	struct v4l2_ctrl *ctrl_link_freq;
};

static inline struct gc5035_sensor *to_gc5035(struct v4l2_subdev *sd)
{
	return container_of(sd, struct gc5035_sensor, subdev);
}

static int gc5035_enable_rail(struct gc5035_sensor *s, struct regulator *r, bool *flag, u32 uv)
{
	int ret;

	if (!r || IS_ERR(r))
		return -ENODEV;
	if (*flag)
		return 0;

	if (r == s->dvdd) {
		ret = regulator_is_enabled(r);
		if (ret < 0)
			return ret;
		if (ret) {
			ret = regulator_get_voltage(r);
			if (ret < 0)
				return ret;
			if (ret != uv)
				return -EBUSY;
		}
	}

	ret = regulator_set_voltage(r, uv, uv);
	if (ret) {
		dev_err(s->dev, "set voltage %u failed: %d\n", uv, ret);
		return ret;
	}
	if (r == s->dvdd)
		s->dvdd_voted = true;
	ret = regulator_enable(r);
	if (ret) {
		dev_err(s->dev, "regulator enable failed: %d\n", ret);
		return ret;
	}
	*flag = true;
	return 0;
}

static void gc5035_disable_rail(struct gc5035_sensor *s, struct regulator *r, bool *flag)
{
	int ret;

	if (*flag) {
		ret = regulator_disable(r);
		if (ret) {
			dev_err(s->dev, "regulator disable failed: %d\n", ret);
			return;
		}
		*flag = false;
	}

	/* Disabled consumers still constrain the other camera's VCAMD voltage. */
	if (r == s->dvdd && s->dvdd_voted) {
		ret = regulator_set_voltage(r, 0, INT_MAX);
		if (ret) {
			dev_err(s->dev, "cannot release VCAMD voltage: %d\n", ret);
			return;
		}
		s->dvdd_voted = false;
	}
}

static void gc5035_mclk_disable(struct gc5035_sensor *s)
{
	int ret;

	if (s->mclk_on) {
		clk_disable_unprepare(s->camtg);
		clk_disable_unprepare(s->mclk);
		s->mclk_on = false;
	}
	if (s->pins_active) {
		ret = pinctrl_select_state(s->pinctrl, s->pins_mclk_off);
		if (ret)
			dev_err(s->dev, "cannot restore idle MCLK pins: %d\n", ret);
		else
			s->pins_active = false;
	}
}

static int gc5035_mclk_enable(struct gc5035_sensor *s)
{
	int ret;

	if (s->mclk_on)
		return 0;
	ret = clk_set_rate(s->mclk, GC5035_MCLK_RATE);
	if (ret)
		return ret;
	if (clk_get_rate(s->mclk) != GC5035_MCLK_RATE)
		return -ERANGE;
	ret = pinctrl_select_state(s->pinctrl, s->pins_mclk_on);
	if (ret)
		return ret;
	s->pins_active = true;
	ret = clk_prepare_enable(s->mclk);
	if (ret)
		goto err_pins;
	ret = clk_prepare_enable(s->camtg);
	if (ret) {
		clk_disable_unprepare(s->mclk);
		goto err_pins;
	}
	s->mclk_on = true;
	return 0;

err_pins:
	gc5035_mclk_disable(s);
	return ret;
}

static void gc5035_step_delay(u16 ms)
{
	if (ms)
		usleep_range((u32)ms * 1000, (u32)ms * 1000 + 200);
}

static int gc5035_power_off(struct gc5035_sensor *s);

static int gc5035_power_on(struct gc5035_sensor *s)
{
	int i, ret;

	if (s->powered)
		return 0;

	for (i = 0; i < ARRAY_SIZE(gc5035_power_seq); i++) {
		const struct gc5035_pw_step *st = &gc5035_power_seq[i];

		ret = 0;
		switch (st->pin) {
		case PIN_DOVDD:
			ret = gc5035_enable_rail(s, s->dovdd, &s->dovdd_on, st->uv);
			break;
		case PIN_DVDD:
			ret = gc5035_enable_rail(s, s->dvdd, &s->dvdd_on, st->uv);
			break;
		case PIN_AVDD:
			ret = gc5035_enable_rail(s, s->avdd, &s->avdd_on, st->uv);
			break;
		case PIN_MCLK:
			ret = gc5035_mclk_enable(s);
			break;
		case PIN_RST:
			ret = gpiod_set_value_cansleep(s->rst, st->high ? 1 : 0);
			break;
		}
		if (ret) {
			dev_err(s->dev, "power_on step %d failed: %d\n", i, ret);
			gc5035_power_off(s);
			return ret;
		}
		gc5035_step_delay(st->delay_ms);
	}
	gc5035_step_delay(5);
	s->powered = true;
	return 0;
}

static int gc5035_power_off(struct gc5035_sensor *s)
{
	int i, ret;

	for (i = ARRAY_SIZE(gc5035_power_seq) - 1; i >= 0; i--) {
		const struct gc5035_pw_step *st = &gc5035_power_seq[i];

		gc5035_step_delay(st->delay_ms);
		switch (st->pin) {
		case PIN_DOVDD:
			gc5035_disable_rail(s, s->dovdd, &s->dovdd_on);
			break;
		case PIN_DVDD:
			gc5035_disable_rail(s, s->dvdd, &s->dvdd_on);
			break;
		case PIN_AVDD:
			gc5035_disable_rail(s, s->avdd, &s->avdd_on);
			break;
		case PIN_MCLK:
			gc5035_mclk_disable(s);
			break;
		case PIN_RST:
			if (gpiod_set_value_cansleep(s->rst, 0))
				dev_err(s->dev, "reset assertion failed\n");
			break;
		}
	}

	ret = gpiod_set_value_cansleep(s->rst, 0);
	gc5035_mclk_disable(s);
	gc5035_disable_rail(s, s->dovdd, &s->dovdd_on);
	gc5035_disable_rail(s, s->dvdd, &s->dvdd_on);
	gc5035_disable_rail(s, s->avdd, &s->avdd_on);
	s->powered = false;
	s->streaming = false;
	if (ret || s->pins_active || s->avdd_on || s->dovdd_on || s->dvdd_on || s->dvdd_voted) {
		dev_err(s->dev, "power cleanup incomplete\n");
		return ret ?: -EIO;
	}
	return 0;
}


static int gc5035_w8(struct gc5035_sensor *s, u8 reg, u8 val)
{
	u8 buf[2] = { reg, val };
	struct i2c_msg msg = {
		.addr = s->client->addr,
		.flags = 0,
		.len = 2,
		.buf = buf,
	};
	int ret = i2c_transfer(s->client->adapter, &msg, 1);

	return ret == 1 ? 0 : (ret < 0 ? ret : -EIO);
}

static int gc5035_r8(struct gc5035_sensor *s, u8 reg, u8 *val)
{
	u8 ptr = reg;
	struct i2c_msg msgs[2] = {
		{ .addr = s->client->addr, .flags = 0, .len = 1, .buf = &ptr },
		{ .addr = s->client->addr, .flags = I2C_M_RD, .len = 1, .buf = val },
	};
	int ret = i2c_transfer(s->client->adapter, msgs, 2);

	return ret == 2 ? 0 : (ret < 0 ? ret : -EIO);
}

static int gc5035_write_table(struct gc5035_sensor *s, const struct reg8 *tbl, u32 n)
{
	u32 i;
	int ret;

	for (i = 0; i < n; i++) {
		ret = gc5035_w8(s, tbl[i].reg, tbl[i].val);
		if (ret) {
			dev_err(s->dev, "I2C write reg 0x%02x failed at idx %u: %d\n",
				tbl[i].reg, i, ret);
			return ret;
		}
	}
	return 0;
}


static int gc5035_write_vts(struct gc5035_sensor *s, u32 vts)
{
	const struct reg8 regs[] = {
		{ 0xfe, 0 }, { 0x41, (vts >> 8) & 0x3f }, { 0x42, vts & 0xff },
	};

	return gc5035_write_table(s, regs, ARRAY_SIZE(regs));
}

static int gc5035_write_gain(struct gc5035_sensor *s, int gain, int shutter)
{
	static const u16 agc_param[17][2] = {
		{ 256, 0 }, { 302, 1 }, { 358, 2 }, { 425, 3 },
		{ 502, 8 }, { 599, 9 }, { 717, 10 }, { 845, 11 },
		{ 998, 12 }, { 1203, 13 }, { 1434, 14 }, { 1710, 15 },
		{ 1997, 16 }, { 2355, 17 }, { 2816, 18 }, { 3318, 19 },
		{ 3994, 20 },
	};
	u32 reg_gain = gain << 2;
	u32 ratio = 256U * shutter / (shutter & ~3U);
	int idx = ARRAY_SIZE(agc_param) - 1;
	u32 temp_gain;
	int ret;

	while (idx && reg_gain < agc_param[idx][0])
		idx--;
	temp_gain = reg_gain * ratio / agc_param[idx][0];
	ret = gc5035_w8(s, 0xfe, 0x00);
	if (ret)
		return ret;
	ret = gc5035_w8(s, 0xb6, agc_param[idx][1]);
	if (ret)
		return ret;
	ret = gc5035_w8(s, 0xb1, (temp_gain >> 8) & 0x0f);
	if (ret)
		return ret;
	return gc5035_w8(s, 0xb2, temp_gain & 0xfc);
}

static int gc5035_write_exposure(struct gc5035_sensor *s, int shutter)
{
	const struct reg8 regs[] = {
		{ 0xfe, 0 }, { 0x03, (shutter >> 8) & 0x3f }, { 0x04, shutter & 0xfc },
	};
	int ret;

	ret = gc5035_write_table(s, regs, ARRAY_SIZE(regs));
	if (ret)
		return ret;
	/* The shutter is quantized to four lines; compensate even if gain did not change. */
	return gc5035_write_gain(s, s->cur_gain, shutter);
}

static int gc5035_check_id(struct gc5035_sensor *s)
{
	u8 b0 = 0, b1 = 0;
	u16 id = 0;
	int ret;

	ret = gc5035_w8(s, 0xfe, 0x00);
	if (ret)
		return ret;
	ret = gc5035_r8(s, 0xf0, &b0);
	if (ret)
		return ret;
	ret = gc5035_r8(s, 0xf1, &b1);
	if (ret)
		return ret;
	id = ((u16)b0 << 8) | b1;
	dev_info(s->dev, "GC5035 raw chip id = 0x%04x (client 0x%02x)\n", id, s->client->addr);
	return id == GC5035_CHIP_ID ? 0 : -ENODEV;
}


static int gc5035_set_stream(struct gc5035_sensor *s, bool on)
{
	int ret;

	ret = gc5035_w8(s, 0xfe, 0x00);
	if (ret)
		return ret;
	ret = gc5035_w8(s, 0x3e, on ? 0x91 : 0x01);
	msleep(3);
	return ret;
}

static int gc5035_stream_on(struct gc5035_sensor *s)
{
	int ret;

	ret = gc5035_write_table(s, gc5035_init_regs, ARRAY_SIZE(gc5035_init_regs));
	if (ret)
		return ret;
	/*
	 * The stock mode tables end with the stream-on pair (0xfe=0, 0x3e=0x91);
	 * keep the sensor in standby until VTS/exposure/gain have been applied.
	 */
	ret = gc5035_write_table(s, s->cur_mode->regs, s->cur_mode->num_regs - 2);
	if (ret)
		return ret;
	ret = gc5035_write_vts(s, s->cur_vts);
	if (ret)
		return ret;
	ret = gc5035_write_exposure(s, s->cur_exp);
	if (ret)
		return ret;

	/* Defer the stock preview table's final stream-on pair until controls are valid. */
	ret = gc5035_set_stream(s, true);
	if (ret && gc5035_set_stream(s, false))
		dev_err(s->dev, "cannot restore standby after failed stream on\n");
	return ret;
}

static int gc5035_s_stream(struct v4l2_subdev *sd, int enable)
{
	struct gc5035_sensor *s = to_gc5035(sd);
	struct v4l2_subdev_state *state;
	int ret = 0, pm_ret;

	state = v4l2_subdev_lock_and_get_active_state(sd);
	if (s->streaming == !!enable)
		goto out;

	if (enable) {
		ret = pm_runtime_resume_and_get(s->dev);
		if (ret < 0)
			goto out;
		ret = gc5035_stream_on(s);
		if (!ret) {
			s->streaming = true;
			goto out;
		}
		dev_err(s->dev, "stream on failed: %d\n", ret);
	} else {
		ret = gc5035_set_stream(s, false);
		if (ret)
			dev_err(s->dev, "stream off failed: %d\n", ret);
		s->streaming = false;
	}

	pm_ret = pm_runtime_put_sync_suspend(s->dev);
	if (pm_ret < 0) {
		dev_err(s->dev, "runtime suspend failed: %d\n", pm_ret);
		if (!ret)
			ret = pm_ret;
	}
out:
	v4l2_subdev_unlock_state(state);
	return ret;
}

static int gc5035_runtime_resume(struct device *dev)
{
	struct v4l2_subdev *sd = i2c_get_clientdata(to_i2c_client(dev));
	struct gc5035_sensor *s = to_gc5035(sd);

	return gc5035_power_on(s);
}

static int gc5035_runtime_suspend(struct device *dev)
{
	struct v4l2_subdev *sd = i2c_get_clientdata(to_i2c_client(dev));
	struct gc5035_sensor *s = to_gc5035(sd);

	return gc5035_power_off(s);
}

/*
 * Program VTS and exposure in an order that never leaves the sensor with a
 * frame length shorter than the exposure:
 *   growing the frame  -> VTS first, then exposure
 *   shrinking it       -> exposure first, then VTS
 * On failure the previous register values are restored as far as possible.
 */
static int gc5035_update_hw(struct gc5035_sensor *s, u32 vts, int shutter)
{
	u32 old_vts = s->cur_vts;
	int old_shutter = s->cur_exp;
	int ret, rollback;

	if (vts == old_vts && shutter == old_shutter)
		return 0;

	if (vts >= old_vts) {
		ret = gc5035_write_vts(s, vts);
		if (ret) {
			rollback = gc5035_write_vts(s, old_vts);
			if (rollback)
				dev_err(s->dev, "VTS restore %u failed: %d\n", old_vts, rollback);
			return ret;
		}
		if (shutter != old_shutter) {
			ret = gc5035_write_exposure(s, shutter);
			if (ret) {
				rollback = gc5035_write_exposure(s, old_shutter);
				if (rollback)
					dev_err(s->dev, "exposure restore %d failed: %d\n",
						old_shutter, rollback);
				rollback = gc5035_write_vts(s, old_vts);
				if (rollback)
					dev_err(s->dev, "VTS restore %u failed: %d\n", old_vts, rollback);
				return ret;
			}
		}
	} else {
		if (shutter != old_shutter) {
			ret = gc5035_write_exposure(s, shutter);
			if (ret) {
				rollback = gc5035_write_exposure(s, old_shutter);
				if (rollback)
					dev_err(s->dev, "exposure restore %d failed: %d\n",
						old_shutter, rollback);
				return ret;
			}
		}
		ret = gc5035_write_vts(s, vts);
		if (ret) {
			rollback = gc5035_write_vts(s, old_vts);
			if (rollback)
				dev_err(s->dev, "VTS restore %u failed: %d\n", old_vts, rollback);
			if (shutter != old_shutter) {
				rollback = gc5035_write_exposure(s, old_shutter);
				if (rollback)
					dev_err(s->dev, "exposure restore %d failed: %d\n",
						old_shutter, rollback);
			}
			return ret;
		}
	}
	s->cur_vts = vts;
	s->cur_exp = shutter;
	return 0;
}

static int gc5035_s_ctrl(struct v4l2_ctrl *ctrl)
{
	struct gc5035_sensor *s = container_of(ctrl->handler, struct gc5035_sensor, ctrl_handler);
	u32 vts;
	int ret, shutter;

	switch (ctrl->id) {
	case V4L2_CID_EXPOSURE:
		if (ctrl->val < GC5035_EXP_MIN || ctrl->val > (int)s->cur_vts - GC5035_MARGIN)
			return -ERANGE;
		if (s->streaming) {
			ret = gc5035_write_exposure(s, ctrl->val);
			if (ret)
				return ret;
		}
		s->cur_exp = ctrl->val;
		break;
	case V4L2_CID_ANALOGUE_GAIN:
		if (s->streaming) {
			ret = gc5035_write_gain(s, ctrl->val, s->cur_exp);
			if (ret) {
				int rollback = gc5035_write_gain(s, s->cur_gain, s->cur_exp);

				if (rollback)
					dev_err(s->dev, "gain restore %d failed: %d\n",
						s->cur_gain, rollback);
				return ret;
			}
		}
		s->cur_gain = ctrl->val;
		break;
	case V4L2_CID_VBLANK:
		vts = s->cur_mode->height + ctrl->val;
		if (vts < s->cur_mode->vts_def || vts > GC5035_VTS_MAX)
			return -ERANGE;
		shutter = clamp(s->cur_exp, GC5035_EXP_MIN, (int)vts - GC5035_MARGIN);
		if (s->streaming) {
			/* Also updates s->cur_vts / s->cur_exp on success. */
			ret = gc5035_update_hw(s, vts, shutter);
			if (ret)
				return ret;
		} else {
			s->cur_vts = vts;
			s->cur_exp = shutter;
		}
		ret = __v4l2_ctrl_modify_range(s->ctrl_exposure, GC5035_EXP_MIN,
					       (int)vts - GC5035_MARGIN, 1, shutter);
		if (ret)
			return ret;
		break;
	/*
	 * Read-only mode parameters: rewritten by gc5035_set_fmt(); the ctrl
	 * framework still routes their stored values through here.
	 */
	case V4L2_CID_LINK_FREQ:
	case V4L2_CID_PIXEL_RATE:
	case V4L2_CID_HBLANK:
		break;
	default:
		return -EINVAL;
	}
	return 0;
}

static int gc5035_enum_mbus_code(struct v4l2_subdev *sd,
			      struct v4l2_subdev_state *state,
			      struct v4l2_subdev_mbus_code_enum *code)
{
	if (code->index)
		return -EINVAL;
	code->code = GC5035_MBUS_CODE;
	return 0;
}

static int gc5035_enum_frame_size(struct v4l2_subdev *sd,
			       struct v4l2_subdev_state *state,
			       struct v4l2_subdev_frame_size_enum *fse)
{
	const struct gc5035_mode *mode;

	if (fse->code != GC5035_MBUS_CODE || fse->index >= ARRAY_SIZE(gc5035_modes))
		return -EINVAL;
	mode = &gc5035_modes[fse->index];
	fse->min_width = mode->width;
	fse->max_width = mode->width;
	fse->min_height = mode->height;
	fse->max_height = mode->height;
	return 0;
}

static int gc5035_set_fmt(struct v4l2_subdev *sd, struct v4l2_subdev_state *state,
		       struct v4l2_subdev_format *fmt)
{
	struct gc5035_sensor *s = to_gc5035(sd);
	const struct gc5035_mode *mode;
	struct v4l2_mbus_framefmt *mf;
	s64 hblank, vblank_min, vblank_max;

	mode = (const struct gc5035_mode *)v4l2_find_nearest_size(gc5035_modes,
				      ARRAY_SIZE(gc5035_modes), width, height,
				      fmt->format.width, fmt->format.height);
	fmt->format.code = GC5035_MBUS_CODE;
	fmt->format.width = mode->width;
	fmt->format.height = mode->height;
	fmt->format.field = V4L2_FIELD_NONE;
	fmt->format.colorspace = V4L2_COLORSPACE_SRGB;
	fmt->format.xfer_func = V4L2_XFER_FUNC_DEFAULT;
	fmt->format.ycbcr_enc = V4L2_YCBCR_ENC_DEFAULT;
	fmt->format.quantization = V4L2_QUANTIZATION_DEFAULT;

	mf = v4l2_subdev_state_get_format(state, 0);
	*mf = fmt->format;

	if (fmt->which != V4L2_SUBDEV_FORMAT_ACTIVE)
		return 0;
	if (s->streaming)
		return -EBUSY;

	/*
	 * The simple pipeline probes every enumerated size with ActiveFormat
	 * set_fmt calls before configuring the chosen one; keep the read-only
	 * mode controls and the mode-dependent ranges in sync every time.
	 * Called with s->mutex held, so only unlocked __v4l2_ctrl_* helpers.
	 */
	s->cur_mode = mode;
	s->cur_vts = mode->vts_def;
	s->cur_exp = mode->exp_def;

	hblank = (s64)mode->hts_def - (s64)mode->width;
	vblank_min = (s64)mode->vts_def - (s64)mode->height;
	vblank_max = (s64)GC5035_VTS_MAX - (s64)mode->height;

	__v4l2_ctrl_s_ctrl(s->ctrl_link_freq, mode->link_freq_idx);
	__v4l2_ctrl_s_ctrl_int64(s->ctrl_pixel_rate, mode->pixel_rate);
	__v4l2_ctrl_modify_range(s->ctrl_hblank, hblank, hblank, 1, hblank);
	__v4l2_ctrl_modify_range(s->ctrl_vblank, vblank_min, vblank_max,
				 GC5035_VBLANK_STEP, vblank_min);
	__v4l2_ctrl_s_ctrl(s->ctrl_vblank, (s32)vblank_min);
	__v4l2_ctrl_modify_range(s->ctrl_exposure, GC5035_EXP_MIN,
				 (s64)mode->vts_def - GC5035_MARGIN, 1, mode->exp_def);
	__v4l2_ctrl_s_ctrl(s->ctrl_exposure, mode->exp_def);
	return 0;
}

/*
 * libcamera's CameraSensorRaw::init() refuses a sensor without these
 * selection targets.  CROP describes the rectangle the current mode reads
 * out; CROP_DEFAULT/CROP_BOUNDS/NATIVE_SIZE describe the full pixel array.
 * The GC5035 scaler modes (hs/slim video) are not exposed, so the readout
 * rectangle always equals the mode size.
 */
static int gc5035_get_selection(struct v4l2_subdev *sd,
				struct v4l2_subdev_state *state,
				struct v4l2_subdev_selection *sel)
{
	struct gc5035_sensor *s = to_gc5035(sd);

	switch (sel->target) {
	case V4L2_SEL_TGT_CROP:
		sel->r.left = s->cur_mode->crop_left;
		sel->r.top = s->cur_mode->crop_top;
		sel->r.width = s->cur_mode->crop_width;
		sel->r.height = s->cur_mode->crop_height;
		sel->flags = 0;
		return 0;
	case V4L2_SEL_TGT_CROP_DEFAULT:
	case V4L2_SEL_TGT_CROP_BOUNDS:
	case V4L2_SEL_TGT_NATIVE_SIZE:
		sel->r.left = 0;
		sel->r.top = 0;
		sel->r.width = GC5035_NATIVE_WIDTH;
		sel->r.height = GC5035_NATIVE_HEIGHT;
		sel->flags = 0;
		return 0;
	default:
		return -EINVAL;
	}
}

static int gc5035_init_state(struct v4l2_subdev *sd, struct v4l2_subdev_state *state)
{
	struct v4l2_mbus_framefmt *mf = v4l2_subdev_state_get_format(state, 0);

	mf->code = GC5035_MBUS_CODE;
	mf->width = gc5035_modes[0].width;
	mf->height = gc5035_modes[0].height;
	mf->field = V4L2_FIELD_NONE;
	mf->colorspace = V4L2_COLORSPACE_SRGB;
	mf->xfer_func = V4L2_XFER_FUNC_DEFAULT;
	mf->ycbcr_enc = V4L2_YCBCR_ENC_DEFAULT;
	mf->quantization = V4L2_QUANTIZATION_DEFAULT;
	return 0;
}

static const struct v4l2_ctrl_ops gc5035_ctrl_ops = {
	.s_ctrl = gc5035_s_ctrl,
};

static const struct v4l2_subdev_video_ops gc5035_video_ops = {
	.s_stream = gc5035_s_stream,
};

static const struct v4l2_subdev_pad_ops gc5035_pad_ops = {
	.enum_mbus_code = gc5035_enum_mbus_code,
	.enum_frame_size = gc5035_enum_frame_size,
	.get_fmt = v4l2_subdev_get_fmt,
	.set_fmt = gc5035_set_fmt,
	.get_selection = gc5035_get_selection,
};

static const struct v4l2_subdev_ops gc5035_subdev_ops = {
	.video = &gc5035_video_ops,
	.pad = &gc5035_pad_ops,
};

static const struct v4l2_subdev_internal_ops gc5035_internal_ops = {
	.init_state = gc5035_init_state,
};

static const struct media_entity_operations gc5035_entity_ops = {
	.link_validate = v4l2_subdev_link_validate,
};

static int gc5035_init_controls(struct gc5035_sensor *s)
{
	struct v4l2_ctrl_handler *hdl = &s->ctrl_handler;
	const struct gc5035_mode *mode = s->cur_mode;
	s64 hblank = (s64)mode->hts_def - (s64)mode->width;
	s64 vblank_min = (s64)mode->vts_def - (s64)mode->height;
	s64 vblank_max = (s64)GC5035_VTS_MAX - (s64)mode->height;

	v4l2_ctrl_handler_init(hdl, 9);
	hdl->lock = &s->mutex;

	s->ctrl_link_freq = v4l2_ctrl_new_int_menu(hdl, &gc5035_ctrl_ops,
						   V4L2_CID_LINK_FREQ,
						   ARRAY_SIZE(gc5035_link_freq_menu) - 1,
						   mode->link_freq_idx,
						   gc5035_link_freq_menu);
	if (s->ctrl_link_freq)
		s->ctrl_link_freq->flags |= V4L2_CTRL_FLAG_READ_ONLY;

	s->ctrl_pixel_rate = v4l2_ctrl_new_std(hdl, &gc5035_ctrl_ops,
					       V4L2_CID_PIXEL_RATE, 0,
					       GC5035_PIXEL_RATE_MAX, 1, mode->pixel_rate);

	s->ctrl_hblank = v4l2_ctrl_new_std(hdl, &gc5035_ctrl_ops,
					   V4L2_CID_HBLANK, hblank, hblank, 1, hblank);
	if (s->ctrl_hblank)
		s->ctrl_hblank->flags |= V4L2_CTRL_FLAG_READ_ONLY;

	/*
	 * Stock libcameracustom: getSensorFacingDirection(idx 1) = 1 (front),
	 * getSensorOrientation(idx 1) = 270 (ANDROID_SENSOR_ORIENTATION,
	 * clockwise).  libcamera reads the anticlockwise V4L2 control and
	 * reports (360 - rot) % 360, so 90 here yields the stock 270.
	 * The physical mounting orientation still has to be confirmed on the
	 * real device; swap GC5035_SENSOR_ROTATION's definition if the preview
	 * arrives upside down.
	 */
	v4l2_ctrl_new_std_menu(hdl, NULL, V4L2_CID_CAMERA_ORIENTATION,
			       V4L2_CAMERA_ORIENTATION_EXTERNAL, 0,
			       GC5035_ORIENTATION);

	v4l2_ctrl_new_std(hdl, NULL, V4L2_CID_CAMERA_SENSOR_ROTATION,
			  0, 359, 1, GC5035_SENSOR_ROTATION);

	s->ctrl_vblank = v4l2_ctrl_new_std(hdl, &gc5035_ctrl_ops, V4L2_CID_VBLANK,
					   vblank_min, vblank_max, GC5035_VBLANK_STEP,
					   vblank_min);

	s->ctrl_exposure = v4l2_ctrl_new_std(hdl, &gc5035_ctrl_ops, V4L2_CID_EXPOSURE,
					     GC5035_EXP_MIN,
					     (s64)mode->vts_def - GC5035_MARGIN,
					     1, mode->exp_def);

	v4l2_ctrl_new_std(hdl, &gc5035_ctrl_ops, V4L2_CID_ANALOGUE_GAIN,
			  GC5035_GAIN_MIN, GC5035_GAIN_MAX, GC5035_GAIN_STEP,
			  GC5035_GAIN_DEF);

	if (hdl->error) {
		int ret = hdl->error;

		v4l2_ctrl_handler_free(hdl);
		return ret;
	}

	s->subdev.ctrl_handler = hdl;
	return 0;
}

static int gc5035_parse_fwnode(struct gc5035_sensor *s)
{
	struct fwnode_handle *ep;
	struct v4l2_fwnode_endpoint ep_cfg = {
		.bus_type = V4L2_MBUS_CSI2_DPHY,
	};
	int ret;

	ep = fwnode_graph_get_endpoint_by_id(dev_fwnode(s->dev), 0, 0,
					     FWNODE_GRAPH_ENDPOINT_NEXT);
	if (!ep)
		return dev_err_probe(s->dev, -EINVAL, "missing port endpoint\n");

	ret = v4l2_fwnode_endpoint_parse(ep, &ep_cfg);
	if (ret) {
		dev_err(s->dev, "failed to parse endpoint: %d\n", ret);
		goto out;
	}
	if (ep_cfg.bus_type != V4L2_MBUS_CSI2_DPHY) {
		dev_err(s->dev, "unsupported bus type %u\n", ep_cfg.bus_type);
		ret = -EINVAL;
		goto out;
	}
	if (ep_cfg.bus.mipi_csi2.num_data_lanes != GC5035_LANES) {
		dev_err(s->dev, "data-lanes count %u != expected %u\n",
			ep_cfg.bus.mipi_csi2.num_data_lanes, GC5035_LANES);
		ret = -EINVAL;
		goto out;
	}

out:
	fwnode_handle_put(ep);
	return ret;
}

static int gc5035_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	struct gc5035_sensor *s;
	int ret, off_ret;

	s = devm_kzalloc(dev, sizeof(*s), GFP_KERNEL);
	if (!s)
		return -ENOMEM;
	s->dev = dev;
	s->client = client;
	s->cur_mode = &gc5035_modes[0];
	s->cur_vts = s->cur_mode->vts_def;
	s->cur_exp = s->cur_mode->exp_def;
	s->cur_gain = GC5035_GAIN_DEF;

	ret = gc5035_parse_fwnode(s);
	if (ret)
		return ret;

	if (!dev->pm_domain)
		return dev_err_probe(dev, -ENODEV, "missing camera power domain\n");
	s->mclk = devm_clk_get(dev, "mclk");
	if (IS_ERR(s->mclk))
		return dev_err_probe(dev, PTR_ERR(s->mclk), "failed to get mclk\n");
	s->camtg = devm_clk_get(dev, "camtg");
	if (IS_ERR(s->camtg))
		return dev_err_probe(dev, PTR_ERR(s->camtg),
				     "failed to get camtg clock\n");

	s->avdd = devm_regulator_get(dev, "avdd");
	if (IS_ERR(s->avdd))
		return dev_err_probe(dev, PTR_ERR(s->avdd), "failed to get avdd\n");
	s->dovdd = devm_regulator_get(dev, "dovdd");
	if (IS_ERR(s->dovdd))
		return dev_err_probe(dev, PTR_ERR(s->dovdd), "failed to get dovdd\n");
	s->dvdd = devm_regulator_get_optional(dev, "dvdd");
	if (IS_ERR(s->dvdd)) {
		if (PTR_ERR(s->dvdd) == -ENODEV)
			return dev_err_probe(dev, -ENODEV, "missing required dvdd-supply\n");
		return PTR_ERR(s->dvdd);
	}
	s->rst = devm_gpiod_get(dev, "reset", GPIOD_OUT_LOW);
	if (IS_ERR(s->rst))
		return dev_err_probe(dev, PTR_ERR(s->rst), "failed to get reset-gpios\n");

	s->pinctrl = devm_pinctrl_get(dev);
	if (IS_ERR(s->pinctrl))
		return dev_err_probe(dev, PTR_ERR(s->pinctrl), "missing pinctrl\n");
	s->pins_mclk_on = pinctrl_lookup_state(s->pinctrl, "mclk-on");
	if (IS_ERR(s->pins_mclk_on))
		return dev_err_probe(dev, PTR_ERR(s->pins_mclk_on), "missing mclk-on\n");
	s->pins_mclk_off = pinctrl_lookup_state(s->pinctrl, "mclk-off");
	if (IS_ERR(s->pins_mclk_off))
		return dev_err_probe(dev, PTR_ERR(s->pins_mclk_off), "missing mclk-off\n");

	v4l2_i2c_subdev_init(&s->subdev, client, &gc5035_subdev_ops);
	s->subdev.dev = dev;
	s->subdev.internal_ops = &gc5035_internal_ops;
	s->subdev.flags |= V4L2_SUBDEV_FL_HAS_DEVNODE;
	s->subdev.entity.ops = &gc5035_entity_ops;
	s->subdev.entity.function = MEDIA_ENT_F_CAM_SENSOR;
	s->pad.flags = MEDIA_PAD_FL_SOURCE;

	mutex_init(&s->mutex);

	ret = gc5035_init_controls(s);
	if (ret)
		goto err_mutex;

	ret = media_entity_pads_init(&s->subdev.entity, 1, &s->pad);
	if (ret)
		goto err_ctrl;

	s->subdev.state_lock = &s->mutex;
	ret = v4l2_subdev_init_finalize(&s->subdev);
	if (ret)
		goto err_entity;

	ret = gc5035_power_on(s);
	if (ret)
		goto err_finalize;
	usleep_range(2000, 3000);
	ret = gc5035_check_id(s);
	off_ret = gc5035_power_off(s);
	if (!ret)
		ret = off_ret;
	if (ret)
		goto err_finalize;

	ret = pm_runtime_set_suspended(dev);
	if (ret)
		goto err_finalize;
	pm_runtime_enable(dev);

	ret = v4l2_async_register_subdev_sensor(&s->subdev);
	if (ret)
		goto err_pm;

	dev_info(dev, "registered gc5035 V4L2 subdev\n");
	return 0;

err_pm:
	pm_runtime_disable(dev);
err_finalize:
	v4l2_subdev_cleanup(&s->subdev);
err_entity:
	media_entity_cleanup(&s->subdev.entity);
err_ctrl:
	v4l2_ctrl_handler_free(&s->ctrl_handler);
err_mutex:
	mutex_destroy(&s->mutex);
	return ret;
}

static void gc5035_remove(struct i2c_client *client)
{
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct gc5035_sensor *s = to_gc5035(sd);

	v4l2_async_unregister_subdev(&s->subdev);
	v4l2_subdev_cleanup(&s->subdev);
	media_entity_cleanup(&s->subdev.entity);
	v4l2_ctrl_handler_free(&s->ctrl_handler);
	mutex_destroy(&s->mutex);

	pm_runtime_disable(&client->dev);
	if (s->powered || s->pins_active || s->avdd_on || s->dvdd_on ||
	    s->dovdd_on || s->dvdd_voted)
		gc5035_power_off(s);
	pm_runtime_set_suspended(&client->dev);
}

static const struct of_device_id gc5035_of_match[] = {
	{ .compatible = "galaxycore,gc5035" },
	/* Spelling used by the cam-dt bring-up DTB (cam-gc5035-sub-p2.dtb). */
	{ .compatible = "galaxy,gc5035" },
	{ /* sentinel */ }
};
MODULE_DEVICE_TABLE(of, gc5035_of_match);

static const struct i2c_device_id gc5035_id_table[] = {
	{ "gc5035", 0 },
	{ /* sentinel */ }
};
MODULE_DEVICE_TABLE(i2c, gc5035_id_table);

static const struct dev_pm_ops gc5035_pm_ops = {
	SET_RUNTIME_PM_OPS(gc5035_runtime_suspend, gc5035_runtime_resume, NULL)
};

static struct i2c_driver gc5035_i2c_driver = {
	.driver = {
		.name = "gc5035",
		.pm = &gc5035_pm_ops,
		.of_match_table = gc5035_of_match,
	},
	.probe = gc5035_probe,
	.remove = gc5035_remove,
	.id_table = gc5035_id_table,
};

module_i2c_driver(gc5035_i2c_driver);

MODULE_DESCRIPTION("GalaxyCore GC5035 RAW10 sensor (Redmi 9A front)");
MODULE_LICENSE("GPL");
