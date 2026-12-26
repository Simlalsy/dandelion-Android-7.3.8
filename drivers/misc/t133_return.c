// SPDX-License-Identifier: GPL-2.0
// One-shot return-to-recovery timer plus a bounded in-memory printk uplink to the already-open control tty.
// The uplink bypasses no SELinux checks: it is a kernel facility writing its own diagnostics, not the kernel-domain userspace parent.

#include <linux/atomic.h>
#include <linux/crc32.h>
#include <linux/delay.h>
#include <linux/fs.h>
#include <linux/init.h>
#include <linux/jiffies.h>
#include <linux/kernel.h>
#include <linux/kmsg_dump.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/reboot.h>
#include <linux/slab.h>
#include <linux/tty.h>
#include <linux/uaccess.h>
#include <linux/vmalloc.h>
#include <linux/workqueue.h>

#define T133_NAME		"t133_return"
#define T133_MIN_MS		1000U
#define T133_MAX_MS		120000U
#define T133_INPUT_MAX		16

#define T134_LOG_CAP		(192U * 1024U)
#define T134_HEX_CHUNK		256U
#define T134_UPLINK_MS		5000UL
#define T134_DRAIN_SETTLE_MS	200U

static atomic_t t133_armed = ATOMIC_INIT(0);
static unsigned int t133_timeout_ms;
static void t133_return_workfn(struct work_struct *work);
static DECLARE_DELAYED_WORK(t133_return_work, t133_return_workfn);

static int t133_parse_timeout(const char __user *buf, size_t count,
			      unsigned int *timeout_ms)
{
	char kbuf[T133_INPUT_MAX];
	unsigned int value = 0;
	size_t len = count;
	size_t i;

	if (!count || count >= sizeof(kbuf))
		return -EINVAL;

	if (copy_from_user(kbuf, buf, count))
		return -EFAULT;

	if (kbuf[count - 1] == '\n')
		len--;
	if (!len)
		return -EINVAL;

	for (i = 0; i < len; i++) {
		unsigned int digit;

		if (kbuf[i] < '0' || kbuf[i] > '9')
			return -EINVAL;
		digit = kbuf[i] - '0';
		if (value > (T133_MAX_MS - digit) / 10)
			return -EINVAL;
		value = value * 10 + digit;
	}

	if (value < T133_MIN_MS || value > T133_MAX_MS)
		return -EINVAL;

	*timeout_ms = value;
	return 0;
}

static ssize_t t133_return_write(struct file *file, const char __user *buf,
				 size_t count, loff_t *ppos)
{
	unsigned int timeout_ms;
	int ret;

	ret = t133_parse_timeout(buf, count, &timeout_ms);
	if (ret)
		return ret;

	if (atomic_cmpxchg(&t133_armed, 0, 1))
		return -EBUSY;

	t133_timeout_ms = timeout_ms;
	schedule_delayed_work(&t133_return_work,
			      msecs_to_jiffies(timeout_ms));
	pr_info("T133: KERNEL_RETURN armed timeout_ms=%u\n", timeout_ms);

	return count;
}

static ssize_t t134_write_all(struct tty_struct *tty, const char *buf,
			      size_t len, unsigned long deadline)
{
	while (len) {
		ssize_t n;

		if (time_after_eq(jiffies, deadline))
			return -ETIMEDOUT;
		n = tty->ops->write(tty, (const u8 *)buf, len);
		if (n > 0) {
			buf += n;
			len -= n;
		} else if (!n || n == -EAGAIN) {
			usleep_range(500, 1000);
		} else {
			return n;
		}
	}
	return 0;
}

static int t134_take_snapshot(char *buf, size_t cap, size_t *lenp)
{
	struct kmsg_dump_iter iter;

	kmsg_dump_rewind(&iter);
	if (!kmsg_dump_get_buffer(&iter, true, buf, cap, lenp))
		return -ENODATA;
	return 0;
}

