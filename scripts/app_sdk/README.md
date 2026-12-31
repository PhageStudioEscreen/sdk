# RK3506 应用开发工具链 · 维护者

BoardDuet 普通用户只需获取 `rk3506-sdk.tar.zst`。本工具链用于 Linux x86-64 向 ARM hard-float 交叉编译；不含固件、应用工程、开发者凭据或容器镜像。与固件 SDK 的 Repo 底包无关，不替代系统服务和内核开发环境。

## 从公开源重建

需要 Linux x86-64、Git、Python 3.10+、GNU tar、zstd、patchelf、Bubblewrap 和 Buildroot 的主机编译依赖。Ubuntu 22.04 为基准。使用空目录及支持符号链接的文件系统。仓库根目录执行：

```bash
set -euo pipefail
source scripts/app_sdk/revisions.env
base=$(mktemp -d)
for repo in buildroot kernel; do
    git init -q "$base/$repo"
    revision=$BUILDROOT_REV
    if [ "$repo" = kernel ]; then revision=$KERNEL_REV; fi
    git -C "$base/$repo" fetch --depth=1 "https://github.com/PhageStudioEscreen/$repo.git" "$revision"
done
# 先按同一 Release 的 SHA256SUMS 核对源码附件
tar --zstd -xf rk3506-sdk-sources.tar.zst -C "$base"
scripts/app_sdk/build.sh "$base" "$base/work" "$base/app-sdk-sources"
python3 scripts/app_sdk/pack.py "$base/work" "$base/assets" toolchain-v0.9.2
python3 scripts/app_sdk/verify.py "$base/assets" toolchain-v0.9.2
```

如果本机已有两份 Git 仓库和 Buildroot 下载缓存，可用 `scripts/app_sdk/build.sh /path/to/sdk /path/to/new-work`。默认取 SDK 下的 buildroot/dl，也可将第三个参数指定为缓存目录。构建不切换分支，不修改原 SDK 的 output、latest、下载目录或已有工程。

- [revisions.env](revisions.env) 固定 Buildroot、内核、冒烟验证用的 EScreen 和构建镜像版本。脚本只导出指定的 Git 提交，不携带 Git 历史和用户设置。
- [downloads.sha256](downloads.sha256) 只列应用工具链及其构建依赖。依赖归档来自同版源码附件中的 sources、host-sources 和 build-sources，不打包整个 dl。引导依赖和最终随包分发的组件不是同一集合。
- [compile.sh](compile.sh) 在固定的 /work 前缀断网编译 [40 个目标](packages.txt)及其依赖。中断后保留独立工作目录，核实输入未变再执行 `scripts/app_sdk/resume.sh /path/to/work`。依赖锁或源码版本变更必须新建工作目录。
- [pack.py](pack.py) 检查安装清单、许可、源码、路径与工具链并生成独立资产。省略标签时只输出无下载地址的离线清单。重建产物受主机工具版本等影响，应重新核验，不能替换已发布标签下的文件。
- 发布资产只有工具链、配套源码、JSON 和 SHA256SUMS。必须先按新版本号打包，检查许可与分发范围，执行 [verify.py](verify.py)，在只读工程及 SDK 挂载下运行 [smoke.sh](smoke.sh)。正式发布后匿名下载并校验摘要，再更新 BoardDuet 的固定下载清单。

## GitHub Actions

[应用 SDK 工作流](../../.github/workflows/toolchain.yml)只响应独立工具链标签和手动运行，不因系统源码标签发布应用工具链。

- 手动选择 **verify**：匿名下载首版四个附件，核对固定摘要，在只读工程和工具链下编译验收。没有写入权限。
- 手动选择 **build**：用首版源码附件作为已锁定的引导缓存，从指定的公开仓库提交构建候选，断网编译并测试，输出短期 Actions 附件。候选使用占位标签 toolchain-v0.0.0，不作为正式下载地址。
- 发布新版本时使用新的 toolchain-vX.Y.Z 标签。仅标签任务有独立的发布步骤：上传草稿、回读复核、公开且不设为 Latest。发布失败先核对已有草稿和标签，勿重复上传或覆盖。
- 更新上游时一并审核 revisions.env、downloads.sha256、组件与许可清单。若变更依赖集，应先提供对应的已校验引导源码，不能继续使用不匹配的旧输入或静默从网络补包。

### 已验收候选转为开发预发布

`toolchain-v0.x.y` 可在 [candidates](candidates/) 中逐版本登记已经审核的候选，文件名为完整标签加 `.json`。固定本仓库 main 分支成功手动构建的运行 ID、提交、附件 ID 和 ZIP 的 SHA-256。候选必须仍在有效期内；核对源码和二进制后，只更新分发清单的版本化 URL 和校验文件，禁止改二进制或替换源码。仍须通过当前镜像与工程的离线 ARM 验收和草稿回读。候选不可用时中止，不能悄悄换用另一份产物。

无对应登记的标签仍从源码构建。手动 build 始终从源码构建。0.x 工具链为非 Latest 的开发预发布；升级引导缓存时只引用已经发布并回读校验的归档。
