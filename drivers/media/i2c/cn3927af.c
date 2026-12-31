// SPDX-License-Identifier: GPL-2.0
/*
 * V4L2 subdev driver for the ChipNext CN3927AF camera voice coil motor.
 *
 * Protocol and power sequencing derived from MT6765 dandelion stock 4.19
 * drivers/misc/mediatek/lens/main/common/cn3927af/CN3927AF.c (GPL) and the
 * on-device-verified dandelion bring-up driver in phhusson/gki_world
 * (patches/0023-gkiw-mt6765-cn3927af.patch, GPL-2.0):
 *   - 7-bit I2C address 0x0c on camera I2C bus (400 kHz).
 *   - Registerless 10-bit DAC: write { pos >> 4, (pos & 0xf) << 4 }.
 *   - Both rails (vcamio 1.8V I/O and vldo28 2.8V VCM) enabled on session power-on;
 *     EDLC mode sequence (6 raw 16-bit words with 1-2 ms inter-word spacing) sent
 *     after 5 ms rail settle; position writes followed by 20 ms DAC settle.
 *   - Power stays enabled while the subdev is open or while a sysfs session hold
 *     is active; lens parks at DAC 0 before rails are disabled on last close.
 *
 * Exposes V4L2_CID_FOCUS_ABSOLUTE (0..1023) and MEDIA_ENT_F_LENS for libcamera
 * CameraLens discovery, plus phhusson-compatible `position` and `power_state`
 * sysfs attributes for hardware bring-up and diagnostics.
 */

#include <linux/delay.h>
#include <linux/device.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/regulator/consumer.h>
#include <linux/sysfs.h>
#include <media/v4l2-ctrls.h>
#include <media/v4l2-device.h>
#include <media/v4l2-event.h>

#define CN3927AF_NAME		"cn3927af"
#define CN3927AF_MAX_POS	1023

static const char * const cn3927af_supply_names[] = {
	"vcamio",	/* 1.8V camera I/O rail (phhusson vin-supply) */
	"vldo28",	/* 2.8V VCM coil rail (phhusson vdd-supply) */
};

static const u8 cn3927af_edlc[][2] = {
	{ 0x80, 0x00 }, { 0x00, 0x00 }, { 0xec, 0xa3 },
	{ 0xa1, 0x14 }, { 0xf2, 0xf0 }, { 0xdc, 0x51 },
};

struct cn3927af_device {
	struct i2c_client *client;
	struct v4l2_ctrl_handler ctrls;
	struct v4l2_subdev sd;
	struct regulator_bulk_data supplies[2];
	struct mutex lock;
	unsigned int position;
	unsigned int open_cnt;
	bool powered;
};

static inline struct cn3927af_device *sd_to_cn3927af(struct v4l2_subdev *sd)
{
	return container_of(sd, struct cn3927af_device, sd);
}

static int cn3927af_write_bytes(struct cn3927af_device *priv, const u8 *buf, int len)
{
	int ret = i2c_master_send(priv->client, buf, len);

	return ret == len ? 0 : (ret < 0 ? ret : -EIO);
}

static int cn3927af_edlc_init(struct cn3927af_device *priv)
{
	int i, ret;

	for (i = 0; i < ARRAY_SIZE(cn3927af_edlc); i++) {
		ret = cn3927af_write_bytes(priv, cn3927af_edlc[i], 2);
		if (ret)
			return ret;
		usleep_range(1000, 2000);
	}
	return 0;
}

static int cn3927af_set_pos_locked(struct cn3927af_device *priv, unsigned int pos)
{
	u8 buf[2] = { pos >> 4, (pos & 0xf) << 4 };
	int ret;

	if (pos > CN3927AF_MAX_POS)
		return -EINVAL;
	ret = cn3927af_write_bytes(priv, buf, 2);
	if (ret)
		return ret;
	usleep_range(20000, 21000);
	priv->position = pos;
	return 0;
}

static int cn3927af_read_pos_locked(struct cn3927af_device *priv, unsigned int *pos,
				   u8 raw[2])
{
	int ret = i2c_master_recv(priv->client, raw, 2);

	if (ret < 0)
		return ret;
	if (ret != 2)
		return -EIO;
	*pos = ((unsigned int)raw[0] << 4) | ((unsigned int)raw[1] >> 4);
	return 0;
}

static int cn3927af_power_on_locked(struct cn3927af_device *priv)
{
	int ret;

	if (priv->powered)
		return 0;

	ret = regulator_bulk_enable(ARRAY_SIZE(priv->supplies), priv->supplies);
	if (ret)
		return ret;
	usleep_range(5000, 6000);

	ret = cn3927af_edlc_init(priv);
	if (ret) {
		regulator_bulk_disable(ARRAY_SIZE(priv->supplies), priv->supplies);
		return ret;
	}

	priv->powered = true;
	if (priv->position)
		cn3927af_set_pos_locked(priv, priv->position);
	return 0;
}

