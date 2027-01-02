# EScreen 1.91 eMMC · 固件候选与数据保护

这条流水线只负责 RK3506 1.91 eMMC 的烧录文件，不更改开发工具链、应用目录、开发环境清单或 BoardDuet 版本。它不连接键盘、不自动公开固件。

默认在临时 GitHub Ubuntu 主机内运行锁定的 Ubuntu 22.04 构建镜像。仅在已配置专机时选 dedicated。构建机需要 Python 3、Pillow 和 Noto CJK，用于生成恢复界面的字形。常规任务不使用签名私钥；稳定公钥由本目录和 BoardDuet 共同固定。首次生成工具和根系统后，再编译独立 Recovery，核对引导选路，写入公钥和对应恢复摘要并重新生成最终根系统。产物增加 recovery.img，四分区旧设备禁止手动按未知地址写入。

**维护者入口**：[正式签名、私钥备份、恢复与验签](SIGNING.md)。构建机只生成未签名候选，稳定通道授权由独立的 GitHub Environment 审批任务执行。

**驱动验收**：Rockchip 在单独的根文件系统副本中安装模块。构建容器缺少 `depmod` 时，内核安装脚本可能只警告、不报错。PGS 应在镜像生成前用 Buildroot 的 host-kmod 对最终文件树重建索引。[打包检查](pack.py)直接核对 ext4 内的 `modules.dep`、`modules.alias` 和 UART HID、USB 所需的模块。没有索引时桌面仍可启动，不能以能打开应用代替接板验收。首升及再次重启后都要确认 ADB 重新枚举、设置服务收到键盘的新数据。

## 内部构建产物：升级包与出厂包

| 压缩包 | 用途 | 写入范围 |
| --- | --- | --- |
| `escreen-191-emmc-system.zip` | 同机型、已确认布局相同的系统升级 | 仅 `boot`、`rootfs`。随附 `parameter.txt` 只用于目录识别，**不要勾选分区表**。不含用户分区、Loader、U-Boot 或整包。 |
| `escreen-191-emmc-factory.zip` | 新设备初始化或明确接受清空的维修 | Loader、分区表、U-Boot、boot、rootfs、userdata。按出厂流程会覆盖个人数据，绝不是普通升级。 |

解压到各自的新目录，核对 `SHA256SUMS`、`firmware.json` 的机型、版本、源码提交、分区摘要、预装版本及写入清单。清单用于复核，并非签名，BoardDuet 不会自动执行它。工作台读的是**镜像目录**的分区表，不代表已读取实机 GPT。当前布局按 512 字节扇区计，boot 从 0x4000 开始，rootfs 从 0xa000 开始，userdata 从 0x30a000 开始并向后扩展。布局未知或不同，先停下核对，不能承诺保留。本表描述的是四分区直接刷写，不具备六分区 Recovery 的掉电恢复能力。

- 保留 userdata 时，标准应用配置、存档、系统偏好和公共文件留在原分区；新版本仍需兼容已有格式。不要把机内副本当作外部备份。
- 旧系统的 Wi-Fi、软件源与已批准的开发者公钥策略在 rootfs。升级前用支持机内配置备份的 BoardDuet，在本机通过 ADB 分项保存；升级后在同一台电脑、同一把键盘上分项确认恢复。没有成功回执时不要假设已经备份。
- 用户后装应用、上个版本、开发版的正式版副本和附加运行库也在 rootfs，不在配置备份内。记录来源并另存需要的安装包，升级后重新安装。不要整目录覆盖新版系统、应用、官方信任锚或设备身份。

## 维护者流程

合并前可在本仓库分支手动运行 **EScreen 191 firmware**（不勾选专机），只使用 GitHub 托管的临时主机。分支演练生成单独的 `escreen-191-rehearsal` 工件，不能交给正式签发，不能替代主线候选或实机验收。不会自动为 PR 启动耗时的冷构建。

