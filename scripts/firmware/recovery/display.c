/* EScreen 1.91: minimal recovery renderer. Does not read the normal rootfs. */
#define _FILE_OFFSET_BITS 64
#include "display.h"
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

struct label {
    int width, height;
    const char *mask;
};
#include "labels.h"

struct canvas {
    uint32_t *p;
    unsigned stride;
};

static inline uint32_t *pixel(struct canvas c, int x, int y) { return &c.p[x * c.stride + SCREEN_H - 1 - y]; }

static uint32_t blend(uint32_t fg, uint32_t bg, unsigned a)
{
    uint32_t result = 0xff000000;
    for (int shift = 0; shift < 24; shift += 8)
        result |= ((((fg >> shift) & 255) * a + ((bg >> shift) & 255) * (255 - a) + 127) / 255) << shift;
    return result;
}

static void text(struct canvas c, const struct label *l, int x, int cy, uint32_t color)
{
    int top = cy - l->height / 2;
    if (x < 0 || top < 0 || x + l->width > SCREEN_W || top + l->height > SCREEN_H)
        return;
    for (int y = 0; y < l->height; ++y) {
        for (int i = 0; i < l->width; ++i) {
            unsigned char pair = l->mask[(y * l->width + i) / 2];
            unsigned alpha = (i & 1 ? pair & 15 : pair >> 4) * 17;
            uint32_t *p = pixel(c, x + i, top + y);
            if (alpha)
                *p = blend(color, *p, alpha);
        }
    }
}

/* Capsule with 2x2 coverage. All coordinates are compile-time layout values. */
static void stroke(struct canvas c, int x1, int y1, int x2, int y2, int radius, uint32_t color)
{
    int dx = x2 - x1, dy = y2 - y1, len = dx * dx + dy * dy;
    int left = (x1 < x2 ? x1 : x2) - radius, right = (x1 > x2 ? x1 : x2) + radius;
    int top = (y1 < y2 ? y1 : y2) - radius, bottom = (y1 > y2 ? y1 : y2) + radius;
    for (int y = top; y <= bottom; ++y)
        for (int x = left; x <= right; ++x) {
            int n = 0;
            for (int sy = -1; sy <= 1; sy += 2)
                for (int sx = -1; sx <= 1; sx += 2) {
                    int u = (x - x1) * 4 + sx, v = (y - y1) * 4 + sy;
                    int t = u * dx + v * dy;
                    int d = u * u + v * v;
                    if (t > 0)
                        d -= t >= 4 * len ? 8 * t - 16 * len : t * t / len;
                    n += d <= radius * radius * 16;
                }
            uint32_t *p = pixel(c, x, y);
            if (n)
                *p = blend(color, *p, n * 255 / 4);
        }
}

static const struct label *reason(const char *s)
{
    if (!strcmp(s, "BAD_START"))
        return &t_BAD_START;
    if (!strcmp(s, "BAD_SIZE"))
        return &t_BAD_SIZE;
    if (!strcmp(s, "BAD_LABEL"))
        return &t_BAD_LABEL;
    if (!strcmp(s, "BAD_GPT_TAIL"))
        return &t_BAD_GPT_TAIL;
    if (!strcmp(s, "NO_EMMC"))
        return &t_NO_EMMC;
    if (!strcmp(s, "MOUNTED_OR_UNKNOWN"))
        return &t_MOUNTED_OR_UNKNOWN;
    if (!strcmp(s, "MOUNT_FAILED"))
        return &t_MOUNT_FAILED;
    return &t_BAD_NAME;
}

