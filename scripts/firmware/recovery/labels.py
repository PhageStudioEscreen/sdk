"""Build-time Chinese text masks. No fonts or UI libraries needed at boot."""
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont

# All messages fit a single 536x240 panel. Reasons are also identifiable on serial.
LABELS = {
    "brand": (17, "EScreen   /   系统恢复"),
    "model": (15, "1.91   ·   eMMC"),
    "updating": (15, "系统更新  ·  请勿断电或拔出连接线"),
    "verify": (25, "正在验证更新文件"),
    "backup": (25, "正在保存原系统"),
    "rootfs": (25, "正在写入并核对系统"),
    "boot": (25, "正在写入并核对启动镜像"),
    "restore": (25, "正在恢复应用和设置"),
    "rollback": (25, "正在恢复上一版系统"),
    "complete": (25, "写入完成，准备试启动"),
    "returned": (25, "未升级，正在返回原系统"),
    "stopped": (25, "更新暂停，需要电脑协助"),
    "loader": (17, "即将进入 USB 救援模式"),
    "diagnostic": (25, "恢复环境已启动"),
    "restart": (17, "正在准备重新启动"),
    "patience": (17, "请保持供电，这可能需要几分钟"),
    "check": (27, "正在检查存储"),
    "wait": (17, "正在识别键盘和系统分区，请稍候"),
    "legacy": (27, "需要电脑协助升级"),
    "migrate": (17, "当前分区仅支持通过 USB 更新系统"),
    "known": (27, "分区检查通过"),
    "large": (17, "已识别 1536 MiB 系统分区，未执行升级"),
    "small": (17, "已识别 1376 MiB 系统分区，未执行升级"),
    "failed": (27, "无法继续检查"),
    "storage": (17, "未识别到内置存储，请重新上电检查"),
    "mount": (17, "存储正在使用或无法核实，请连接电脑检查"),
    "system": (17, "恢复环境启动异常，请连接电脑检查"),
    "layout": (17, "分区信息不匹配，请在电脑上核对固件"),
    "safe": (15, "仅检测，未写入存储"),
    "exit": (15, "重新上电退出"),
    "mode": (15, "设备诊断"),
    "BAD_NAME": (14, "E01"),
    "BAD_START": (14, "E02"),
    "BAD_SIZE": (14, "E03"),
    "BAD_LABEL": (14, "E04"),
    "BAD_GPT_TAIL": (14, "E05"),
    "NO_EMMC": (14, "E06"),
    "MOUNTED_OR_UNKNOWN": (14, "E07"),
    "MOUNT_FAILED": (14, "E08"),
}


def generate(dest):
    path = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc")
    if not path.is_file():
        raise SystemExit("Install fonts-noto-cjk-extra and python3-pil to build the recovery display")
    with dest.open("w", encoding="ascii") as out:
        for name, (size, text) in LABELS.items():
            font = ImageFont.truetype(str(path), size, index=2)
            x, y, right, bottom = font.getbbox(text)
            width = (right - x + 1) & ~1
            if width > 384:
                raise ValueError(f"Recovery label too wide: {name}")
            mask = Image.new("L", (width, bottom - y))
            ImageDraw.Draw(mask).text((-x, -y), text, fill=255, font=font)
            pixels = mask.tobytes()
            packed = bytes((a & 240) | (b >> 4) for a, b in zip(pixels[::2], pixels[1::2]))
            print(f"static const struct label t_{name} = {{{width},{mask.height},", file=out)
            for offset in range(0, len(packed), 32):
                print('"' + "".join(f"\\x{v:02x}" for v in packed[offset:offset+32]) + '"', file=out)
            print("};", file=out)


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