1. 默认使用临时 GitHub 托管主机。可选：在 SDK 仓库给可信构建任务准备独立的 Linux x86-64 自托管 Runner，标签 `rk3506-firmware`。需要 Git、Python 3.10+、GNU 工具、Docker 和正常 HTTPS 下载；非 root 账户能运行 Docker。工作区使用原生 ext4、btrfs 或 f2fs，建议预留至少 60 GiB，并按实际构建峰值调整。不要挂载个人目录、USB 或签名密钥。使用专用或一次性机器，限制可执行的工作流及标签创建权限，不能供外部 PR 使用。
2. 审核 [构建脚本](build.sh) 内固定的 EScreen 提交和子模块、仓库的完整 SDK 清单与锁、开发镜像摘要。更改这些输入要经 PR。普通 PR 只在 GitHub 托管环境运行[离线配方测试](../../.github/workflows/check-firmware.yml)。
3. 合入 main 后，手动运行 [EScreen 191 firmware](../../.github/workflows/firmware.yml) 按 [VERSION](VERSION) 做一次候选演练，仅生成保留 14 天的 Actions 工件，不创建标签或 Release。自行在隔离构建机复现可运行 `RUNNER_TEMP=$(mktemp -d) bash scripts/firmware/build.sh "firmware-v$(cat scripts/firmware/VERSION)"`。输入须已提交。每次从空目录恢复锁定源码，只复用专用的 Buildroot 下载缓存（可通过 `FIRMWARE_DL_DIR` 指定），不复用旧系统、用户分区或 `update.img`。
4. 正式发布走 [Stable firmware](../../.github/workflows/stable-firmware.yml)。手动构建使用 run ID 指定已验收的候选；main 对应的版本标签构建成功后自动进入审批。审批前核对清单，审批后自动签发、发布并切换通道。System、裸 Recovery、原始校验表仅供内部冷构建核验。
5. 发布前在专用测试板验证：旧系统写入可识别的临时偏好、应用存档、网络、测试信任和公共文件；核对实际分区，只写系统两项；断电重启后核对挂载、偏好和存档，分别恢复网络和测试信任，确认不覆盖新增配置。再在允许清空的测试板验出厂包，确认无继承数据。记录机型、摘要、启动与回归结果，核对二进制分发许可后才由维护者公开。**自动打包不代表实机验收通过。**

### 六分区升级中的应用

与四分区直接刷写不同，六分区 Recovery 在写回签名系统后按升级前的安装集合恢复个人应用、普通回滚槽、正式版备份与运行库。不会因为某应用是出厂预装而撤销用户卸载。桌面与新增运行库保留新版；新旧运行库、应用文件与权限一并回读核对，异常进入恢复路径。

**发行顺序**：固件配方必须锁定包含配套应用和系统服务的源码提交。先发布对应的官方应用目录，再发布固件。审批和对外上传前都按[目录校验](app_catalog.py)验证官方签名、目标平台及各预装应用版本，系统桌面除外。若官方软件源缺包或版本比预装版低，暂停新固件发布，不替用户降级。续期和撤回不依赖应用源在线。

### 连续更新的 Recovery 身份

USB 首次迁移时，以独立验签的 USB 清单、目标系统的配对记录和实际 p4 分区三方一致为准。普通 OTA 只写 boot 和 rootfs，不能把后续出厂镜像里的 Recovery 摘要当作本机实际值。进入写入阶段之前，安装器会核对当前固件公钥、通道、配对记录和分区准确长度内的字节，把核对后的身份放入双份事务记录。断电重入时重新检查；恢复设置时检查新版公钥和协议，再将原 p4 的身份原子写回新版系统。此操作不写 p4，不接受外部替代公钥。换密钥或更换恢复协议需要独立的迁移流程。

新版 [Recovery](recovery/install.py) 在用户分区写满时优先取消未写入的任务或回退已写入的系统，诊断日志不能挡住恢复。取消时的掉电续接须再次核对启动标记。此能力只随配套 Recovery 部署；普通 OTA 保留 p4，不得将新工厂镜像的能力当作既有键盘已具备的能力。

## 本地检查

