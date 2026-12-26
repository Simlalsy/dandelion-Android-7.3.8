// SPDX-License-Identifier: GPL-2.0
/*
 * T47 bring-up experiment: keep the bootloader-provided DTB for early arm64
 * parsing and memblock reservations, then unflatten an embedded mainline board
 * description. This avoids asking the vendor LK to parse a foreign DTB.
 */
#include <linux/crc32.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/libfdt.h>
#include <linux/memblock.h>
#include <linux/of.h>
#include <linux/of_fdt.h>
#include <linux/platform_data/simplefb.h>
#include <linux/platform_device.h>
#include <linux/sizes.h>
#include <linux/unaligned.h>
#include <asm/memory.h>
#include "bringup_fdt_blob.h"

/* Made non-static by install-t47-fdt-override.py so the raw FDT export stays valid. */

#if !IS_ENABLED(CONFIG_DRM_FBDEV_EMULATION)
#define LKFB_BASE 0x7ec50000ULL
#define LKFB_SIZE 0xfb0000ULL
#define LKFB_PITCH 2944
#define LKFB_HEIGHT 1600

static __be32 xinli_fps_x100;
static bool lkfb_ready __initdata;

static bool __init lkfb_cells(const void *fdt, int node)
{
	const u8 *p;
	int len;

	p = fdt_getprop(fdt, node, "#address-cells", &len);
	if (!p || len != 4 || get_unaligned_be32(p) != 2)
		return false;
	p = fdt_getprop(fdt, node, "#size-cells", &len);
	return p && len == 4 && get_unaligned_be32(p) == 2;
}

static bool __init lkfb_reserved(const void *fdt)
{
	static const char soc[] __initconst = "mediatek,MT6765";
	static const char fb[] __initconst = "mediatek,framebuffer";
	int root, child, len;
	bool found = false;
	const void *p;

	p = fdt_getprop(fdt, 0, "compatible", &len);
	if (!p || len != sizeof(soc) || memcmp(p, soc, sizeof(soc)))
		return false;
	root = fdt_path_offset(fdt, "/reserved-memory");
	if (root < 0 || strcmp(fdt_get_name(fdt, root, NULL), "reserved-memory") ||
	    !lkfb_cells(fdt, 0) || !lkfb_cells(fdt, root) ||
	    !fdt_getprop(fdt, root, "ranges", &len) || len ||
	    fdt_node_offset_by_compatible(fdt, -1, "simple-framebuffer") != -FDT_ERR_NOTFOUND)
		return false;

	fdt_for_each_subnode(child, fdt, root) {
		const u8 *reg = fdt_getprop(fdt, child, "reg", &len);
		bool target = !fdt_node_check_compatible(fdt, child, fb);
		u64 base, size, end;

		if (!reg && !target && len == -FDT_ERR_NOTFOUND)
			continue;
		if (!reg || len != 16)
			return false;
		base = get_unaligned_be64(reg);
		size = get_unaligned_be64(reg + 8);
		if (!size || check_add_overflow(base, size, &end))
			return false;
		if (!target) {
			if (base < LKFB_BASE + LKFB_SIZE && end > LKFB_BASE)
				return false;
			continue;
		}
		p = fdt_getprop(fdt, child, "compatible", &len);
		if (found || base != LKFB_BASE || size != LKFB_SIZE ||
		    !p || len != sizeof(fb) || memcmp(p, fb, sizeof(fb)) ||
		    !fdt_getprop(fdt, child, "no-map", &len) || len ||
		    fdt_getprop(fdt, child, "status", NULL) ||
		    fdt_getprop(fdt, child, "reusable", NULL))
			return false;
		found = true;
	}
	/* A no-map region is one non-linear memory block, not a busy reservation. */
	return child == -FDT_ERR_NOTFOUND && found &&
		memblock_is_region_memory(LKFB_BASE, LKFB_SIZE) &&
		!memblock_is_map_memory(LKFB_BASE) &&
		!memblock_is_region_reserved(LKFB_BASE, LKFB_SIZE);
}

static u32 __init xinli_lk_fps(const void *fdt)
{
	/* The packed LK name includes both the explicit and implicit NUL. */
	static const char name[] __initconst = "nt36525b_vdo_hdp_boe_xinli_drv\0";
	const char *node_name;
	const u8 *tag;
	u64 base;
	u32 fps;
	int chosen, len;

	chosen = fdt_path_offset(fdt, "/chosen");
	if (chosen < 0)
		return 0;
	node_name = fdt_get_name(fdt, chosen, NULL);
	if (!node_name || strcmp(node_name, "chosen"))
		return 0;
	tag = fdt_getprop(fdt, chosen, "atag,videolfb", &len);
	if (!tag || len != 20 + sizeof(name))
		return 0;
	base = get_unaligned_le64(tag);
	fps = get_unaligned_le32(tag + 12);
	if (base != LKFB_BASE || get_unaligned_le32(tag + 8) != 1 ||
	    (fps != 6070 && fps != 6089) || get_unaligned_le32(tag + 16) != LKFB_SIZE ||
	    memcmp(tag + 20, name, sizeof(name)))
		return 0;
	return fps;
}

