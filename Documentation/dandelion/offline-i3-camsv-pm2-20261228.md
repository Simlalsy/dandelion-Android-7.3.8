> **历史归档说明**：本文记录的是 2026-12-28 离线未上机候选快照；后续真机验证修复版已在 `candidate/dandelion-930`（已合并入 `main`）中取代其相机端口与 IMGO 宽度配置，请以正式分支源码为准。

# 离线内核候选 i3-camsv-pm2（2026-12-28）

本分支保存一轮**离线**内核 bring-up 源码快照，对齐目标仍是 Redmi 9A（dandelion）原厂 4.19 的实际可用功能。

> **状态限制：仅源码、离线审查、主机模型和目标编译构建。未刷写、未加载模块、未启动候选内核，也没有真机相机出流、充电、显示或硬解证据。本分支不是可视为“已通过硬件验收”的发布包，不构成日用等价完成的声明。**

仓库不提交 `Image`、`vmlinux`、`.ko`、`dtb`、boot/recovery 镜像或私有归档。下列哈希用于将源码与私有构建记录对应，不是远程下载校验和。

## 本快照包含的修复

- **HI1337 主摄原型**：新增 `drivers/media/i2c/hi1337.c` 并接入 Kconfig/Makefile 和板级 DTS。首次 ID 探测由受管 runtime PM 上电；同时管理顶层 MCLK 选择与 CAMSYS `CAMTG` 时钟门，并声明 CAM 域的电源域连接。曝光、增益、VTS 控件改为按硬件和软件缓存的可恢复顺序更新。当前用途仍是初始化和 2104x1560 预览原型，还没有覆盖原厂驱动的完整模式/UAPI 功能面，不能当作已可用的相机。
- **CAMSV IRQ 与 runtime-PM 恢复**：不交付 orphan/error/DROP/未配对或失配帧；错误缓冲以 `VB2_BUF_STATE_ERROR` 归还，正常帧使用一次捕获的 IRQ 时间。CAMSV runtime resume 在硬件恢复成功后才解屏蔽 IRQ，失败路径把运行中缓冲标成 ERROR 并关时钟；停止路径幂等；流中 suspend 走显式的硬件停流/同步 IRQ 顺序。真实硬件寄存器顺序、真实曝光时间戳和 forced system suspend 的旧风险未获硬件证明。
- **电量/充电健康报告**：`bq256xx` 与 `mt6357` 不再把采样/读取失败直接解释成健康或已拔线状态；只收敛误报与假状态转换，不是充电全功能验收，也没有执行任何音频相关测试。
- **VCODEC 兼容层防护**：只在所需 9 个 M4U 端口由 M4U 提供者实际接管时继续，并把部分 ioctl 的真实错误返回给调用者。这是防止错误直通硬件的前置保护；硬件视频解码仍未打通，不能据本补丁声称可播放硬解视频。

## 构建与验证范围

- 私有隔离树以 `KBUILD_BUILD_VERSION=906 LOCALVERSION=-align1` 完成 `Image`/`dtbs` 目标构建；编译器 warning/error 行数为 0，最终 `hi1337.o` 与 `mtk_camsv_hw.o` 等哈希在归档中固定。未刷写 `Image` 大小 49,405,960 字节，SHA-256 `99cb4b99a9fab671e222533390113e1a75afcb03ea48db61d967f8c4ad86522c`。
- 本提交的 `configs/dandelion-7.3.8.config` 与上述构建的最终 `.config` 规范化为 LF 后逐字一致（224,504 字节，SHA-256 `1a98c14d9e8455a3be60816a233500091460e9eb459fc7bf29b56ccf87cfef5b`）。它与父提交的差异是为新驱动加入 `CONFIG_VIDEO_HI1337=y`。这不声称仓库公共构建脚本的完整发布路径已重跑。
- `drivers/misc/bringup_fdt_blob.h` 由仓库未修改的 `scripts/dandelion/sync_fdt.py` 从最终 DTS 重新生成并由 `--check` 验证；内嵌规范 DTB 为 48,247 字节，SHA-256 `af7c9c1619365b7feae9a57d8366e70585897723c4191cdab8b1931b6d881d20`。
  - 透明记录：父提交原有的内嵌头与用同一同步器从其自带 DTS 再生成的结果本来就不一致（原头声称 DTB 47,767 字节；再生成得到 47,647 字节、SHA-256 `52668e3a94f3be9fec93e7f45245311bad68021cbb9809fb49d9f486d7d47c99`）。本提交不改写或掩盖父提交历史，只让本快照的头与最终 DTS 一致。
