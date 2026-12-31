/* Host + QEMU unit tests. Deliberately never open /dev/fb0. */
#include "display.h"
#include <assert.h>
#include <string.h>

int main(void)
{
    struct fb_fix_screeninfo f = {
        .id = "rockchipdrmfb", .visual = FB_VISUAL_TRUECOLOR, .line_length = 960, .smem_len = 960 * 536};
    struct fb_var_screeninfo v = {.xres = 240,
                                  .yres = 536,
                                  .xres_virtual = 240,
                                  .yres_virtual = 536,
                                  .bits_per_pixel = 32,
                                  .red = {16, 8, 0},
                                  .green = {8, 8, 0},
                                  .blue = {0, 8, 0}};
    assert(screen_layout(&f, &v));
    f.smem_len--;
    assert(!screen_layout(&f, &v));
    f.smem_len = 1024 * 536;
    f.line_length = 1024;
    assert(screen_layout(&f, &v));
    v.red.offset = 0;
    assert(!screen_layout(&f, &v));
    v.red.offset = 16;
    v.bits_per_pixel = 16;
    assert(!screen_layout(&f, &v));
    v.bits_per_pixel = 32;
    v.xoffset = 1;
    assert(!screen_layout(&f, &v));
    v.xoffset = 0;
    v.yres = 800;
    assert(!screen_layout(&f, &v));
    v.yres = 536;
    f.line_length = 959;
    assert(!screen_layout(&f, &v));
    f.line_length = 960;
    f.id[0] = '?';
    assert(!screen_layout(&f, &v));
    static uint32_t mem[256 * 536 + 2];
    const char *cases[] = {"CHECKING",  "MIGRATION_REQUIRED", "PROBE_ONLY_1376", "PROBE_ONLY_1536",
                           "BAD_START", "BAD_SIZE",           "BAD_LABEL",       "BAD_GPT_TAIL",
                           "NO_EMMC",   "MOUNTED_OR_UNKNOWN", "MOUNT_FAILED",    "UNKNOWN_LAYOUT"};
    for (unsigned i = 0; i < sizeof(cases) / sizeof(*cases); ++i) {
        memset(mem, 0, sizeof(mem));
        screen_draw(mem + 1, 256, cases[i]);
        assert(!mem[0] && !mem[256 * 536 + 1]);
        for (int row = 0; row < 536; row++)
            for (int col = 0; col < 256; col++)
                assert((mem[1 + row * 256 + col] != 0) == (col < 240));
        /* Cyan bar at logical x=29,y=32. The transposed, reflected position must stay dark. */
        assert(mem[1 + 29 * 256 + 207] == 0xff46e5bc);
        assert(mem[1 + 29 * 256 + 32] == 0xff09141d);
    }
}