static void cn3927af_power_off_locked(struct cn3927af_device *priv)
{
	if (!priv->powered)
		return;

	cn3927af_set_pos_locked(priv, 0);
	usleep_range(5000, 6000);
	regulator_bulk_disable(ARRAY_SIZE(priv->supplies), priv->supplies);
	priv->powered = false;
}

static int cn3927af_set_ctrl(struct v4l2_ctrl *ctrl)
{
	struct cn3927af_device *priv =
		container_of(ctrl->handler, struct cn3927af_device, ctrls);
	int ret = 0;

	if (ctrl->id != V4L2_CID_FOCUS_ABSOLUTE)
		return -EINVAL;

	mutex_lock(&priv->lock);
	ret = cn3927af_power_on_locked(priv);
	if (!ret)
		ret = cn3927af_set_pos_locked(priv, ctrl->val);
	mutex_unlock(&priv->lock);
	return ret;
}

static const struct v4l2_ctrl_ops cn3927af_ctrl_ops = {
	.s_ctrl = cn3927af_set_ctrl,
};

static int cn3927af_open(struct v4l2_subdev *sd, struct v4l2_subdev_fh *fh)
{
	struct cn3927af_device *priv = sd_to_cn3927af(sd);
	int ret;

	mutex_lock(&priv->lock);
	ret = cn3927af_power_on_locked(priv);
	if (!ret)
		priv->open_cnt++;
	mutex_unlock(&priv->lock);
	return ret;
}

static int cn3927af_close(struct v4l2_subdev *sd, struct v4l2_subdev_fh *fh)
{
	struct cn3927af_device *priv = sd_to_cn3927af(sd);

	mutex_lock(&priv->lock);
	if (priv->open_cnt)
		priv->open_cnt--;
	if (!priv->open_cnt)
		cn3927af_power_off_locked(priv);
	mutex_unlock(&priv->lock);
	return 0;
}

static const struct v4l2_subdev_internal_ops cn3927af_int_ops = {
	.open = cn3927af_open,
	.close = cn3927af_close,
};

static const struct v4l2_subdev_core_ops cn3927af_core_ops = {
	.log_status = v4l2_ctrl_subdev_log_status,
	.subscribe_event = v4l2_ctrl_subdev_subscribe_event,
	.unsubscribe_event = v4l2_event_subdev_unsubscribe,
};

static const struct v4l2_subdev_ops cn3927af_ops = {
	.core = &cn3927af_core_ops,
};

static ssize_t position_show(struct device *dev,
			     struct device_attribute *attr, char *buf)
{
	struct cn3927af_device *priv = dev_get_drvdata(dev);
	unsigned int pos = 0;
	u8 raw[2] = { 0, 0 };
	int ret;

	mutex_lock(&priv->lock);
	ret = cn3927af_power_on_locked(priv);
	if (!ret)
		ret = cn3927af_read_pos_locked(priv, &pos, raw);
	mutex_unlock(&priv->lock);
	if (ret)
		return ret;
	return sysfs_emit(buf, "%u\n", pos);
}

static ssize_t position_store(struct device *dev,
			      struct device_attribute *attr, const char *buf,
			      size_t count)
{
	struct cn3927af_device *priv = dev_get_drvdata(dev);
	unsigned int pos;
	int ret;

	ret = kstrtouint(buf, 0, &pos);
	if (ret)
		return ret;
	if (pos > CN3927AF_MAX_POS)
		return -EINVAL;

	mutex_lock(&priv->lock);
	ret = cn3927af_power_on_locked(priv);
	if (!ret)
		ret = cn3927af_set_pos_locked(priv, pos);
	mutex_unlock(&priv->lock);
	return ret ? ret : count;
}
static DEVICE_ATTR_RW(position);

static ssize_t position_raw_show(struct device *dev,
				 struct device_attribute *attr, char *buf)
{
	struct cn3927af_device *priv = dev_get_drvdata(dev);
	unsigned int pos = 0;
	u8 raw[2] = { 0, 0 };
	int ret;

	mutex_lock(&priv->lock);
	ret = cn3927af_power_on_locked(priv);
	if (!ret)
		ret = cn3927af_read_pos_locked(priv, &pos, raw);
	mutex_unlock(&priv->lock);
	if (ret)
		return ret;
	return sysfs_emit(buf, "%u 0x%02x%02x\n", pos, raw[0], raw[1]);
}
static DEVICE_ATTR_RO(position_raw);

static ssize_t power_state_show(struct device *dev,
				struct device_attribute *attr, char *buf)
{
	struct cn3927af_device *priv = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%d\n", priv->powered ? 1 : 0);
}

static ssize_t power_state_store(struct device *dev,
				 struct device_attribute *attr, const char *buf,
				 size_t count)
{
	struct cn3927af_device *priv = dev_get_drvdata(dev);
	unsigned int val;
	int ret = 0;

	ret = kstrtouint(buf, 0, &val);
	if (ret)
		return ret;

	mutex_lock(&priv->lock);
	if (val)
		ret = cn3927af_power_on_locked(priv);
	else
		cn3927af_power_off_locked(priv);
	mutex_unlock(&priv->lock);
	return ret ? ret : count;
}
static DEVICE_ATTR_RW(power_state);

