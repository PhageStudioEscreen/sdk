/* In-memory eMMC for the 1.91 U-Boot guard. No write or device access. */
#include <openssl/sha.h>
#include <assert.h>
typedef unsigned char u8;
#define CONFIG_ESCREEN_BOOT_GUARD 1
#define SHA256_SUM_LEN SHA256_DIGEST_LENGTH
typedef SHA256_CTX sha256_context;
#define sha256_starts SHA256_Init
#define sha256_update SHA256_Update
#define sha256_finish(c, d) SHA256_Final(d, c)
#define MIB 2048U
struct blk_desc {
    unsigned blksz;
};
typedef struct {
    unsigned start, size;
} disk_partition_t;
static struct blk_desc mmc = {512};
static unsigned reason;
static int android_version_init(void) { return -1; }
static char *env_get(const char *name) { return NULL; }
static unsigned readl(void *addr) { return reason; }
static void writel(unsigned value, void *addr) { reason = value; }
struct blk_desc *rockchip_get_bootdev(void) { return &mmc; }

static unsigned char *normal, *rescue, seal[512];
static size_t normal_len, rescue_len;
static const char *scenario;
static unsigned root, root_mb;
static bool legacy;
#define CASE(name) (!strcmp(scenario, name))

static int part_get_info_by_name(struct blk_desc *dev, const char *label, disk_partition_t *p)
{
    if (!strcmp(label, "boot")) {
        p->start = 8 * MIB;
        p->size = (legacy ? 12 : 32) * MIB;
    } else if (!strcmp(label, "rootfs")) {
        p->start = root;
        p->size = root_mb * MIB;
    } else if (!strcmp(label, "userdata")) {
        p->start = (legacy ? 1556 : 180 + root_mb) * MIB;
        p->size = 2048 * MIB;
    } else if (!legacy && !strcmp(label, "recovery") && !CASE("missing-recovery")) {
        p->start = root + root_mb * MIB;
        p->size = 128 * MIB;
    } else if (!legacy && !strcmp(label, "misc") && !CASE("missing-misc")) {
        p->start = root + (root_mb + 128) * MIB;
        p->size = 12 * MIB;
    } else
        return -1;
    return 1;
}

static int blk_dread(struct blk_desc *dev, unsigned start, unsigned count, void *dst)
{
    size_t n = count * 512;
    unsigned recovery = root + root_mb * MIB;
    unsigned misc = recovery + 128 * MIB;
    if (start >= misc) {
        unsigned off = start - misc;
        if (off == 32) {
            if (CASE("unreadable") || (CASE("first-read-fault") && count > 1))
                return 0;
            memset(dst, 0, n);
            if (CASE("pending") || CASE("corrupt-rescue"))
                strcpy(dst, "boot-recovery");
            if (CASE("torn-command"))
                memset(dst, 'x', 32);
            return count;
        }
        if ((off == MIB || off == 2 * MIB) && n == 512) {
            if (CASE("unreadable-seal"))
                return 0;
            memcpy(dst, seal, n);
            if (CASE("blank-seals"))
                memset(dst, 0, n);
            if ((CASE("torn-first") && off == MIB) || (CASE("torn-second") && off == 2 * MIB))
                ((u8 *)dst)[27] ^= 1;
            return count;
        }
        return 0;
    }
    if (start == root + 2 && count == 1) {
        memset(dst, 0, n);
        if (!CASE("bad-root") && !CASE("legacy-bad-root")) {
            ((u8 *)dst)[56] = 0x53;
            ((u8 *)dst)[57] = 0xef;
        }
        return 1;
    }
    bool rec = start >= recovery;
    size_t pos = (start - (rec ? recovery : 8 * MIB)) * 512UL;
    if (pos + n > (rec ? rescue_len : normal_len))
        return 0;
    if (!rec && CASE("read-error") && pos > 4096)
        return 0;
    memcpy(dst, (rec ? rescue : normal) + pos, n);
    return count;
}

static unsigned char *load(const char *file, size_t *size)
{
    FILE *f = fopen(file, "rb");
    assert(f && !fseek(f, 0, SEEK_END));
    *size = ftell(f);
    assert(*size > 4096 && *size <= 128U * 1024 * 1024 && !fseek(f, 0, SEEK_SET));
    unsigned char *data = malloc(*size);
    assert(data && fread(data, 1, *size, f) == *size && !fdt_check_header(data));
    fclose(f);
    return data;
}

static void damage(unsigned char *data, size_t length, const char *node)
{
    int len;
    int id = fdt_path_offset(data, node);
    const fdt32_t *pos = fdt_getprop(data, id, "data-position", &len);
    assert(pos && len == 4 && fdt32_to_cpu(*pos) < length);
    data[fdt32_to_cpu(*pos)] ^= 1;
}

static void *fit_get_blob(struct blk_desc *, disk_partition_t *, bool);
int main(int argc, char **argv)
{
    assert(argc == 5);
    scenario = argv[1];
    legacy = !strncmp(scenario, "legacy", 6);
    root = (legacy ? 20 : 40) * MIB;
    root_mb = CASE("compact") ? 1376 : 1536;
    reason = CASE("warm") ? BOOT_RECOVERY : BOOT_COLD;
    normal = load(argv[2], &normal_len);
    rescue = load(argv[3], &rescue_len);
    memcpy(seal, "PGSOK001", 8);
    SHA256(normal, fdt_totalsize(normal), seal + 8);
    if (CASE("bad-kernel") || CASE("legacy-bad-kernel"))
        damage(normal, normal_len, "/images/kernel");
    if (CASE("bad-resource"))
        damage(normal, normal_len, "/images/resource");
    if (CASE("bad-fdt"))
        damage(normal, normal_len, "/images/fdt");
    if (CASE("corrupt-rescue"))
        damage(rescue, rescue_len, "/images/ramdisk");
    if (CASE("bad-header"))
        normal[0] ^= 1;
    if (CASE("legacy-no-hash") || CASE("legacy-bad-extent")) {
        int id = fdt_path_offset(normal, "/images/kernel");
        if (CASE("legacy-no-hash"))
            assert(!fdt_nop_node(normal, fdt_path_offset(normal, "/images/kernel/hash")));
        else
            assert(!fdt_setprop_inplace_u32(normal, id, "data-size", 0xffffffffU));
    }
    disk_partition_t selected;
    for (int early = 1; early >= 0; --early) {
        void *fit = fit_get_blob(&mmc, &selected, early);
        const char *actual = !fit ? "usb" : selected.start == 8 * MIB ? "boot" : "recovery";
        free(fit);
        printf("selected=%s\n", actual);
        if (strcmp(actual, argv[4]))
            return 1;
    }
    free(normal);
    free(rescue);
    return 0;
}
