"""Run the SDK's boot-mode and FIT partition selectors on synthetic, read-only media."""

import argparse
from pathlib import Path
import subprocess
import tempfile


def section(path, begin, end):
    source = path.read_text()
    start = source.index(begin)
    return source[start : source.index(end, start)]


def harness(sdk, guarded, config):
    uboot = sdk / "u-boot"
    rk = uboot / "arch/arm/mach-rockchip"
    fit = rk / "fit.c"
    # Pin these assumptions rather than silently testing a different configuration.
    required = {
        "CONFIG_CMD_BOOT_FIT=y",
        "CONFIG_ANDROID_BOOT_IMAGE=y",
        "CONFIG_RKIMG_BOOTLOADER=y",
        "CONFIG_ROCKCHIP_RESOURCE_IMAGE=y",
        "CONFIG_USING_KERNEL_DTB=y",
        "# CONFIG_FIT_SIGNATURE is not set",
        "# CONFIG_ANDROID_AB is not set",
    }
    if not required <= config:
        raise ValueError("Review U-Boot fixture for this SDK configuration")
    # Compile original definitions directly from the local checkout. Only the I/O,
    # absence of an Android header on FIT and register state are supplied by the fixture.
    prelude, main = PRELUDE, MAIN
    if guarded:
        prelude = PRELUDE.split("struct blk_desc {")[0]
        prelude += Path(__file__).with_name("test_boot_guard.c").read_text()
        guard = (rk / "escreen_guard.c").read_text()
        prelude += guard[guard.index("#define SECTORS_MB") :]
        main = ""
    return "\n".join(
        [
            prelude,
            section(uboot / "common/image-android.c", "u32 android_bcb_msg_sector_offset(void)", "\n}")
            + "\n}",
            section(rk / "boot_mode.c", "enum {", "int setup_boot_mode(void)"),
            section(fit, "#define FIT_FDT_MAX_SIZE", "static int fit_is_signed"),
            section(fit, "static void *fit_get_blob", "static int fit_image_fixup_alloc"),
            main,
        ]
    )


PRELUDE = r"""
#include <stdint.h>
#include <stdbool.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <malloc.h>
#include <string.h>
#include <libfdt.h>
typedef uint32_t u32;
#include "include/boot_rkimg.h"
#include "arch/arm/include/asm/arch-rockchip/boot_mode.h"
#define CONFIG_RKIMG_BOOTLOADER 1
#define CONFIG_ANDROID_BOOT_IMAGE 1
#define CONFIG_ROCKCHIP_BOOT_MODE_REG 0
#define ARCH_DMA_MINALIGN 64
#define SZ_4K 4096
#define DIV_ROUND_UP(n,d) (((n)+(d)-1)/(d))
#define __maybe_unused __attribute__((unused))
#define FIT_I printf
#define debug printf
struct blk_desc { unsigned blksz; };
typedef struct { unsigned start, size; } disk_partition_t;
static struct blk_desc mmc = {512};
static unsigned reason;
static int marker_sector, have_misc, have_recovery, readable;
static const char *selection;
static unsigned char header[4096];
static int android_version_init(void) { return -1; } /* FIT, not Android */
static char *env_get(const char *name) { return NULL; }
static unsigned readl(void *addr) { return reason; }
static void writel(unsigned value, void *addr) { reason = value; }
struct blk_desc *rockchip_get_bootdev(void) { return &mmc; }
static int part_get_info_by_name(struct blk_desc *d, const char *name, disk_partition_t *p)
{
    if (!strcmp(name,"misc")) { p->start=64; p->size=24576; return have_misc ? 0 : -1; }
    selection=name;
    p->start=256;
    return strcmp(name,"boot") && (!have_recovery || strcmp(name,"recovery")) ? -1 : 0;
}
static int blk_dread(struct blk_desc *d, int start, int count, void *dst)
{
    size_t n=(size_t)count*d->blksz;
    if (start==256 && n<=sizeof(header)) {
        memcpy(dst,header,n);
        return count;
    }
    if (!readable || count!=DIV_ROUND_UP(sizeof(struct bootloader_message),512)) return 0;
    memset(dst,0,sizeof(struct bootloader_message));
    if (start==64+marker_sector) strcpy(((struct bootloader_message *)dst)->command,"boot-recovery");
    return count;
}
"""

