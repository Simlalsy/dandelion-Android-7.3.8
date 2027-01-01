// SPDX-License-Identifier: GPL-2.0
// Dandelion clean warm reboot from inside Redroid PID namespace:
// calls kernel internal kernel_restart(NULL) directly (bypasses sys_reboot's child pid_ns trap),
// and applies 4.19's normal-reboot marks (RGU NONRST2 stage=KERNEL + RTC_KERNEL_RESTART bit 9).
#include <linux/device.h>
#include <linux/delay.h>
#include <linux/io.h>
#include <linux/ioport.h>
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/moduleparam.h>
#include <linux/mfd/mt6397/core.h>
#include <linux/notifier.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/reboot.h>
#include <linux/regmap.h>
#include <linux/suspend.h>

#define DNR_AL_DOM   0x001e
#define DNR_KR_MASK  (1U << 9)
#define DNR_WRTGR    0x003a
#define DNR_BBPU     0x0000
#define DNR_CBUSY    (1U << 6)

#define DNR_NONRST2   0x24
#define DNR_ST_MASK   (3U << 30)
#define DNR_ST_KERN   (3U << 30)
#define DNR_LOW_MODES 0x0fU

static struct regmap *dnr_map;
static u32 dnr_base;
static void __iomem *dnr_rgu;

static int dnr_match_rtc(struct device *dev, const void *data)
{
	return of_device_is_compatible(dev->of_node, "mediatek,mt6357-rtc");
}

static int dnr_rtc_trigger(void)
{
	unsigned int bbpu = 0;
	int ret, i;

	ret = regmap_write(dnr_map, dnr_base + DNR_WRTGR, 1);
	if (ret)
		return ret;
	for (i = 0; i < 25; i++) {
		ret = regmap_read(dnr_map, dnr_base + DNR_BBPU, &bbpu);
		if (ret)
			return ret;
		if (!(bbpu & DNR_CBUSY))
			return 0;
		msleep(2);
	}
	return -ETIMEDOUT;
}

static int dnr_reboot_notify(struct notifier_block *nb, unsigned long code, void *cmd)
{
	const char *mode = cmd;
	unsigned int al_dom = 0, back = 0, r24;
	int ret = 0;

	if (code != SYS_RESTART)
		return NOTIFY_DONE;

	/* Flush all filesystems and block devices before kernel_restart resets the SoC. */
	pr_emerg("dnr: syncing filesystems via ksys_sync_helper before restart\n");
	ksys_sync_helper();
	if (dnr_rgu) {
		r24 = readl(dnr_rgu + DNR_NONRST2);
		if (!mode || (strcmp(mode, "recovery") != 0 && strcmp(mode, "bootloader") != 0))
			r24 &= ~DNR_LOW_MODES;
		r24 = (r24 & ~DNR_ST_MASK) | DNR_ST_KERN;
		writel(r24, dnr_rgu + DNR_NONRST2);
	}
	if (dnr_map && regmap_read(dnr_map, dnr_base + DNR_AL_DOM, &al_dom) == 0) {
		regmap_write(dnr_map, dnr_base + DNR_AL_DOM, al_dom | DNR_KR_MASK);
		regmap_read(dnr_map, dnr_base + DNR_AL_DOM, &back);
		ret = dnr_rtc_trigger();
	}
	pr_info("dnr: SYS_RESTART r24=0x%x al_dom=0x%x->0x%x trig_ret=%d\n",
		dnr_rgu ? readl(dnr_rgu + DNR_NONRST2) : 0, al_dom, back, ret);
	return NOTIFY_DONE;
}

static struct notifier_block dnr_nb = {
	.notifier_call = dnr_reboot_notify,
	.priority = -1,
};

static int dnr_set_normal_reboot(const char *val, const struct kernel_param *kp)
{
	int v = 0, ret = kstrtoint(val, 0, &v);
	if (ret)
		return ret;
	if (v != 1)
		return -EINVAL;
	pr_emerg("dnr: executing graceful kernel_restart(NULL) directly\n");
	kernel_restart(NULL);
	return 0;
}

static const struct kernel_param_ops dnr_reboot_ops = {
	.set = dnr_set_normal_reboot,
};

module_param_cb(normal_reboot, &dnr_reboot_ops, NULL, 0200);

static char dnr_rec_mode[] = "recovery";
static int dnr_set_recovery_reboot(const char *val, const struct kernel_param *kp)
{
	int v = 0, ret = kstrtoint(val, 0, &v);
	if (ret)
		return ret;
	if (v != 1)
		return -EINVAL;
	pr_emerg("dnr: executing graceful kernel_restart(\"recovery\") directly\n");
	kernel_restart(dnr_rec_mode);
	return 0;
}

static const struct kernel_param_ops dnr_rec_reboot_ops = {
	.set = dnr_set_recovery_reboot,
};

module_param_cb(recovery_reboot, &dnr_rec_reboot_ops, NULL, 0200);

static int __init dnr_init(void)
{
	struct device *dev;
	struct resource *res;
	unsigned int al_dom = 0;
	u32 r24_b = 0, r24_a = 0;
	int ret;

	dev = bus_find_device_by_name(&platform_bus_type, NULL, "10007000.reset-controller");
	if (dev) {
		res = platform_get_resource(to_platform_device(dev), IORESOURCE_MEM, 0);
		if (res)
			dnr_rgu = ioremap(res->start, 0x100);
		put_device(dev);
	}
	if (!dnr_rgu)
		dnr_rgu = ioremap(0x10007000, 0x100);
	if (!dnr_rgu)
		return -ENOMEM;

	r24_b = readl(dnr_rgu + DNR_NONRST2);
	r24_a = (r24_b & ~DNR_ST_MASK) | DNR_ST_KERN;
	writel(r24_a, dnr_rgu + DNR_NONRST2);

	dev = bus_find_device(&platform_bus_type, NULL, NULL, dnr_match_rtc);
	if (dev) {
		res = platform_get_resource(to_platform_device(dev), IORESOURCE_MEM, 0);
		if (dev->parent) {
			struct mt6397_chip *mchip = dev_get_drvdata(dev->parent);
			if (mchip)
				dnr_map = mchip->regmap;
		}
		if (res)
			dnr_base = res->start;
		put_device(dev);
	}
	if (dnr_map)
		regmap_read(dnr_map, dnr_base + DNR_AL_DOM, &al_dom);

	ret = register_reboot_notifier(&dnr_nb);
	if (ret)
		return ret;
	pr_info("dnr: READY NONRST2 before=0x%x after=0x%x al_dom=0x%x (echo 1 > parameters/normal_reboot)\n",
		r24_b, readl(dnr_rgu + DNR_NONRST2), al_dom);
	return 0;
}

module_init(dnr_init);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Dandelion normal reboot via kernel_restart and MT6357/RGU boot marks");