在仓库根目录，使用 Linux、Git、Python 3.10+、e2fsprogs、python3-cryptography、python3-pil 和 fonts-noto-cjk-extra。用 `ESCREEN_BUILDROOT=/path/to/buildroot python3 -B -m unittest scripts.firmware.test_continuity` 对照清单锁定的 Buildroot 复核连续更新，基础测试如下：

```bash
bash -n scripts/firmware/build.sh
python3 -B -m unittest -v scripts.firmware.test_pack scripts.firmware.test_keys scripts.firmware.test_signing scripts.firmware.test_promotion scripts.firmware.test_recovery
```

测试仅创建临时 ext4 文件，检查错误布局、自动格式化、私有数据混入、出厂权限、预装清单、陈旧版本、异常链接和两包边界。实际打包用 SDK 同版 e2fsck 和 debugfs 只读检查最终分区，检查写入 rootfs 的构建标识、用户数据保护脚本、根证书、官方公钥、应用清单及 ARM 程序，再逐项回读 ZIP。模板、布局或 Wi-Fi 初始值有意变化时，需同步核对升级兼容性和 BoardDuet 的恢复规则，不能简单跳过检查。

## O0 · 1.91 独立恢复环境诊断原型

[构建工具](recovery/build.py)只在指定的新目录内生成实验用 FIT，**不进入固件发布包，不作为可刷写的 Recovery**。输入为本地已构建的 PGS SDK、同次构建的 1.91 ARM 内核、设备树、资源及已有交叉工具链；另需 fdtget、fdtput、系统 C 编译器、qemu-arm-static、python3-pil 和 fonts-noto-cjk-extra（构建时使用 Noto Sans CJK SC Medium 渲染固定文案）。不要把输入 SDK 指向用户数据或发布附件。

```bash
# 在 SDK 分发仓库根目录执行，SDK 指向已有完整构建的绝对路径
work=$(mktemp -d)
python3 -IB scripts/firmware/recovery/build.py "$SDK" "$work/probe"
ESCREEN_PROBE_INIT="$work/probe/init" python3 -B -m unittest -v scripts.firmware.test_recovery
```

- 现有内核支持外部 initramfs，但未启用 RD_GZIP。使用内核的 gen_init_cpio 和未压缩的最小 cpio；只在临时 DTB 保留串口/控制台参数和设置 rdinit，不改变正常系统的根分区、分区表或内核配置。构建后回读四个 FIT 组件、长度、摘要和引用。哈希不是发行签名。
- [ARM /init](recovery/probe.c)仅挂载 proc、sysfs 供查询，另外使用静态字符设备节点 /dev/fb0 绘制诊断状态，不含通用 recovery、updateEngine、Shell、刷写或格式化操作。只报告机型、介质、挂载状态和候选布局匹配结果。原四分区返回 MIGRATION_REQUIRED，两个模拟布局返回 PROBE_ONLY，其他请求均不是安装许可。
- 候选布局暂用 uboot、boot、rootfs、recovery、misc、userdata；1536 / 1376 MiB 是两种容量试算，不是量产参数。编译与 QEMU 用户态测试不能证明引导程序选路、真实 GPT 校验、内核启动、实板内存峰值或断电再入。需在获准的专用测试板上独立完成这些验证。普通 OTA 不写 GPT、Loader、引导程序、恢复环境或 userdata 分区镜像。

### Recovery 显示与离线检查

通用恢复配置的 NO_UI 控制通用程序，并不关闭本原型的独立[帧缓冲渲染器](recovery/display.c)。仅 PID 1 在确认 1.91 机型后尝试显示；校验字符设备号、Rockchip 驱动、物理 240×536、32 位真彩布局、行跨度和映射长度，逻辑画面 536×240 的 (x,y) 对应 (239-y,x)。由于不依赖 fbcon，显式提交平移与解除消隐。驱动尚未就绪会限时等待，失败仍保留串口诊断。串口的 submitted 只表示调用成功，不能证明面板已经亮起。