MAIN = r"""
int main(int argc, char **argv)
{
    if(argc!=7 || fread(header,1,sizeof(header),stdin)!=sizeof(header)) return 2;
    reason = !strcmp(argv[1],"warm") ? BOOT_RECOVERY : BOOT_COLD;
    marker_sector=atoi(argv[2]);
    have_misc=atoi(argv[3]);
    have_recovery=atoi(argv[4]);
    readable=atoi(argv[5]);
    disk_partition_t part;
    void *fit=fit_get_blob(&mmc,&part,false);
    const char *actual=fit ? selection : "missing";
    printf("selected=%s\n",actual);
    free(fit);
    return strcmp(actual,argv[6])!=0;
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk", type=Path)
    parser.add_argument("probe", type=Path)
    parser.add_argument(
        "--require-fail-closed",
        action="store_true",
        help="fail if a simulated recovery marker read error falls back to normal boot",
    )
    parser.add_argument("--uboot-config", type=Path, help="The .config of the actual isolated build")
    parser.add_argument("--boot", type=Path, help="Normal boot FIT for the guarded layout tests")
    args = parser.parse_args()
    sdk = args.sdk.resolve()
    config = set((args.uboot_config or sdk / "u-boot/.config").read_text().splitlines())
    guarded = "CONFIG_ESCREEN_BOOT_GUARD=y" in config
    if (sdk / "u-boot/arch/arm/mach-rockchip/escreen_guard.c").exists() and not guarded:
        raise ValueError("Stale U-Boot configuration; supply --uboot-config from the 1.91 build")
    fdt = sdk / "kernel-6.1/scripts/dtc/libfdt"
    with (args.probe / "diagnostic-only.itb").open("rb") as f:
        header = f.read(4096)
    with tempfile.TemporaryDirectory() as folder:
        binary = Path(folder) / "selector"
        subprocess.run(
            [
                "cc",
                "-Wall",
                "-Werror",
                "-std=gnu11",
                "-I",
                sdk / "u-boot",
                "-I",
                fdt,
                "-o",
                binary,
                "-x",
                "c",
                "-",
                fdt / "fdt.c",
                *(
                    [
                        fdt / "fdt_ro.c",
                        fdt / "fdt_wip.c",
                        fdt / "fdt_strerror.c",
                        "-Wno-deprecated-declarations",
                        "-lcrypto",
                    ]
                    if guarded
                    else []
                ),
            ],
            input=harness(sdk, guarded, config).encode(),
            check=True,
        )
        # Fresh process per vector resets the SDK's cached boot mode on each cold boot.
        if guarded:
            normal = args.boot or sdk / "rockdev/boot.img"
            rescue = args.probe / "diagnostic-only.itb"
            if not normal.is_file() or not rescue.is_file():
                raise ValueError("Use regular image files only")
            tests = {
                "boot": ["legacy", "clean", "compact"],
                "recovery": [
                    "warm",
                    "pending",
                    "missing-misc",
                    "unreadable",
                    "first-read-fault",
                    "torn-command",
                    "unreadable-seal",
                    "blank-seals",
                    "torn-first",
                    "torn-second",
                    "bad-root",
                    "bad-kernel",
                    "bad-resource",
                    "bad-fdt",
                    "bad-header",
                    "read-error",
                ],
                "usb": [
                    "legacy-bad-root",
                    "legacy-bad-kernel",
                    "missing-recovery",
                    "corrupt-rescue",
                    "legacy-no-hash",
                    "legacy-bad-extent",
                ],
            }
            for expected, names in tests.items():
                for name in names:
                    result = subprocess.run(
                        [binary, name, normal, rescue, expected], capture_output=True, timeout=5
                    )
                    if result.returncode:
                        raise RuntimeError(f"{name}: {result.stdout!r} {result.stderr!r}")
                    print(name + ": " + result.stdout.decode().splitlines()[-1])
            return
        cases = [
            ("legacy", "cold", -1, 0, 0, 1, "boot"),
            ("no pending update", "cold", -1, 1, 1, 1, "boot"),
            ("warm request", "warm", -1, 1, 1, 1, "recovery"),
            ("lost warm request", "cold", -1, 1, 1, 1, "boot"),
            ("wrong partition label", "cold", 32, 0, 1, 1, "boot"),
            ("wrong marker offset", "cold", 0, 1, 1, 1, "boot"),
            ("persistent request", "cold", 32, 1, 1, 1, "recovery"),
            ("next power cycle", "cold", 32, 1, 1, 1, "recovery"),
            ("missing recovery", "cold", 32, 1, 0, 1, "missing"),
            ("unreadable marker", "cold", 32, 1, 1, 0, "boot"),
        ]
        for name, *params in cases:
            res = subprocess.run(
                [binary, *map(str, params)], input=header, stdout=subprocess.PIPE, check=True, timeout=3
            )
            outcome = res.stdout.decode().splitlines()[-1]
            print(name + ": " + outcome)
            if name == "unreadable marker" and outcome == "selected=boot":
                print("BLOCKED: this bootloader can select the main system after a marker read error")
                if args.require_fail_closed:
                    raise SystemExit(2)


if __name__ == "__main__":
    main()
