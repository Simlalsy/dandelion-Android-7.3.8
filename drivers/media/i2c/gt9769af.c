// SPDX-License-Identifier: GPL-2.0
/*
 * Mainline V4L2 subdev driver for the GT9769AF camera voice coil motor.
 *
 * Protocol derived from MT6765 dandelion stock 4.19 vendor driver
 * (drivers/misc/mediatek/lens/main/common/gt9769af/GT9769AF.c):
 *   - 7-bit I2C address 0x0c (vendor macro AF_I2C_SLAVE_ADDR = 0x18 shifted >>1)
 *   - Position write is 3 bytes: { 0x03, val >> 8, val & 0xff } (register 0x03
 *     followed by big-endian 16-bit position value). Completely different from
 *     CN3927AF / DW9714 2-byte BE16<<4 format.
 *   - On first move after open (vendor "*g_pAF_Opened == 1") vendor runs
 *     gt9769_init():
 *       { 0x02, 0x02 }, delay 5ms
 *       { 0x06, 0x61 } (AAC4 mode)
 *       { 0x07, 0x3f } (T = 12ms)
 *
 * Compatible is deliberately "mediatek,gt9769af" (NOT generic dandelion
 * "mediatek,camera_main_af") so it only binds after confirming the SKU VCM model.
 * Supply: "vldo28" ("vldo28-supply" or "vcc-supply") = AF regulator ldo-vldo28.
 */

#include <linux/delay.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/pm_runtime.h>
#include <linux/regulator/consumer.h>
#include <media/v4l2-ctrls.h>
#include <media/v4l2-device.h>
#include <media/v4l2-event.h>

#define GT9769AF_NAME		"gt9769af"
#define GT9769AF_MAX_POS	1023
#define GT9769AF_STEP		1

struct gt9769af_device {
	struct i2c_client *client;
	struct v4l2_ctrl_handler ctrls;
	struct v4l2_subdev sd;
	struct regulator *vldo28;
	struct mutex lock;
	u16 current_pos;
	bool needs_init;
	bool powered;
};

static inline struct gt9769af_device *sd_to_gt9769af(struct v4l2_subdev *sd)
{
	return container_of(sd, struct gt9769af_device, sd);
}

static int gt9769af_write_cmd2(struct i2c_client *client, u8 reg, u8 val)
{
	u8 cmd[2] = { reg, val };
	int ret = i2c_master_send(client, cmd, sizeof(cmd));

	return ret == sizeof(cmd) ? 0 : (ret < 0 ? ret : -EIO);
}

static int gt9769af_write_pos(struct i2c_client *client, u16 pos)
{
	u8 cmd[3] = { 0x03, (u8)(pos >> 8), (u8)(pos & 0xff) };
	int ret = i2c_master_send(client, cmd, sizeof(cmd));

	return ret == sizeof(cmd) ? 0 : (ret < 0 ? ret : -EIO);
}

static int gt9769af_init_chip(struct gt9769af_device *priv)
{
	int ret;

	ret = gt9769af_write_cmd2(priv->client, 0x02, 0x02);
	if (ret)
		return ret;
	msleep(5);
	ret = gt9769af_write_cmd2(priv->client, 0x06, 0x61);
	if (ret)
		return ret;
	return gt9769af_write_cmd2(priv->client, 0x07, 0x3f);
}

static int gt9769af_move(struct gt9769af_device *priv, u16 target)
{
	int ret;

	if (target > GT9769AF_MAX_POS)
		return -EINVAL;

	if (priv->needs_init) {
		ret = gt9769af_init_chip(priv);
		if (ret)
			return ret;
		priv->needs_init = false;
	}

	ret = gt9769af_write_pos(priv->client, target);
	if (ret)
		return ret;

	priv->current_pos = target;
	return 0;
}

static int gt9769af_set_ctrl(struct v4l2_ctrl *ctrl)
{
	struct gt9769af_device *priv =
		container_of(ctrl->handler, struct gt9769af_device, ctrls);
	int ret;

	mutex_lock(&priv->lock);
	if (ctrl->id == V4L2_CID_FOCUS_ABSOLUTE)
		ret = gt9769af_move(priv, ctrl->val);
	else
		ret = -EINVAL;
	mutex_unlock(&priv->lock);

	return ret;
}

static const struct v4l2_ctrl_ops gt9769af_ctrl_ops = {
	.s_ctrl = gt9769af_set_ctrl,
};

static int gt9769af_open(struct v4l2_subdev *sd, struct v4l2_subdev_fh *fh)
{
	int ret = pm_runtime_resume_and_get(sd->dev);

	return ret < 0 ? ret : 0;
}

static int gt9769af_close(struct v4l2_subdev *sd, struct v4l2_subdev_fh *fh)
{
	pm_runtime_put(sd->dev);
	return 0;
}

static const struct v4l2_subdev_internal_ops gt9769af_int_ops = {
	.open = gt9769af_open,
	.close = gt9769af_close,
};

