// SPDX-License-Identifier: GPL-2.0
/*
 * Mainline V4L2 subdev driver for the CN3927AF camera voice coil motor.
 *
 * Protocol and open/first-move sequence derived from MT6765 dandelion stock
 * 4.19 vendor driver (drivers/misc/mediatek/lens/main/common/cn3927af/CN3927AF.c):
 *   - 7-bit I2C address 0x0c (vendor macro AF_I2C_SLAVE_ADDR = 0x18 shifted >>1)
 *   - Position DAC write: 2 bytes { val >> 4, (val & 0xf) << 4 } for 0..1023
 *     (equivalent to cpu_to_be16(val << 4)).
 *   - On the FIRST move after open (vendor "*g_pAF_Opened == 1"), vendor calls
 *     s4AF_edlc_mode() BEFORE moving, writing 6 raw big-endian 16-bit words:
 *       0x8000, 0x0000, 0xECA3, 0xA114, 0xF2F0, 0xDC51
 *     then reads back the initial DAC position before writing the target.
 *     Mainline drivers/dw9714.c uses the same DAC word layout but omits the
 *     EDLC sequence, which is why dw9714 is NOT drop-in compatible with CN3927AF.
 *
 * Compatible is deliberately "mediatek,cn3927af" (NOT the generic dandelion
 * "mediatek,camera_main_af" node) so this driver only binds after confirming
 * the camera module SKU carries a CN3927AF VCM. Supply: "vldo28" ("vldo28-supply"
 * or "vcc-supply") = AF regulator ldo-vldo28 (2.8-3.0V on MT6765 PMIC).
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

#define CN3927AF_NAME		"cn3927af"
#define CN3927AF_MAX_POS	1023
#define CN3927AF_STEP		1

static const u16 cn3927af_edlc_seq[] = {
	0x8000, 0x0000, 0xeca3, 0xa114, 0xf2f0, 0xdc51,
};

struct cn3927af_device {
	struct i2c_client *client;
	struct v4l2_ctrl_handler ctrls;
	struct v4l2_subdev sd;
	struct regulator *vldo28;
	struct mutex lock;
	u16 current_pos;
	bool needs_edlc;
	bool powered;
};

static inline struct cn3927af_device *sd_to_cn3927af(struct v4l2_subdev *sd)
{
	return container_of(sd, struct cn3927af_device, sd);
}

static int cn3927af_write_raw16(struct i2c_client *client, u16 word)
{
	__be16 be = cpu_to_be16(word);
	int ret = i2c_master_send(client, (const char *)&be, sizeof(be));

	return ret == sizeof(be) ? 0 : (ret < 0 ? ret : -EIO);
}

static int cn3927af_write_pos_word(struct i2c_client *client, u16 pos)
{
	__be16 be = cpu_to_be16(pos << 4);
	int ret = i2c_master_send(client, (const char *)&be, sizeof(be));

	return ret == sizeof(be) ? 0 : (ret < 0 ? ret : -EIO);
}

static int cn3927af_edlc_mode(struct cn3927af_device *priv)
{
	unsigned int i;
	int ret;

	for (i = 0; i < ARRAY_SIZE(cn3927af_edlc_seq); i++) {
		ret = cn3927af_write_raw16(priv->client, cn3927af_edlc_seq[i]);
		if (ret)
			return ret;
	}
	return 0;
}

static int cn3927af_move(struct cn3927af_device *priv, u16 target)
{
	int ret;

	if (target > CN3927AF_MAX_POS)
		return -EINVAL;

	if (priv->needs_edlc) {
		ret = cn3927af_edlc_mode(priv);
		if (ret)
			return ret;
		priv->needs_edlc = false;
	}

	ret = cn3927af_write_pos_word(priv->client, target);
	if (ret)
		return ret;

	priv->current_pos = target;
	return 0;
}

static int cn3927af_set_ctrl(struct v4l2_ctrl *ctrl)
{
	struct cn3927af_device *priv =
		container_of(ctrl->handler, struct cn3927af_device, ctrls);
	int ret;

	mutex_lock(&priv->lock);
	if (ctrl->id == V4L2_CID_FOCUS_ABSOLUTE)
		ret = cn3927af_move(priv, ctrl->val);
	else
		ret = -EINVAL;
	mutex_unlock(&priv->lock);

	return ret;
}

static const struct v4l2_ctrl_ops cn3927af_ctrl_ops = {
	.s_ctrl = cn3927af_set_ctrl,
};

static int cn3927af_open(struct v4l2_subdev *sd, struct v4l2_subdev_fh *fh)
{
	int ret = pm_runtime_resume_and_get(sd->dev);

	return ret < 0 ? ret : 0;
}

static int cn3927af_close(struct v4l2_subdev *sd, struct v4l2_subdev_fh *fh)
{
	pm_runtime_put(sd->dev);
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

static int cn3927af_pm_suspend(struct device *dev)
{
	struct i2c_client *client = to_i2c_client(dev);
	struct cn3927af_device *priv = i2c_get_clientdata(client);
	int ret;

	mutex_lock(&priv->lock);
	ret = regulator_disable(priv->vldo28);
	if (!ret) {
		priv->powered = false;
		priv->needs_edlc = true;
	} else {
		dev_err(dev, "failed to disable vldo28: %d\n", ret);
	}
	mutex_unlock(&priv->lock);

	return ret;
}

static int cn3927af_pm_resume(struct device *dev)
{
	struct i2c_client *client = to_i2c_client(dev);
	struct cn3927af_device *priv = i2c_get_clientdata(client);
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
		priv->needs_edlc = true;
	}
	mutex_unlock(&priv->lock);

	return 0;
}

static int cn3927af_probe(struct i2c_client *client)
{
	struct cn3927af_device *priv;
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

	v4l2_i2c_subdev_init(&priv->sd, client, &cn3927af_ops);
	priv->sd.flags |= V4L2_SUBDEV_FL_HAS_DEVNODE | V4L2_SUBDEV_FL_HAS_EVENTS;
	priv->sd.internal_ops = &cn3927af_int_ops;

	hdl = &priv->ctrls;
	v4l2_ctrl_handler_init(hdl, 1);
	v4l2_ctrl_new_std(hdl, &cn3927af_ctrl_ops, V4L2_CID_FOCUS_ABSOLUTE,
			  0, CN3927AF_MAX_POS, CN3927AF_STEP, 0);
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

static void cn3927af_remove(struct i2c_client *client)
{
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct cn3927af_device *priv = sd_to_cn3927af(sd);

	pm_runtime_disable(&client->dev);
	if (!pm_runtime_status_suspended(&client->dev))
		regulator_disable(priv->vldo28);
	pm_runtime_set_suspended(&client->dev);

	v4l2_async_unregister_subdev(&priv->sd);
	v4l2_ctrl_handler_free(&priv->ctrls);
	media_entity_cleanup(&priv->sd.entity);
}

static const struct dev_pm_ops cn3927af_pm_ops = {
	SET_SYSTEM_SLEEP_PM_OPS(cn3927af_pm_suspend, cn3927af_pm_resume)
	SET_RUNTIME_PM_OPS(cn3927af_pm_suspend, cn3927af_pm_resume, NULL)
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

MODULE_DESCRIPTION("CN3927AF voice coil motor V4L2 driver (with EDLC sequence)");
MODULE_LICENSE("GPL");