static struct attribute *cn3927af_attrs[] = {
	&dev_attr_position.attr,
	&dev_attr_position_raw.attr,
	&dev_attr_power_state.attr,
	NULL,
};

static const struct attribute_group cn3927af_attr_group = {
	.attrs = cn3927af_attrs,
};

static int cn3927af_system_suspend(struct device *dev)
{
	struct cn3927af_device *priv = dev_get_drvdata(dev);

	mutex_lock(&priv->lock);
	cn3927af_power_off_locked(priv);
	mutex_unlock(&priv->lock);
	return 0;
}

static int cn3927af_system_resume(struct device *dev)
{
	struct cn3927af_device *priv = dev_get_drvdata(dev);
	int ret = 0;

	mutex_lock(&priv->lock);
	if (priv->open_cnt)
		ret = cn3927af_power_on_locked(priv);
	mutex_unlock(&priv->lock);
	return ret;
}

static int cn3927af_probe(struct i2c_client *client)
{
	struct cn3927af_device *priv;
	struct v4l2_ctrl_handler *hdl;
	unsigned int i;
	int ret;

	priv = devm_kzalloc(&client->dev, sizeof(*priv), GFP_KERNEL);
	if (!priv)
		return -ENOMEM;

	priv->client = client;
	mutex_init(&priv->lock);
	for (i = 0; i < ARRAY_SIZE(priv->supplies); i++)
		priv->supplies[i].supply = cn3927af_supply_names[i];

	ret = devm_regulator_bulk_get(&client->dev, ARRAY_SIZE(priv->supplies),
				     priv->supplies);
	if (ret)
		return dev_err_probe(&client->dev, ret, "failed to get supplies\n");

	v4l2_i2c_subdev_init(&priv->sd, client, &cn3927af_ops);
	i2c_set_clientdata(client, priv);
	priv->sd.flags |= V4L2_SUBDEV_FL_HAS_DEVNODE | V4L2_SUBDEV_FL_HAS_EVENTS;
	priv->sd.internal_ops = &cn3927af_int_ops;

	hdl = &priv->ctrls;
	v4l2_ctrl_handler_init(hdl, 1);
	v4l2_ctrl_new_std(hdl, &cn3927af_ctrl_ops, V4L2_CID_FOCUS_ABSOLUTE,
			  0, CN3927AF_MAX_POS, 1, 0);
	if (hdl->error) {
		ret = hdl->error;
		goto err_ctrls;
	}
	priv->sd.ctrl_handler = hdl;

	priv->sd.entity.function = MEDIA_ENT_F_LENS;
	ret = media_entity_pads_init(&priv->sd.entity, 0, NULL);
	if (ret)
		goto err_ctrls;

	ret = v4l2_async_register_subdev(&priv->sd);
	if (ret)
		goto err_entity;

	ret = devm_device_add_group(&client->dev, &cn3927af_attr_group);
	if (ret) {
		v4l2_async_unregister_subdev(&priv->sd);
		goto err_entity;
	}

	dev_info(&client->dev, "CN3927AF V4L2 lens subdev registered (0..1023)\n");
	return 0;

err_entity:
	media_entity_cleanup(&priv->sd.entity);
err_ctrls:
	v4l2_ctrl_handler_free(hdl);
	return ret;
}

static void cn3927af_remove(struct i2c_client *client)
{
	struct cn3927af_device *priv = dev_get_drvdata(&client->dev);

	mutex_lock(&priv->lock);
	cn3927af_power_off_locked(priv);
	mutex_unlock(&priv->lock);

	v4l2_async_unregister_subdev(&priv->sd);
	v4l2_ctrl_handler_free(&priv->ctrls);
	media_entity_cleanup(&priv->sd.entity);
}

static const struct dev_pm_ops cn3927af_pm_ops = {
	SET_SYSTEM_SLEEP_PM_OPS(cn3927af_system_suspend, cn3927af_system_resume)
};

static const struct i2c_device_id cn3927af_id_table[] = {
	{ .name = CN3927AF_NAME },
	{ }
};
MODULE_DEVICE_TABLE(i2c, cn3927af_id_table);

static const struct of_device_id cn3927af_of_table[] = {
	{ .compatible = "mediatek,cn3927af" },
	{ }
};
MODULE_DEVICE_TABLE(of, cn3927af_of_table);

static struct i2c_driver cn3927af_i2c_driver = {
	.driver = {
		.name = CN3927AF_NAME,
		.pm = &cn3927af_pm_ops,
		.of_match_table = cn3927af_of_table,
	},
	.probe = cn3927af_probe,
	.remove = cn3927af_remove,
	.id_table = cn3927af_id_table,
};
module_i2c_driver(cn3927af_i2c_driver);

MODULE_AUTHOR("Dandelion Linux bring-up (based on MT6765 stock & phhusson GPL drivers)");
MODULE_DESCRIPTION("ChipNext CN3927AF VCM lens driver (V4L2 subdev)");
MODULE_LICENSE("GPL");