static void t134_uplink(void)
{
	const char *name = of_machine_is_compatible("xiaomi,dandelion") ?
			   "ttyGS0" : "hvc0";
	struct tty_struct *tty;
	dev_t dev;
	unsigned long deadline;
	char *buf;
	char line[T134_HEX_CHUNK * 2 + 2];
	char header[96];
	size_t len = 0, off;
	u32 crc;
	unsigned int fifo;
	int ret;

	deadline = jiffies + msecs_to_jiffies(T134_UPLINK_MS);
	ret = tty_dev_name_to_number(name, &dev);
	if (ret) {
		pr_emerg("T134: UPLINK unavailable tty=%s err=%d\n", name, ret);
		return;
	}
	tty = tty_kopen_shared(dev);
	if (IS_ERR_OR_NULL(tty)) {
		pr_emerg("T134: UPLINK kopen_failed tty=%s err=%ld\n", name,
			 IS_ERR(tty) ? PTR_ERR(tty) : -ENODEV);
		return;
	}
	if (!tty->ops || !tty->ops->write) {
		tty_kref_put(tty);
		pr_emerg("T134: UPLINK no_writer tty=%s\n", name);
		return;
	}
	buf = vzalloc(T134_LOG_CAP);
	if (!buf) {
		tty_kref_put(tty);
		pr_emerg("T134: UPLINK alloc_failed tty=%s\n", name);
		return;
	}
	ret = t134_take_snapshot(buf, T134_LOG_CAP, &len);
	if (ret) {
		vfree(buf);
		tty_kref_put(tty);
		pr_emerg("T134: UPLINK empty_snapshot tty=%s\n", name);
		return;
	}
	crc = crc32_le(~0U, (const unsigned char *)buf, len);
	pr_emerg("T134: UPLINK begin tty=%s raw_bytes=%zu crc32=%08x\n", name, len, crc);

	tty_lock(tty);
	scnprintf(header, sizeof(header), "T134 LOG_BEGIN %zu %08x\n", len, crc);
	ret = t134_write_all(tty, header, strlen(header), deadline);
	for (off = 0; !ret && off < len; off += T134_HEX_CHUNK) {
		static const char hex[] = "0123456789abcdef";
		size_t n = min_t(size_t, T134_HEX_CHUNK, len - off);
		size_t i;

		for (i = 0; i < n; i++) {
			unsigned char c = buf[off + i];

			line[2 * i] = hex[c >> 4];
			line[2 * i + 1] = hex[c & 15];
		}
		line[2 * n] = '\n';
		ret = t134_write_all(tty, line, 2 * n + 1, deadline);
	}
	if (!ret) {
		scnprintf(header, sizeof(header), "T134 LOG_END %zu %08x\n", len, crc);
		ret = t134_write_all(tty, header, strlen(header), deadline);
	}
	if (!ret) {
		if (tty->ops->chars_in_buffer) {
			while ((fifo = tty->ops->chars_in_buffer(tty)) != 0 &&
			       !time_after_eq(jiffies, deadline))
				usleep_range(500, 1000);
			if (fifo)
				ret = -ETIMEDOUT;
		}
		if (!time_after_eq(jiffies, deadline)) {
			unsigned long remaining = jiffies_to_msecs(deadline - jiffies);

			msleep(min_t(unsigned long, T134_DRAIN_SETTLE_MS, remaining));
		}
	}
	tty_unlock(tty);
	tty_kref_put(tty);
	vfree(buf);
	pr_emerg("T134: UPLINK result tty=%s ret=%d raw_bytes=%zu crc32=%08x\n", name, ret, len, crc);
}

static void t133_return_workfn(struct work_struct *work)
{
	pr_emerg("T133: KERNEL_RETURN timeout_ms=%u\n", t133_timeout_ms);
	t134_uplink();
	kernel_restart("recovery");
}

static const struct file_operations t133_return_fops = {
	.owner		= THIS_MODULE,
	.write		= t133_return_write,
};

static struct miscdevice t133_return_misc = {
	.minor		= MISC_DYNAMIC_MINOR,
	.name		= T133_NAME,
	.fops		= &t133_return_fops,
	.mode		= 0600,
};

static int __init t133_return_init(void)
{
	int ret;

	ret = misc_register(&t133_return_misc);
	if (ret) {
		pr_err("T133: KERNEL_RETURN failed to register /dev/%s: %d\n",
		       T133_NAME, ret);
		return ret;
	}

	pr_info("T133: KERNEL_RETURN ready at /dev/%s\n", T133_NAME);
	return 0;
}
device_initcall(t133_return_init);

MODULE_DESCRIPTION("One-shot kernel return-to-recovery timer with bounded printk uplink");
MODULE_LICENSE("GPL");