[构建期文字](recovery/labels.py)以 4 位灰度遮罩编入静态 init，无需主系统、字库文件、LVGL、网络或用户数据。只显示实际检测结果；通过检查不代表已安装。错误码 E01–E08 依次表示布局未知、起点异常、容量异常、标签不符、末尾范围不符、未识别 eMMC、已挂载或无法确认、恢复环境挂载失败。机型不匹配不驱动屏幕。诊断原型没有写盘操作，退出提示不适用于将来的真实升级写入阶段。

非 PID 1 运行 `--inspect` 或 `--preview` 时只读取当前目录下的模拟 proc/sys 树，分别输出状态文本和 536×240 PPM；构造样本见[测试](test_recovery.py)。测试对比原生和 ARM 的每个像素并检查带填充行的边界。不可在正常桌面抢占显示，仍需在专用板上检查从引导画面切换、背光、方向及串口回退。

### 独立启动和断电边界验证

本节只在本地临时目录、虚拟机或模拟存储中运行，不访问 USB。以下各项不能替代实板启动，尤其不能据此允许无人值守升级。

1. **设备树一致性。** 当前 U-Boot 开启 ROCKCHIP_RESOURCE_IMAGE 和 USING_KERNEL_DTB，可先读取资源内的 rk-kernel.dtb，再在 FIT 处理阶段复用。仅替换 FIT 的 fdt 项不足以保证使用恢复参数。[构建器](recovery/build.py)要求输入资源与正常内核的 DTB 相符，使用 SDK 的 resource_tool 在新目录重新打包、保留原标志图并回读，两处 DTB 必须逐字节一致。正常系统的 resource.img 和 DTB 不会改变。
2. **显示。** [显示输出测试](recovery/test_output.c)用内存替代 framebuffer，覆盖驱动参数、缺屏、错误设备、短缓冲区、映射失败、提交失败、解除消隐失败和重试释放。与离屏图像比较互补；无法证明面板背光、实际扫描输出或引导标志交接。
3. **启动模式。** [选路夹具](recovery/verify_uboot.py)直接从配套 SDK 取启动模式和 FIT 选分区的 C 函数，在主机上用内存中的分区名、寄存器和 BCB 读取结果执行；按非 Android FIT 模拟无 Android 版本。需要已经配置的 U-Boot 和内核源码。候选 12 MiB 状态区须匹配引导程序查找的 misc，不能随意改名。此测试不是对整套 U-Boot 的仿真。
4. **传输边界。** [本机回环检查](recovery/verify_transport.py)只连接临时回环 TCP 接收器，比较主机实际发送的字节，接收完即返回失败，绝不接受启动请求。传输字节不一致则不应直接拿该客户端试验原始 FIT。不要因为缓冲区足够就推断设备能启动。
5. **虚拟冷启动。** [无盘验证](recovery/verify_vm.py)从最终 FIT 回读原 initramfs，检查归档白名单。使用 QEMU virt 和适配 PL011 的独立临时内核，不连接磁盘或网络。虚拟机没有 Rockchip 安全监控和 DRM 硬件，仅在虚拟机命令行排除对应的两个硬件初始化调用，不改变交付镜像。测试中途终止虚拟机、再次启动、机型不匹配和低内存无屏路径。NO_EMMC 是无盘样例的预期结果，不是升级通过。

在上节已经构建诊断原型后，可从分发仓库根目录复现。先准备 qemu-system-arm、cpio、内核编译依赖和官方配套交叉编译器。源码目录应为与已编译 SDK 对应的干净检出。测试专用配置与输入分开：

