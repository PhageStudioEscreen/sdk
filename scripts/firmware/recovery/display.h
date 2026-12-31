#pragma once
#include <linux/fb.h>
#include <stdint.h>

/* Logical EScreen coordinates. The physical framebuffer is portrait. */
enum { SCREEN_W = 536, SCREEN_H = 240 };
int screen_layout(const struct fb_fix_screeninfo *fix, const struct fb_var_screeninfo *var);
void screen_draw(uint32_t *pixels, unsigned pitch, const char *result);
int screen_show(const char *result);
int screen_preview(const char *result);
