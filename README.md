# RK3506 SDK · 应用工具链与系统源码

## 只开发 EScreen 应用

BoardDuet 选择「仅应用开发」，按工程版本、SDK、开发镜像的顺序选择并确认安装。手动获取时请用 [toolchain-v0.9.2](https://github.com/PhageStudioEscreen/sdk/releases/tag/toolchain-v0.9.2) 的 **rk3506-sdk.tar.zst**（约 88.7 MiB），不要下载完整固件底包或 GitHub 自动生成的 Source code。配套源码、许可及校验值与二进制在同一 Release。Docker 镜像不预装 SDK。编译器在 x86-64 Linux 中运行，目标是 RK3506 ARM hard-float。维护者参见[工具链构建与验证](scripts/app_sdk/README.md)。

## 升级或初始化键盘

[固件构建、候选发布与数据保护](scripts/firmware/README.md)独立于开发环境下载。EScreen 1.91 eMMC 同布局升级只写 boot 和 rootfs，不写分区表或 userdata；旧布局 USB 首次升级和出厂包都会清空用户数据。请先备份仍在系统分区的配置，保留重要文件的机外副本。维护者参见[固件正式签发、验签和私钥备份](scripts/firmware/SIGNING.md)。

## 需要编译系统固件

使用 BoardDuet 可选「完整 SDK 开发」，由工作台在新目录准备、验证和切换整套源码。以下是手动还原方式，请在新的 Linux 目录使用，不要解压到已有 SDK。Ubuntu 22.04 x86-64 需要 Git、GNU tar、gzip、Python 3.10、Python 2.7 和支持软链接的文件系统。自动下载底包需要 curl，不需要 GitHub 账号、GitHub CLI 或 SSH 密钥。建议预留至少 15 GiB 用于下载和展开，编译及依赖缓存另计。Windows 请使用 Linux 卷，不要把 Repo 元数据直接解压到 NTFS 工作目录。

## 一次准备完整源码

在新的工作目录执行：

```sh
git clone https://github.com/PhageStudioEscreen/sdk.git sdk
cd sdk
python3 prepare.py --sync
```

本仓库同时发布 [工程清单](default.xml)、[底包锁文件](sdk.lock.json) 和 [初始化脚本](prepare.py)。无需另外克隆清单仓库或执行 `repo init`。

脚本按锁文件从本仓库的 Release 下载底包，核对大小和 SHA-256，再按清单从 GitHub 获取四个项目的指定提交。最后用 Python 2.7 运行底包中的 Repo 工具进行本地同步，检查 45 个项目和 14 条链接。不替换系统 Python。

如需手动下载，可从 [Releases](https://github.com/PhageStudioEscreen/sdk/releases) 获取与锁文件匹配的附件，在引导仓库根目录执行：

```sh
python3 prepare.py --assets /path/to/assets --sync
```

## 分步初始化 SDK

1. 克隆本仓库，按 [sdk.lock.json](sdk.lock.json) 的 `tag` 和 `parts` 下载对应的 Release 底包到 `/path/to/assets`。后续命令在克隆的仓库根目录执行。
2. 仅还原不变的 41 个项目，整个过程可以断网：

```sh
python3 prepare.py --offline-only --assets /path/to/assets
.repo/repo/repo sync -l
python3 prepare.py --verify
```

3. 补齐四个在线项目。只有第一条命令需要联网。也可以跳过第 2 步，直接执行本段：

```sh
python3 prepare.py --assets /path/to/assets
.repo/repo/repo sync -l
python3 prepare.py --verify
```

若 `python` 不是 Python 2.7，改用 `python2 .repo/repo/repo sync -l` 或前面的 `--sync` 方式。底包中的 Repo 工具依赖 Python 3.10 已移除的 formatter 模块。**不要使用不带 -l 的全量 repo sync**：其余 41 个项目没有对外可用的 Git 地址。

## 内容和边界

| SDK 目录 | 取自 |
|---|---|
| u-boot | [u-boot](https://github.com/PhageStudioEscreen/u-boot) |
| kernel-6.1 | [kernel](https://github.com/PhageStudioEscreen/kernel) |
| buildroot | [buildroot](https://github.com/PhageStudioEscreen/buildroot) |
| device/rockchip | [device-rockchip](https://github.com/PhageStudioEscreen/device-rockchip) |
| 其余 41 个路径 | 底包中的 35 组离线 Git 对象，仅保留各自锁定的提交及其文件树 |

## 版本与更新

- [default.xml](default.xml) 是完整清单，记录工程目录、提交和软链接。更新上表四个在线项目时，维护者只需修改对应的 `revision`，验证后发布新的 SDK 版本。分支前进不会改变已发布版本。
- [sdk.lock.json](sdk.lock.json) 锁定可复用的离线底包。底包包含 [Repo 工具](https://github.com/PhageStudioEscreen/repo) 及本地清单基线。只更新四个在线项目的提交，不需要重新打包；更改固定项目、路径、链接或 Repo 工具时，需要配套的新底包。
- 初始化先使用离线清单，四个在线项目校验通过后才切换到完整清单。下载中断后重复原命令，已就绪的对象可复用。脚本不会自动迁移已初始化的工程；要试用另一版本，请在新目录检出该版本，可用 `--assets` 复用已下载的匹配底包。

完整源码还需单独准备同级 [escreen](https://github.com/PhageStudioEscreen/escreen) 工程及其子模块，然后按板型配置 Buildroot。这里的离线同步不代表首次构建也能断网，不包含编译后的 host、staging、下载缓存或固件。原厂源码、工具、固件二进制及示例密钥保留各自的许可和使用约束；不要把原厂示例密钥用于正式签名。

## 开发环境查询与发布

[development.json](development.json) 是开发环境的兼容版本清单，独立于固件的 [default.xml](default.xml) 和应用 SDK 的发布标签。BoardDuet 不携带这些资源的副本。它按需匿名查询，已安装环境不会跟随新清单自动重建。不要把固件 Latest 当作应用 SDK。

- `sdk` 指向应用工具链的独立发布附件。只更新此项时保留已有的 `full` 基线。
- `full` 指向已经可以匿名获取、完成验收的本仓库 Git 提交。依次对 `prepare.py`、`default.xml`、`sdk.lock.json` 计算 SHA-256，拼接三个二进制摘要，再求一次 SHA-256。工程数来自该提交的清单，下载大小仅统计底包，额外 Git 下载和展开空间不在内。
- 先合入并验证 SDK 源码基线，再用其完整提交号作为 `FULL_SDK_COMMIT` 生成清单，避免提交引用自身。不要仅因文档或工具链变更而推进完整 SDK 版本。BoardDuet 自身的发行、键盘固件升级与这两种 SDK 均不联动。

1. 先在 [Docker 仓库](https://github.com/PhageStudioEscreen/docker) 验收镜像与固件 Compose。更新本地 docker 和 escreen 的远端分支及标签。使用已验证的完整镜像引用，不能用浮动别名。
2. 将通过 SHA256SUMS 验证的应用 SDK 清单与二进制放在同一目录。在 SDK 仓库运行下列命令。默认读取同级 docker、escreen，可用 `--docker`、`--escreen` 指定位置。配方来自镜像版本标签，固件配置来自 Docker 的 origin/main，子模块地址来自 EScreen 的 .gitmodules。

   ```bash
   python3 -IB scripts/development.py --image "$IMAGE_WITH_DIGEST" --sdk "$ASSETS/rk3506-sdk.json" --full-ref "$FULL_SDK_COMMIT"
   python3 -IB scripts/check_development.py
   python3 -B -m unittest scripts.test_development scripts.repo_sdk.test_repo_sdk
   ```

3. 检查差异并通过 PR 更新 main，再用 BoardDuet 空缓存验收下载、导入和重开。发布镜像或工具链本身不会自动切换此清单。回退时恢复上次已验收的清单，并保留其引用的 Git 提交和 Release 附件。

### 开发预发布

测试使用 [development-v0.9.2](https://github.com/PhageStudioEscreen/sdk/releases/tag/development-v0.9.2) 等开发预发布，保持非 Latest，不触发 EScreen 应用签名。用 `python3 -B scripts/development_release.py 0.9.2 0.9.2 /path/to/oci-manifest.json` 生成说明，参数为工程版本、完整 SDK 版本及固定镜像清单。核对 EScreen 的 origin/master，再将包含机器可读注释的完整说明用于对应的开发发布。每条记录是一组可用配套关系。应用 SDK、镜像分别要求匹配的工具链和 Docker 发布，不能只改标签。不要覆盖已经发布的版本。

### 完整固件离线底包

仅在固定工程、路径、链接或 Repo 工具改变时重新制包。用 Linux 上已同步且清单与 Git 提交一致的 SDK 输入，在本仓库执行 `python3 -IB scripts/repo_sdk/pack.py /path/to/sdk /new/output`。输出目录必须未使用且在输入目录之外。只导出锁定提交和对象，不带工作副本改动、原机配置或缓存。核对授权后仅把 assets 作为附件；repository 提供新的清单与底包锁，不要用它覆盖本仓库的其他文件。只更新在线工程的 revision 时沿用原底包。
