# EScreen 1.91 固件维护者手册：私钥备份与正式签发

以下命令在 **SDK 分发仓库或离线工具包根目录** 执行。面向维护者，不需要在用户的 BoardDuet、键盘、Docker 镜像或 GitHub Actions 中放置固件私钥。固件 Ed25519 密钥与应用签名、GitHub 登录、SSH 和工程测试密钥相互独立。这是分发文件和升级授权的签名，不是芯片安全启动或熔丝操作。

## 准备

- 使用可信 Linux 签名机（Ubuntu 22.04、Python 3.10+、系统软件包 `python3-cryptography` 和 OpenSSL 3）。签名时可断网；先核实 UTC 时间。命令不会联网、操作键盘、推送或发布。
- 从可信来源取得并核对本工具和 [escreen-ota.pub](escreen-ota.pub)。当前规范 PEM 文件的 SHA-256 为 `d9e2d253be2bf86b98bfcb4c762a288d519e5122016d1bb84c043bc354ed7ac8`。从独立渠道复核，不能仅凭与工具同来的说明建立信任。程序不接受从候选包导入公钥。
- 私钥放在 Git 之外的私有目录（0700），文件仅本人可读（0400 或 0600），不使用链接。签名工具不会生成或轮换正式密钥。下面的默认位置已存在时不要覆盖。

```bash
umask 077
export KEY="$HOME/.config/escreen/firmware-release/firmware-v1.key"
python3 -IB scripts/firmware/keys.py check --key "$KEY"
```

`check` 仅推导公钥并与已固定的公钥比较，不进行签名。只输出公钥文件摘要。公钥可以从私钥推导，但不能从公钥恢复私钥。

## 首要操作：私钥备份、复核和恢复

使用两份分开保管的离线介质。先确认实际挂载点，避免在未挂载的空目录下把副本留在系统盘。以下用一个挂载点举例：

```bash
MEDIA=/media/your-user/your-offline-volume
BACKUP="$MEDIA/escreen-firmware-v1.p8"
mountpoint -q "$MEDIA" && python3 -IB scripts/firmware/keys.py backup "$BACKUP" --key "$KEY"
```

口令在终端隐藏输入两次，至少 12 个字符，建议使用密码管理器生成的高强度独立口令。不要发到聊天、放在命令行、环境变量、脚本、日志或与介质放在一起。当前工作私钥不会被修改。备份是标准加密 PKCS#8 PEM（OpenSSL scrypt、AES-256-CBC），不含设备数据或登录凭据。写入前后都会解密并核对公钥；目标已存在则拒绝覆盖。同文件系统警告意味着尚未防范磁盘丢失，分区不同也不代表物理介质不同。

安全卸载后重新插入，在另一台可信离线机核对同一份备份。以下操作只在内存中解密，不写出明文私钥：

```bash
python3 -IB scripts/firmware/keys.py verify "$BACKUP"
# 也可独立用 OpenSSL 推导公钥核对摘要；不要省略 -pubout。
openssl pkey -in "$BACKUP" -pubout | sha256sum
```

确需恢复时，在私有目录选择**不存在的文件名**。先复核公钥再原子落盘，失败不覆盖现有文件。新机勿直接重用旧签发序号。

```bash
install -d -m 0700 "$HOME/.config/escreen/firmware-release"
RESTORED="$HOME/.config/escreen/firmware-release/restored.key"
python3 -IB scripts/firmware/keys.py restore "$BACKUP" --key "$RESTORED"
python3 -IB scripts/firmware/keys.py check --key "$RESTORED"
```

私钥备份不含后续签发记录。每次签发后另存最高序号对应的已签名 `channel.json`，包括撤回记录（无需保密，但须防止误用旧副本）。原目录内的 `.last-firmware-channel.json` 是本机签发进度，不属于发布包。丢失全部私钥副本或口令时，不要直接替换公钥；已售设备需要单独的可信迁移流程。

## 正式签发

1. 只读检查从构建机带回的**原始五个文件**：系统包、出厂包、`recovery.img`、`firmware.json`、`SHA256SUMS`。此步不读取私钥，也不表示硬件通过验收。只有输出 `usb_reset_supported: true` 才能申请清空式 USB 首升。