static int __init xinli_publish_fps(void)
{
	/* Live OF keeps both the property and its value after free_initmem(). */
	static struct property prop = {
		.name = "xiaomi,xinli-fps-x100",
		.length = sizeof(xinli_fps_x100),
		.value = &xinli_fps_x100,
	};
	int ret;

	if (!xinli_fps_x100 || !of_chosen ||
	    strcmp(kbasename(of_chosen->full_name), "chosen") ||
	    !of_machine_is_compatible("xiaomi,dandelion"))
		return 0;
	ret = of_add_property(of_chosen, &prop);
	lkfb_ready = !ret;
	return ret;
}
early_initcall(xinli_publish_fps);

static int __init dandelion_lkfb_init(void)
{
	static const char * const consumers[] __initconst = {
		"mediatek,mt6765-disp-ovl", "mediatek,mt6765-disp-ovl-2l",
		"mediatek,mt6765-disp-rdma", "mediatek,mt6765-disp-wdma",
		"mediatek,mt6765-dsi", "xinli,nt36525b-boe-dandelion",
	};
	const struct simplefb_platform_data panel = {
		.width = 720, .height = LKFB_HEIGHT, .stride = LKFB_PITCH,
		.format = "a8r8g8b8",
	};
	const struct resource frame = DEFINE_RES_MEM(LKFB_BASE, LKFB_PITCH * LKFB_HEIGHT);
	struct platform_device *pdev;
	struct device_node *np;
	unsigned int i;

	if (!lkfb_ready || !IS_BUILTIN(CONFIG_FB_SIMPLE) ||
	    IS_ENABLED(CONFIG_FRAMEBUFFER_CONSOLE) || IS_ENABLED(CONFIG_DRM_SIMPLEDRM))
		return 0;
	for (i = 0; i < ARRAY_SIZE(consumers); i++) {
		for_each_compatible_node(np, NULL, consumers[i]) {
			if (of_device_is_available(np)) {
				of_node_put(np);
				return 0;
			}
		}
	}
	np = of_find_compatible_node(NULL, NULL, "simple-framebuffer");
	if (np) {
		of_node_put(np);
		return 0;
	}
	pdev = platform_device_register_resndata(NULL, "simple-framebuffer", PLATFORM_DEVID_NONE,
						&frame, 1, &panel, sizeof(panel));
	if (IS_ERR(pdev))
		return PTR_ERR(pdev);
	pr_info("LKFB: validated one-frame device supplied\n");
	return 0;
}
arch_initcall_sync(dandelion_lkfb_init);
#endif

static u8 lk_devinfo_atag[1024];
static u32 lk_devinfo_atag_len;
static struct property lk_devinfo_atag_prop = {
	.name = "atag,devinfo",
	.value = lk_devinfo_atag,
};

static int __init dandelion_publish_devinfo_atag(void)
{
	int ret;

	if (!lk_devinfo_atag_len || !of_chosen ||
	    strcmp(kbasename(of_chosen->full_name), "chosen"))
		return 0;
	lk_devinfo_atag_prop.length = lk_devinfo_atag_len;
	ret = of_add_property(of_chosen, &lk_devinfo_atag_prop);
	pr_info("T47FDT: publish LK atag,devinfo (%u bytes) to live /chosen rc=%d\n",
		lk_devinfo_atag_len, ret);
	return 0;
}
early_initcall(dandelion_publish_devinfo_atag);

void __init bringup_override_fdt(void)
{
	const void *incoming = initial_boot_params;
	phys_addr_t incoming_pa = initial_boot_params_pa;
	phys_addr_t embedded_pa = __pa_symbol(bringup_board_dtb);
	u32 incoming_size;
	u32 embedded_size;

	if (fdt_check_header(bringup_board_dtb)) {
		pr_err("T47FDT: embedded board FDT failed validation; keeping bootloader FDT\n");
		return;
	}
	if (!incoming || fdt_check_header(incoming)) {
		pr_err("T47FDT: bootloader FDT unavailable; keeping embedded board FDT inactive\n");
		return;
	}
	incoming_size = fdt_totalsize(incoming);
	embedded_size = fdt_totalsize(bringup_board_dtb);
	pr_info("T47FDT: keep %u-byte bootloader FDT at %pa for early scan and reservations; unflatten embedded %u-byte mainline FDT at %pa\n",
		incoming_size, &incoming_pa, embedded_size, &embedded_pa);
#if !IS_ENABLED(CONFIG_DRM_FBDEV_EMULATION)
	if (lkfb_reserved(incoming))
		xinli_fps_x100 = cpu_to_be32(xinli_lk_fps(incoming));
#endif
	{
		int chosen = fdt_path_offset(incoming, "/chosen");
		int len = 0;
		const u8 *p = chosen >= 0 ? fdt_getprop(incoming, chosen, "atag,devinfo", &len) : NULL;

		if (p && len >= (int)(sizeof(u32) + 103 * sizeof(u32)) &&
		    len <= (int)sizeof(lk_devinfo_atag)) {
			u32 count = get_unaligned_le32(p);

			if (count >= 103 && count <= (len - sizeof(u32)) / sizeof(u32)) {
				lk_devinfo_atag_len = sizeof(u32) + count * sizeof(u32);
				memcpy(lk_devinfo_atag, p, lk_devinfo_atag_len);
			}
		}
	}
	initial_boot_params = (void *)bringup_board_dtb;
	initial_boot_params_pa = embedded_pa;
}
