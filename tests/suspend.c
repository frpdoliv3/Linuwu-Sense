// SPDX-License-Identifier: GPL-2.0-or-later
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

typedef uint32_t u32;
#define ACER_CAP_MAILLED 1
#define ACER_CAP_BRIGHTNESS 2
#define ACPI_FAILURE(status) ((status) != 0)
#define ACPI_SUCCESS(status) ((status) == 0)
enum led_brightness { LED_OFF, LED_ON };
struct led_classdev {
    const char *name;
    int max_brightness;
    int (*brightness_set_blocking)(struct led_classdev *, enum led_brightness);
};
#define BACKLIGHT_PLATFORM 1
#define BACKLIGHT_POWER_ON 0
#define IS_ERR(p) false
#define PTR_ERR(p) (-EINVAL)
#define pr_err(...) ((void)0)
#define acer_wmi_accel_dev NULL
#define acer_gsensor_init() ((void)0)
#define has_cap(cap) (caps & (cap))
struct device;
struct backlight_properties { int brightness, power, type, max_brightness; };
struct backlight_device { struct backlight_properties props; };
struct backlight_ops {
    int (*get_brightness)(struct backlight_device *);
    int (*update_status)(struct backlight_device *);
};
static int max_brightness = 15, caps, failed_reads, failed_writes;
static int readings[3], written[3];
static struct backlight_device display;
#define backlight_get_brightness(bd) ((bd)->props.brightness)
#define backlight_device_register(name, dev, data, ops, properties) \
    (display.props = *(properties), &display)

static int get_u32(u32 *out, int cap)
{
    if (failed_reads & cap)
        return 1;
    *out = readings[cap];
    return 0;
}

static int set_u32(u32 value, int cap)
{
    written[cap] = value;
    return failed_writes & cap;
}

#include "callbacks.h"

int main(void)
{
    for (caps = 1; caps <= 3; caps++) {
        for (failed_reads = 0; failed_reads <= 3; failed_reads++) {
            for (int enabled = 0; enabled <= 1; enabled++) {
                readings[1] = enabled;
                readings[2] = enabled * 9;
                written[1] = written[2] = -1;
                assert(!acer_suspend(NULL));
                assert(written[1] == (caps & ~failed_reads & 1 ? LED_OFF : -1));
                written[1] = -1;
                assert(!acer_resume(NULL));
                for (int cap = 1; cap <= 2; cap++)
                    assert(written[cap] == (caps & ~failed_reads & cap ? readings[cap] : -1));
            }
        }
    }
    failed_reads = ACER_CAP_BRIGHTNESS;
    written[2] = -1;
    assert(!acer_backlight_init(NULL));
    assert(written[2] == -1);
    assert(acer_bl_ops.get_brightness(&display) == -EIO);
    failed_reads = 0;
    assert(!acer_backlight_init(NULL));
    assert(display.props.brightness == 9);
    assert(acer_bl_ops.get_brightness(&display) == 9);
    failed_writes = ACER_CAP_BRIGHTNESS;
    assert(acer_bl_ops.update_status(&display) == -EIO);

    assert(mail_led.max_brightness == 1);
    assert(!mail_led.brightness_set_blocking(&mail_led, LED_OFF));
    assert(written[ACER_CAP_MAILLED] == 0);
    assert(!mail_led.brightness_set_blocking(&mail_led, mail_led.max_brightness));
    assert(written[ACER_CAP_MAILLED] == 1);
    failed_writes = ACER_CAP_MAILLED;
    assert(mail_led.brightness_set_blocking(&mail_led, LED_OFF) == -EIO);
    return 0;
}
