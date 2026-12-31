/* EScreen 1.91 recovery bring-up: PID 1 identifies the layout, never opens
 * a block device. Non-PID1 mode only reads a sysfs/proc fixture in cwd. */
#define _FILE_OFFSET_BITS 64
#include "display.h"
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <unistd.h>

#define MMC "sys/block/mmcblk0"
#define SECTORS_PER_MIB 2048ULL
#define PARTS 6
#define MODEL "PhageStudio EScreen 1.91"

typedef unsigned long long sectors;
struct region {
    const char *name;
    unsigned mib;
};
static const struct region legacy[] = {{"uboot", 4}, {"boot", 12}, {"rootfs", 1536}, {"userdata", 0}};
/* Proposed layouts for simulation only. There is no command to install one. */
static const struct region proposed[] = {
    {"uboot", 4}, {"boot", 32}, {"rootfs", 1536}, {"recovery", 128}, {"misc", 12}, {"userdata", 0}
};

static int read_text(const char *path, char *text, size_t length)
{
    FILE *f = fopen(path, "r");
    if (!f) return 0;
    size_t n = fread(text, 1, length, f);
    int ok = !ferror(f) && n && n < length;
    fclose(f);
    if (!ok) return 0;
    if (text[n-1] == '\n' || text[n-1] == 0) --n;
    text[n] = 0;
    return strlen(text) == n;
}

static int number(const char *path, sectors *value)
{
    char data[32], *end;
    if (!read_text(path, data, sizeof(data)) || !isdigit((unsigned char)data[0])) return 0;
    errno = 0;
    *value = strtoull(data, &end, 10);
    return !errno && !*end;
}

static int partition_count(void)
{
    DIR *d = opendir(MMC);
    if (!d) return -1;
    unsigned mask = 0;
    struct dirent *entry;
    while ((entry = readdir(d))) {
        const char *name = entry->d_name;
        if (strncmp(name, "mmcblk0p", 8)) continue;
        if (name[8] < '1' || name[8] > '0' + PARTS || name[9]) {
            mask = 0;
            break;
        }
        mask |= 1u << (name[8] - '1');
    }
    closedir(d);
    return mask == 15 ? 4 : mask == 63 ? 6 : -1;
}

static int unmounted(void)
{
    FILE *f = fopen("proc/self/mountinfo", "r");
    if (!f) return 0;
    char *line = NULL;
    size_t n = 0;
    int seen = 0;
    while (getline(&line, &n, f) > 0) {
        unsigned major, minor;
        /* Conservative: refuse all mounted MMC devices, including other cards. */
        if (sscanf(line, "%*u %*u %u:%u", &major, &minor) != 2 || major == 179) {
            seen = 0;
            break;
        }
        seen = 1;
    }
    int ok = seen && !ferror(f);
    free(line);
    fclose(f);
    return ok;
}

static const char *inspect(void)
{
    char buf[1024], path[128];
    sectors capacity;
    if (!read_text("sys/firmware/devicetree/base/model", buf, sizeof(buf)) || strcmp(buf, MODEL))
        return "WRONG_MODEL";
    if (!read_text(MMC "/device/type", buf, sizeof(buf)) || strcmp(buf, "MMC") ||
        !number(MMC "/size", &capacity) || capacity < 2048 * SECTORS_PER_MIB)
        return "NO_EMMC";
    if (!unmounted()) return "MOUNTED_OR_UNKNOWN";
    int count = partition_count();
    if (count < 0) return "UNKNOWN_LAYOUT";
    const struct region *layout = count == 4 ? legacy : proposed;
    sectors expected = 4 * SECTORS_PER_MIB;
    unsigned root = 0;
    for (int i = 0; i < count; ++i) {
        sectors start, size;
        snprintf(path, sizeof(path), MMC "/mmcblk0p%d/start", i+1);
        if (!number(path, &start) || start != expected || start >= capacity) return "BAD_START";
        snprintf(path, sizeof(path), MMC "/mmcblk0p%d/size", i+1);
        if (!number(path, &size) || !size || size > capacity - start) return "BAD_SIZE";
        snprintf(path, sizeof(path), MMC "/mmcblk0p%d/uevent", i+1);
        if (!read_text(path, buf, sizeof(buf))) return "BAD_LABEL";
        int found = 0;
        for (char *s = strtok(buf, "\n"); s; s = strtok(NULL, "\n")) {
            if (strncmp(s, "PARTNAME=", 9)) continue;
            if (strcmp(s+9, layout[i].name) || found) return "BAD_LABEL";
            found = 1;
        }
        if (!found) return "BAD_LABEL";
        if (i == 2 && count == 6 && size == 1376 * SECTORS_PER_MIB) root = 1376;
        else if (layout[i].mib && size != layout[i].mib * SECTORS_PER_MIB) return "BAD_SIZE";
        expected += size;
    }
    if (capacity - expected != 33) return "BAD_GPT_TAIL";
    if (count == 4) return "MIGRATION_REQUIRED";
    return root ? "PROBE_ONLY_1376" : "PROBE_ONLY_1536";
}

#ifdef ESCREEN_OTA
#include "installer.c"
#endif

int main(int argc, char **argv)
{
    if (getpid() != 1) {
        if (argc == 2 && !strcmp(argv[1], "--preview")) return screen_preview(inspect());
        if (argc != 2 || strcmp(argv[1], "--inspect")) return 2;
        puts(inspect());
        return 0;
    }
    int flags = MS_NOSUID | MS_NODEV | MS_NOEXEC | MS_RDONLY;
    const char *result = "MOUNT_FAILED";
    int visible = 0;
    if (chdir("/") == 0 && mount("proc", "/proc", "proc", flags, NULL) == 0 &&
        mount("sysfs", "/sys", "sysfs", flags, NULL) == 0) {
        int shown = 0;
        for (int i = 0; i < 50; ++i) {
            result = inspect();
            if (!strcmp(result, "WRONG_MODEL")) break;
            if (strcmp(result, "NO_EMMC") && strcmp(result, "UNKNOWN_LAYOUT")) break;
            if (!shown) shown = screen_show("CHECKING");
            usleep(200000);
        }
        /* The DSI encoder can probe after MMC. A missing panel must not change
         * the inspection result. Never drive a different model's framebuffer. */
        if (strcmp(result, "WRONG_MODEL")) {
            for (int i=0; i<40 && !visible; ++i) {
#ifdef ESCREEN_OTA
                visible = screen_show(!strcmp(result, "PROBE_ONLY_1376") ? "CHECKING" : result);
#else
                visible = screen_show(result);
#endif
                if (!visible) usleep(100000);
            }
        }
    }
#ifdef ESCREEN_OTA
    if (!strcmp(result, "PROBE_ONLY_1376")) installer();
#endif
    dprintf(1, "ESCREEN_RECOVERY_PROBE %s; panel=%s; no disk writes, power cycle to exit\n",
            result, visible?"submitted":"unavailable");
    for (;;) pause();
}