- CAMSV PM2 修复经过独立主机模型重放（ASan/UBSan、隔离网络命名空间）：正常 DPM 路径、时钟恢复失败、流中 suspend 驱动的 quiesce/IRQ 同步、错误缓冲归还和幂等停流均按模型断言通过。归档反汇编核对实际对象调用了对应 vb2 辅助路径。**这些是主机仿真/静态证据，不是在内核硬件上执行过的证明。**
- MCLK/CAMTG/电源域接线依据目标内核实际驱动与 CCF/genpd 调用语义静态核对。审查未给出确定性的静态阻断，但 24 MHz 实际时钟、两电源门时序、CAM 域上下电及首探仍待设备验证；共享 PLL 的 fail-closed 备选稿未纳入。

## 最终源码哈希（原始私有源码 SHA-256）

| 文件 | 字节数 | SHA-256 |
|---|---:|---|
| `arch/arm64/boot/dts/mediatek/mt6765-redmi-dandelion.dts` | 66035 | `ec34c775b990d86ad4f0fcdd5767fead6f963f553c8a557b972ddf5b39dc87ab` |
| `drivers/media/i2c/Kconfig` | 49494 | `f9dbd02ca0bf22687e464662f4af9501f0c1fd688342f03c00deaa77a8120aa4` |
| `drivers/media/i2c/Makefile` | 7169 | `2e184dfa38389f6786a0628c5658cc2479fcdc2222ce1bbb2a6c2e1a8fa630b3` |
| `drivers/media/i2c/hi1337.c` | 56090 | `88c26bf738ec1eb0739ed7aad52483da07f3f6b407627677a79b5e57a6f191fa` |
| `drivers/media/platform/mediatek/isp/mtk_camsv.h` | 9698 | `3e6628ab2a0c1eccd04f2dc98e5224242731e4c55152655f7aa9bb62f920b3ac` |
| `drivers/media/platform/mediatek/isp/mtk_camsv_hw.c` | 21631 | `993776ef4489bc37b7856c2b26474a7b81b763e66914f6589277b82136a56ed9` |
| `drivers/media/platform/mediatek/isp/mtk_camsv_mt6765.c` | 24700（原始 CRLF） | `bbb2fc43c1894b09486060e0fdb91fa1566fa64d60f771cda7801bf3e948dbf7` |
| `drivers/power/supply/bq256xx_charger.c` | 53747 | `6156805c28376be009122b5fa2a1056c131570b6ffd2073da7750d268134a8a0` |
| `drivers/power/supply/mt6357-gauge.c` | 58547 | `4d598911323bf558790cd52646946a8422ca8bfed377cd6f1b623159cf0459bc` |
| `drivers/staging/mtk-vcodec-compat/mtk_vcodec_compat.c` | 26901 | `72b6d27cd1b90516ccaccdba2d05a7860de8014f3ab6bd3174cab34873574f15` |

`mtk_camsv_mt6765.c` 的私有构建原文件含 683 个 CRLF；仓库文本按 `.gitattributes` 规范为 LF（24,017 字节，SHA-256 `a41af230ba2d78e8a2afafdadc7f5f84f7a1aa50eafab2ee3945c0ae6751c347`），内容相同。其余上述源码为 LF。原始内部交接、设备观察快照和二进制归档保留在私有工作区，不随公开分支发布。

## 复现边界

应从干净分支检出并保留垃圾回收前的 Git 对象做审阅。完整设备部署、用户态 HAL、无线/定位和恢复通道的其余工作并未因为本提交而变成已验证；它们需要各自的可复现构建、真机运行证据，以及独立于待测内核的可靠自动恢复路径后才可考虑上机。