```bash
python3 -IB scripts/firmware/release.py inspect "$COLD"
```

2. 独立确认板型、源码提交、构建来源、四分区首升、六分区连续更新、数据恢复和断电回退。拿到已通过审核的 `firmware.json` SHA-256，填入 `APPROVED`。不要把上一条命令的输出自动当作批准。即使版本号相同，重新编译后摘要变化也须重新审核。
3. 设置 `OUT` 为新的输出目录，`SEQ` 为严格大于历次签发的正整数（小于 2⁵³）。只在此稳定通道历史上**第一次**签发时使用 `--first`，以后去掉它，跨版本、续期和撤回都递增。换机、恢复或本机无记录时改为 `--previous "$LAST_CHANNEL"`，提供最新的已签名通道文件。旧记录即使已过期也能用于序号比对，不能用于授权安装。每个通道仅设一个签发点，离线设备无法发现另一台签名机上的最新序号。

```bash
python3 -IB scripts/firmware/release.py sign "$COLD" "$OUT" \
  --key "$KEY" --approved "$APPROVED" --sequence "$SEQ" --first \
  --days 14 --notes "填写本次更新说明"
```

默认只授权联网更新。需要时在同一条签发命令末尾加上以下选项：

- `--offline`：额外签发脱机安装授权和离线 ZIP。有效期内离线设备可能无法感知撤回。
- `--usb`：额外签发旧四分区设备首次迁移的 USB ZIP 和 `boardduet.json`。**此操作会清空键盘上的用户数据。** USB v2 签名必须包含 `wipe_userdata=true`、出厂 `userdata.img` 的长度和摘要，以及能回读该镜像的 `usb_verify=2` Recovery。不是通用出厂包，不含 Loader 和通用分区表。旧 Recovery 候选不能仅靠重新签名改成 USB v2；必须重新构建。
- 两个选项独立。有效期为 1–31 天。签发中断后先核对本机签发记录和输出；如果序号已保留，不删除记录重试，改用更大序号。

## 验签及发布顺序

将完整输出带回发布机，不要携带私钥。用可信工具包执行：

```bash
python3 -IB scripts/firmware/release.py verify "$OUT"
```

除原五个文件外，签发目录还含两份压缩镜像、`channel.json`、显式选择的可选媒体和 `RELEASE.sha256` 及其 Ed25519 分离签名 `RELEASE.sha256.sig`。验证器先验签，再对照固定的文件名集合、原始包、压缩及解压摘要、配对记录、当前有效期以及各种独立授权。原来的 `SHA256SUMS` 只覆盖冷构建文件。外部审计也可直接核验完整清单的原始字节（不替代版本、有效期及设备检查）：

```bash
PUBLIC="$PWD/scripts/firmware/escreen-ota.pub"
(
  cd "$OUT" &&
  openssl pkeyutl -verify -rawin -pubin -inkey "$PUBLIC" \
    -in RELEASE.sha256 -sigfile RELEASE.sha256.sig &&
  sha256sum --strict --check RELEASE.sha256
)
```

签发不会触发发布。将审核后的配套资产放入 SDK 仓库对应的 `firmware-vX.Y.Z`，不要覆盖历史版本。回下载到空目录，以 `verify` 复核整套文件。确认版本附件可公开下载后，最后才更新 `ota-191-stable` 的 `channel.json` 和适用的 `boardduet.json`。出厂 ZIP 会覆盖用户数据，绝不能作为普通升级包。

## 撤回

用更大的序号和独立新目录生成已签名的空候选，在发布机核对后再更新通道：

```bash
python3 -IB scripts/firmware/release.py withdraw "$WITHDRAWAL" \
  --key "$KEY" --sequence "$NEXT_SEQ" --days 14
python3 -IB scripts/firmware/release.py verify "$WITHDRAWAL"
```

撤回只对联网 OTA 通道生效。若也要停止首次 USB 迁移，另行下架稳定入口的 `boardduet.json`。删除 OTA 文件或返回 404 不等价于签名撤回；已交付的离线授权和 USB 包不能被远程抹除。