```bash
set -euo pipefail
kernel="$SDK/kernel-6.1"
src="$work/source"
obj="$work/linux"
mkdir "$src" "$obj"
git -C "$kernel" archive HEAD | tar -xf - -C "$src"
cp "$kernel/.config" "$obj/.config"
"$src/scripts/config" --file "$obj/.config" --enable ARCH_VIRT --enable SERIAL_AMBA_PL011 --enable SERIAL_AMBA_PL011_CONSOLE
export ARCH=arm
export CROSS_COMPILE="$SDK/prebuilts/gcc/linux-x86/arm/gcc-arm-10.3-2021.07-x86_64-arm-none-linux-gnueabihf/bin/arm-none-linux-gnueabihf-"
make -C "$src" O="$obj" olddefconfig
make -C "$src" O="$obj" -j6 zImage
python3 -IB scripts/firmware/recovery/verify_vm.py "$SDK" "$work/probe" "$obj/arch/arm/boot/zImage"
python3 -IB scripts/firmware/recovery/verify_uboot.py "$SDK" "$work/probe"
```

**以下是两个单独的安全检查，不得跳过失败结果。** 原 U-Boot 在标记读取故障仍回到 boot 时返回 2；启用 ESCREEN_BOOT_GUARD 的 1.91 配置应通过 25 个正常与异常场景。后者需要传入本机待检查的 fastboot 可执行文件路径，传输内容不同时返回非零。

```bash
python3 -IB scripts/firmware/recovery/verify_uboot.py "$SDK" "$work/probe" --require-fail-closed
python3 -IB scripts/firmware/recovery/verify_transport.py "$FASTBOOT" "$work/probe"
```

只在诊断验证后推进后续开发。普通重启请求不是可靠的断电记录；启动控制状态、掉电后读异常的保守救援、看门狗及写入回读必须另行设计与实测。不要在现有四分区键盘上试写恢复标记或重分区。


### 1.91 启动完整性保护

构建时使用更新后的 1.91 eMMC 配置；独立输出时给 [选路回归](recovery/verify_uboot.py) 指定对应的配置和普通系统 boot FIT。脚本使用 SDK 的分区选择代码，主机上需有 C 编译器与 libssl-dev。只在内存副本注入损坏，运行不连接真实设备。

```bash
python3 -IB scripts/firmware/recovery/verify_uboot.py "$SDK" "$work/probe" \
    --uboot-config "$UBOOT_BUILD/.config" --boot "$SYSTEM_BOOT" --require-fail-closed
```

[六分区测试夹具](recovery/test_boot_guard.c)仅用于挂载前的选路验证。四分区正常设备无 misc，不强制迁移；校验失败进入 USB 救援。新布局仅当正常 FIT、ext4 标识、空闲 BCB 和两份完成记录均符合约定时选择主系统。缺少可用 Recovery 时回退 USB。完成记录和校验值不替代固件发行签名、写入全量回读及启动结果确认。主系统看门狗不能覆盖 Recovery 写入阶段。

## 键盘联网更新 O1：独立签名与离线准备

稳定通道使用 [release.py](release.py)，参见[离线签发手册](SIGNING.md)。原始包、恢复镜像和授权媒体由独立签名的发布校验表绑定；板端协议仍使用单独的通道签名。普通 OTA 仅处理 boot 和 rootfs，不包含 userdata、分区表、Loader、U-Boot 或 Recovery。签发、上传版本资产、切换通道彼此独立。

[ota.py](ota.py) 的直接命令行仅用于工程身份，显式选择 `--channel engineering`。工程密钥不签发稳定通道。身份和公钥不匹配的工程板不能直接用作稳定通道验收。

## O2：单独构建带固件公钥的恢复环境

[诊断生成器](recovery/build.py) 默认仍为无写入能力的诊断产物。[独立构建器](recovery/keyed.py) 接受已核实的同板诊断输出目录，从中取同一内核、设备树与资源，另构建带离线安装器的 initramfs。编译机需具备匹配的 RK3506 SDK、target 的 ARM Python 3.11 与 OpenSSL、带事务和备份模块的 Buildroot overlay。命令只构建，不刷写：

```sh
python3 -IB scripts/firmware/recovery/keyed.py "$SDK" "$PROBE" "$PUBLIC" "$NEW_DIR" --channel engineering
sha256sum "$NEW_DIR/recovery.img"
```

