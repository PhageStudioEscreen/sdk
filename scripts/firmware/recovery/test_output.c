/* Compile the real display path with a RAM-only fbdev. No system devices opened. */
#define _FILE_OFFSET_BITS 64
#include "display.h"
#include <assert.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

enum failure { NONE, ABSENT, WRONG_MINOR, NO_INFO, SHORT_BUFFER, NO_MAP, NO_COMMIT, NO_UNBLANK };
static enum failure fault;
static uint32_t memory[240 * 536];
static int opened, mapped_count, committed, unblanked;

static int fake_open(const char *name, int flags)
{
    assert(!strcmp(name, "/dev/fb0") && flags == (O_RDWR | O_CLOEXEC | O_NOFOLLOW));
    if (fault == ABSENT)
        return -1;
    opened++;
    return 23;
}

static int fake_stat(int fd, struct stat *st)
{
    assert(fd == 23);
    st->st_mode = S_IFCHR;
    st->st_rdev = makedev(29, fault == WRONG_MINOR ? 1 : 0);
    return 0;
}

static int fake_ioctl(int fd, unsigned long cmd, unsigned long arg)
{
    assert(fd == 23);
    if (cmd == FBIOGET_FSCREENINFO) {
        if (fault == NO_INFO)
            return -1;
        struct fb_fix_screeninfo *f = (void *)arg;
        *f = (struct fb_fix_screeninfo){.id = "rockchipdrmfb",
                                        .visual = FB_VISUAL_TRUECOLOR,
                                        .line_length = 960,
                                        .smem_len = fault == SHORT_BUFFER ? sizeof(memory) - 1 : 516096};
    } else if (cmd == FBIOGET_VSCREENINFO) {
        struct fb_var_screeninfo *v = (void *)arg;
        *v = (struct fb_var_screeninfo){.xres = 240,
                                        .yres = 536,
                                        .xres_virtual = 240,
                                        .yres_virtual = 536,
                                        .bits_per_pixel = 32,
                                        .red = {16, 8, 0},
                                        .green = {8, 8, 0},
                                        .blue = {0, 8, 0}};
    } else if (cmd == FBIOPAN_DISPLAY) {
        const struct fb_var_screeninfo *v = (void *)arg;
        assert(v->activate == FB_ACTIVATE_NOW && mapped_count == 1 && !committed);
        assert(memory[29 * 240 + 239 - 32] == 0xff46e5bc);
        if (fault == NO_COMMIT)
            return -1;
        committed++;
    } else {
        assert(cmd == FBIOBLANK && arg == FB_BLANK_UNBLANK && committed == 1);
        if (fault == NO_UNBLANK)
            return -1;
        unblanked++;
    }
    return 0;
}

static void *fake_map(void *base, size_t n, int prot, int flags, int fd, off_t off)
{
    assert(!base && n == sizeof(memory) && prot == (PROT_READ | PROT_WRITE));
    assert(flags == MAP_SHARED && fd == 23 && off == 0);
    if (fault == NO_MAP)
        return MAP_FAILED;
    mapped_count++;
    return memory;
}

static int fake_unmap(void *ptr, size_t length)
{
    assert(ptr == memory && length == sizeof(memory));
    mapped_count--;
    return 0;
}

static int fake_close(int fd)
{
    assert(fd == 23 && !mapped_count);
    opened--;
    return 0;
}

#define open fake_open
#define fstat fake_stat
#define mmap fake_map
#define ioctl(fd, command, arg) fake_ioctl(fd, command, (unsigned long)(arg))
#define munmap fake_unmap
#define close fake_close
#include "display.c"

int main(void)
{
    /* Failures followed by recovery also check that every attempt releases resources. */
    for (int i = NO_UNBLANK; i >= NONE; --i) {
        fault = i;
        committed = unblanked = 0;
        memset(memory, 0, sizeof(memory));
        assert(screen_show("MIGRATION_REQUIRED") == (i == NONE));
        assert(!opened && !mapped_count);
        assert(unblanked == (i == NONE));
        if (i != NONE && i < NO_COMMIT)
            assert(!memory[0]);
    }
    return 0;
}