void screen_draw(uint32_t *pixels, unsigned pitch, const char *result)
{
    struct canvas c = {pixels, pitch};
    const struct label *step=NULL;
#ifdef ESCREEN_OTA
    if (!strcmp(result,"VERIFY")) step=&t_verify;
    if (!strcmp(result,"BACKUP")) step=&t_backup;
    if (!strcmp(result,"ROOTFS")) step=&t_rootfs;
    if (!strcmp(result,"BOOT")) step=&t_boot;
    if (!strcmp(result,"RESTORE")) step=&t_restore;
    if (!strcmp(result,"ROLLBACK")) step=&t_rollback;
    if (!strcmp(result,"COMPLETE")) step=&t_complete;
    if (!strcmp(result,"RETURN")) step=&t_returned;
    if (!strcmp(result,"STOPPED")) step=&t_stopped;
    if (!strcmp(result,"DIAGNOSTIC")) step=&t_diagnostic;
#endif
    const int checking = step || !strcmp(result, "CHECKING");
    const int legacy = !strcmp(result, "MIGRATION_REQUIRED");
    const int small = !strcmp(result, "PROBE_ONLY_1376");
    const int passed = small || !strcmp(result, "PROBE_ONLY_1536");
    const struct label *title = &t_failed, *description = &t_layout;
    uint32_t accent = 0xff7770;
    if (checking) {
        title = &t_check;
        description = &t_wait;
        accent = 0x65cfff;
#ifdef ESCREEN_OTA
        if (step) {
            title=step;
            description=step==&t_stopped ? &t_loader :
                step==&t_complete || step==&t_returned || step==&t_diagnostic ? &t_restart : &t_patience;
            if (step==&t_stopped) accent=0xff7770;
        }
#endif
    } else if (legacy) {
        title = &t_legacy;
        description = &t_migrate;
        accent = 0xffc664;
    } else if (passed) {
        title = &t_known;
        description = small ? &t_small : &t_large;
        accent = 0x46e5bc;
    } else if (!strcmp(result, "NO_EMMC"))
        description = &t_storage;
    else if (!strcmp(result, "MOUNTED_OR_UNKNOWN"))
        description = &t_mount;
    else if (!strcmp(result, "MOUNT_FAILED"))
        description = &t_system;
    for (int x = 0; x < SCREEN_W; ++x)
        for (int y = 0; y < SCREEN_H; ++y) {
            int d = (x - 71) * (x - 71) + (y - 120) * (y - 120);
            uint32_t color = 0xff09141d;
            if (d <= 42 * 42)
                color = blend(accent, color, 35);
            if (d <= 34 * 34)
                color = blend(accent, color, 25);
            if (x >= 26 && x < 510 && (y == 54 || y == 186))
                color = 0xff243641;
            *pixel(c, x, y) = color;
        }
    for (int i = 0; i < 3; ++i)
        stroke(c, 29 + 6 * i, 32 - 4 * i, 29 + 6 * i, 32, 2, 0x46e5bc);
    text(c, &t_brand, 55, 28, 0xe8f3f8);
    text(c, &t_model, 509 - t_model.width, 28, 0x91a8b6);
    if (passed) {
        stroke(c, 56, 120, 67, 131, 3, accent);
        stroke(c, 67, 131, 87, 109, 3, accent);
    } else if (legacy) {
        stroke(c, 54, 108, 88, 108, 2, accent);
        stroke(c, 54, 108, 54, 128, 2, accent);
        stroke(c, 88, 108, 88, 128, 2, accent);
        stroke(c, 54, 128, 88, 128, 2, accent);
        stroke(c, 71, 128, 71, 134, 2, accent);
        stroke(c, 62, 135, 80, 135, 2, accent);
    } else if (checking) {
        for (int i = 0; i < 3; i++)
            stroke(c, 58 + i * 13, 120, 58 + i * 13, 120, 4, accent);
    } else {
        stroke(c, 71, 105, 71, 123, 3, accent);
        stroke(c, 71, 134, 71, 134, 3, accent);
    }
    text(c, title, 134, 101, 0xffffff);
    text(c, description, 134, 143, 0xb6cbd7);
    stroke(c, 31, 212, 31, 212, 4, accent);
    text(c, step ? &t_updating : checking ? &t_mode : &t_safe, 46, 212, accent);
    if (!checking)
        text(c, &t_exit, 509 - t_exit.width, 212, 0xc6d7e0);
    if (!passed && !legacy && !checking) {
        const struct label *code = reason(result);
        text(c, code, 509 - code->width, 101, accent);
    }
}

int screen_layout(const struct fb_fix_screeninfo *fix, const struct fb_var_screeninfo *v)
{
    return !strncmp(fix->id, "rockchipdrmfb", sizeof(fix->id)) && fix->type == FB_TYPE_PACKED_PIXELS &&
           fix->visual == FB_VISUAL_TRUECOLOR && v->xres == SCREEN_H && v->yres == SCREEN_W && !v->xoffset &&
           !v->yoffset && v->xres_virtual >= SCREEN_H && v->yres_virtual >= SCREEN_W &&
           v->bits_per_pixel == 32 && v->red.offset == 16 && v->green.offset == 8 && v->blue.offset == 0 &&
           v->red.length == 8 && v->green.length == 8 && v->blue.length == 8 && !v->red.msb_right &&
           !v->green.msb_right && !v->blue.msb_right && fix->line_length >= SCREEN_H * 4 &&
           fix->line_length <= 4096 && !(fix->line_length % 4) &&
           fix->smem_len >= fix->line_length * SCREEN_W;
}

int screen_show(const char *result)
{
    int fd = open("/dev/fb0", O_RDWR | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0)
        return 0;
    struct stat st;
    struct fb_fix_screeninfo f;
    struct fb_var_screeninfo v;
    int ok = 0;
    if (!fstat(fd, &st) && S_ISCHR(st.st_mode) && st.st_rdev == makedev(29, 0) &&
        !ioctl(fd, FBIOGET_FSCREENINFO, &f) && !ioctl(fd, FBIOGET_VSCREENINFO, &v) && screen_layout(&f, &v)) {
        size_t bytes = f.line_length * SCREEN_W;
        void *mapped = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        if (mapped != MAP_FAILED) {
            screen_draw(mapped, f.line_length / 4, result);
            /* fbcon is disabled. Commit fbdev explicitly, even when U-Boot left a logo. */
            v.activate = FB_ACTIVATE_NOW;
            ok = !ioctl(fd, FBIOPAN_DISPLAY, &v) && !ioctl(fd, FBIOBLANK, FB_BLANK_UNBLANK);
            munmap(mapped, bytes);
        }
    }
    close(fd);
    return ok;
}

int screen_preview(const char *result)
{
    /* Non-PID1 fixture path only. Include line padding to exercise physical rotation. */
    enum { PITCH = 256 };
    static uint32_t frame[SCREEN_W * PITCH];
    screen_draw(frame, PITCH, result);
    printf("P6\n%d %d\n255\n", SCREEN_W, SCREEN_H);
    for (int y = 0; y < SCREEN_H; ++y)
        for (int x = 0; x < SCREEN_W; ++x) {
            uint32_t p = frame[x * PITCH + 239 - y];
            putchar(p >> 16 & 255);
            putchar(p >> 8 & 255);
            putchar(p & 255);
        }
    return ferror(stdout) ? 1 : 0;
}