- 只提供独立 Ed25519 **公钥**。工程验证与 stable 互斥。工程签名用 ota.py 的 `--channel engineering`，需开发清单显式设置 channel 为 engineering、engineering_key 为相应公钥文件 SHA-256。不要向稳定发布上传工程材料。正式通道仍须独立审查源码及全新构建、另配生产密钥与配套恢复文件。
- [PID 1](recovery/installer.c) 显示实际执行阶段，启动 [离线安装器](recovery/install.py)，不从用户区执行脚本。安装镜像与原只诊断镜像的用途不同，前者只在核实硬件布局、指定 BCB 命令和本设备事务时运行；没有有效任务时不会启动安装。启动前另行核实实际 Recovery 分区和 U-Boot 版本，普通后续 OTA 不覆盖 Recovery。
- 根系统、恢复环境、签名清单和工作台四者不能共用一个版本号推断兼容性。最终 rootfs 除版本文件与验证公钥外，还需匹配已部署 Recovery 的 /etc/escreen-recovery.json、备份服务及 S99pgs-trial；仅有 OTA 公钥不是允许自动安装的充分条件。具体介质契约见匹配 Buildroot 的 board/rockchip/rk3506/OTA.md。

[构建器](recovery/keyed.py) 同时生成 escreen-recovery.json，包含实际 FIT 长度、摘要、通道、公钥文件摘要 public_sha256。生产目录只认 stable 且公钥摘要一致的配对信息。将审核过的记录和对应的公钥注入同一次受信系统构建。为了避免旧系统服务搭配新设置界面，带 OTA 标记的出包还检查 Clock1、Proxy1、D-Bus 策略、桌面代理传递以及 Python 代理组件。

[归档工具](archive_previous.py) 是成功验收后的显式维护动作，不是 Recovery 自动回滚流程。只能在已回读 healthy、同设备、同目标版本、无恢复命令、保护备份完整时对**本次**临时分区镜像归档。以设备 Python 执行 `python3 -IB archive_previous.py --confirmed X.Y.Z`；先保留足够压缩空间，校验源摘要、压缩后解压长度和摘要都正确后才移除对应原始临时文件。文件仍含私人数据，只供原设备离线救援。已归档的副本不支持直接由当前写入器自动回滚，不加入分发或日志。

## BoardDuet 简易模式的本地媒体

[desktop.py](desktop.py) 由[正式签发入口](SIGNING.md)调用。USB 和脱机授权不是默认操作，须单独选择。

- 仅在提供 --offline 时生成 escreen-191-emmc-offline.zip（签名目录、两份压缩镜像、域隔离的 offline.sig）。新系统仍核实设备、序号、有效期、镜像内容、时间及备份，不接受仅复制的在线缓存。
- 仅在提供 `--usb` 时生成 escreen-191-emmc-usb.zip 与 boardduet.json。**四分区 → 六分区的 USB 首次升级会清空用户数据**。即使用户区起点不变，也要用出厂模板重建文件系统，不自动恢复旧设置、存档、机内备份、用户文件和后装应用。这里的清空不是对 eMMC 的安全擦除。旧系统备份不含用户区，须另外导出配置、另存个人文件。
- `boardduet.usb.v2` 要求签名绑定 `wipe_userdata=true` 和 U-Boot、boot、rootfs、Recovery、userdata 五份镜像。签发前检查 `usb_verify=2`；只支持旧回读协议的构建必须重新生成配套的 Recovery 与 rootfs。不含 Loader 和通用分区表。工作台使用预置固件公钥，不能从升级包自举信任。
- 在线首次升级从 sdk 仓库 ota-191-stable 标签下的 boardduet.json 查询，升级包也取自同一稳定入口，避免续期后读到旧授权。使用本地包时检查同一份嵌入签名。Loader 写后保持未完成状态，设备端核实签名、机型及实际分区并回读 boot、rootfs、Recovery 和用户分区模板后才允许正常启动；不要把通用出厂包当作首次迁移包。
- 在专用旧设备完成掉电、应用数据与回退演练前，不将该配方用于量产。脱机授权在有效期内无法感知从未联网取得的后续撤回，应缩短有效期并保护签名机。