static const struct v4l2_subdev_core_ops gt9769af_core_ops = {
	.log_status = v4l2_ctrl_subdev_log_status,
	.subscribe_event = v4l2_ctrl_subdev_subscribe_event,
	.unsubscribe_event = v4l2_event_subdev_unsubscribe,
};

static const struct v4l2_subdev_ops gt9769af_ops = {
	.core = &gt9769af_core_ops,
};

static int gt9769af_pm_suspend(struct device *dev)
{
	struct i2c_client *client = to_i2c_client(dev);
	struct gt9769af_device *priv = i2c_get_clientdata(client);
	int ret;

	mutex_lock(&priv->lock);
	ret = regulator_disable(priv->vldo28);
	if (!ret) {
		priv->powered = false;
		priv->needs_init = true;
	} else {
		dev_err(dev, "failed to disable vldo28: %d\n", ret);
	}
	mutex_unlock(&priv->lock);

	return ret;
}

static int gt9769af_pm_resume(struct device *dev)
{
	struct i2c_client *client = to_i2c_client(dev);
	struct gt9769af_device *priv = i2c_get_clientdata(client);
	int ret;

	mutex_lock(&priv->lock);
	if (!priv->powered) {
		ret = regulator_enable(priv->vldo28);
		if (ret) {
			mutex_unlock(&priv->lock);
			return ret;
		}
		usleep_range(12000, 14000);
		priv->powered = true;
		priv->needs_init = true;
	}
	mutex_unlock(&priv->lock);

	return 0;
}

static int gt9769af_probe(struct i2c_client *client)
{
	struct gt9769af_device *priv;
	struct v4l2_ctrl_handler *hdl;
	int ret;

	priv = devm_kzalloc(&client->dev, sizeof(*priv), GFP_KERNEL);
	if (!priv)
		return -ENOMEM;

	priv->client = client;
	mutex_init(&priv->lock);

	priv->vldo28 = devm_regulator_get_optional(&client->dev, "vldo28");
	if (PTR_ERR(priv->vldo28) == -ENODEV)
		priv->vldo28 = devm_regulator_get_optional(&client->dev, "vcc");
	if (IS_ERR(priv->vldo28))
		return dev_err_probe(&client->dev, PTR_ERR(priv->vldo28),
				     "missing vldo28-supply regulator\n");

	v4l2_i2c_subdev_init(&priv->sd, client, &gt9769af_ops);
	priv->sd.flags |= V4L2_SUBDEV_FL_HAS_DEVNODE | V4L2_SUBDEV_FL_HAS_EVENTS;
	priv->sd.internal_ops = &gt9769af_int_ops;

	hdl = &priv->ctrls;
	v4l2_ctrl_handler_init(hdl, 1);
	v4l2_ctrl_new_std(hdl, &gt9769af_ctrl_ops, V4L2_CID_FOCUS_ABSOLUTE,
			  0, GT9769AF_MAX_POS, GT9769AF_STEP, 0);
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

	pm_runtime_set_active(&client->dev);
	pm_runtime_enable(&client->dev);
	pm_runtime_idle(&client->dev);

	return 0;

err_entity:
	media_entity_cleanup(&priv->sd.entity);
err_ctrls:
	v4l2_ctrl_handler_free(hdl);
	return ret;
}

static void gt9769af_remove(struct i2c_client *client)
{
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct gt9769af_device *priv = sd_to_gt9769af(sd);

	pm_runtime_disable(&client->dev);
	if (!pm_runtime_status_suspended(&client->dev))
		regulator_disable(priv->vldo28);
	pm_runtime_set_suspended(&client->dev);

	v4l2_async_unregister_subdev(&priv->sd);
	v4l2_ctrl_handler_free(&priv->ctrls);
	media_entity_cleanup(&priv->sd.entity);
}

static const struct dev_pm_ops gt9769af_pm_ops = {
	SET_SYSTEM_SLEEP_PM_OPS(gt9769af_pm_suspend, gt9769af_pm_resume)
	SET_RUNTIME_PM_OPS(gt9769af_pm_suspend, gt9769af_pm_resume, NULL)
};

static const struct i2c_device_id gt9769af_id_table[] = {
	{ .name = GT9769AF_NAME },
	{ }
};
MODULE_DEVICE_TABLE(i2c, gt9769af_id_table);

static const struct of_device_id gt9769af_of_table[] = {
	{ .compatible = "mediatek,gt9769af" },
	{ }
};
MODULE_DEVICE_TABLE(of, gt9769af_of_table);

static struct i2c_driver gt9769af_i2c_driver = {
	.driver = {
		.name = GT9769AF_NAME,
		.pm = &gt9769af_pm_ops,
		.of_match_table = gt9769af_of_table,
	},
	.probe = gt9769af_probe,
	.remove = gt9769af_remove,
	.id_table = gt9769af_id_table,
};
module_i2c_driver(gt9769af_i2c_driver);

MODULE_DESCRIPTION("GT9769AF voice coil motor V4L2 driver");
MODULE_LICENSE("GPL");
