# RK3506 SDK · Repo 离线底包与 GitHub 工程

**这是用于编译系统的 SDK 源码，不是预编译的应用工具链。** 在新的 Linux 目录使用，不要解压到已有 SDK。Ubuntu 22.04 x86-64 需要 Git、GNU tar、gzip、Python 3.10、Python 2.7 和支持软链接的文件系统。自动下载底包需要 curl，不需要 GitHub 账号、GitHub CLI 或 SSH 密钥。建议预留至少 15 GiB 用于下载和展开，编译及依赖缓存另计。Windows 请使用 Linux 卷，不要把 Repo 元数据直接解压到 NTFS 工作目录。

## 一次准备完整源码

在新的工作目录执行：

```sh
git clone https://github.com/PhageStudioEscreen/sdk.git sdk
cd sdk
python3 prepare.py --sync
```

脚本从引导仓库的 GitHub Release 下载与 [sdk.lock.json](sdk.lock.json) 匹配的底包，校验大小和 SHA-256，再从 GitHub 获取四个项目的指定提交，用 Python 2.7 运行底包中的 Repo 工具进行本地同步，最后检查 45 个项目和 14 条链接。不替换系统 Python。仅使用已信任的引导仓库和锁文件。

如需手动下载，可从 [Releases](https://github.com/PhageStudioEscreen/sdk/releases) 获取与锁文件匹配的附件，在引导仓库根目录执行：

```sh
python3 prepare.py --assets /path/to/assets --sync
```

## 分步初始化 SDK

1. 下载 Release 附件并核对 SHA256SUMS。只有一个压缩包时，也可以直接在空 SDK 目录运行 `tar -xzf /path/to/assets/rk3506-offline-*.tar.gz`。分卷时用引导脚本自动校验、拼接并解压，或按编号顺序拼接解压。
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

若 `python` 不是 Python 2.7，改用 `python2 .repo/repo/repo sync -l` 或前面的 `--sync` 方式。底包中的 Repo 版本 在 Python 3.10 下缺少 formatter 模块。**不要使用不带 -l 的全量 repo sync**：其余 41 个项目没有对外可用的 Git 地址。

## 内容和边界

| SDK 目录 | 取自 |
|---|---|
| u-boot | [u-boot](https://github.com/PhageStudioEscreen/u-boot) |
| kernel-6.1 | [kernel](https://github.com/PhageStudioEscreen/kernel) |
| buildroot | [buildroot](https://github.com/PhageStudioEscreen/buildroot) |
| device/rockchip | [device-rockchip](https://github.com/PhageStudioEscreen/device-rockchip) |
| 其余 41 个路径 | 底包中的 35 组离线 Git 对象，仅保留各自锁定的提交及其文件树 |

底包含 [Repo 工具](https://github.com/PhageStudioEscreen/repo) 与 [manifest](https://github.com/PhageStudioEscreen/manifest) 的固定版本。初始使用离线子清单；四个仓库的对象都已校验后才切换到完整清单。网络中断后重跑准备命令，已经就绪的对象可复用。脚本针对首次初始化，不用于重置工作区、移动分支或强制更新 SDK。分支前进不会自动改变本版 SDK。

完整源码还需单独准备同级 [escreen](https://github.com/PhageStudioEscreen/escreen) 工程及其子模块，然后按板型配置 Buildroot。这里的离线同步不代表首次构建也能断网，不包含编译后的 host、staging、下载缓存或固件。原厂源码、工具、固件二进制及示例密钥保留各自的许可和使用约束；不要把原厂示例密钥用于正式签名。
