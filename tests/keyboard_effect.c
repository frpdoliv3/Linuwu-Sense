// SPDX-License-Identifier: GPL-2.0-or-later
/* Compare the complete method 20 request, including model-specific flags. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint64_t u64;
typedef int acpi_status;
typedef size_t acpi_size;
struct device;
struct device_attribute;
struct acpi_buffer { size_t length; void *pointer; };
#define __packed __attribute__((packed))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define guard(type) (void)
static int kb_lock;
#define ACPI_ALLOCATE_BUFFER ((size_t)-1)
#define AE_OK 0
#define AE_ERROR 1
#define AE_SUPPORT 2
#define ACPI_FAILURE(status) ((status) != AE_OK)
#define acer_decode_wmi_result(obj, resp) AE_ERROR
#define kfree(obj) ((void)0)
#define pr_err(...) ((void)0)
#define acer_hid_map_mode(mode) (mode)
#define acer_hid_set_kb_feature(...) (++hid_calls)
static int hid_calls, wmi_calls;
static u8 request[16];
static struct { bool nitro_hid_kb, an515_58_rgb_fix; } model, *quirks = &model;

static int kstrtoint(const char *token, int base, int *out)
{
    char *end;
    *out = strtol(token, &end, base);
    return end == token || *end ? -EINVAL : 0;
}

static int wmi_evaluate_method(const char *guid, int instance, int method,
                               struct acpi_buffer *in, struct acpi_buffer *out)
{
    assert(!strcmp(guid, "7A4DDFE7-5B5D-40B4-8595-4408E0CC7F56"));
    assert(instance == 0 && method == 20 && in->length == sizeof(request));
    memcpy(request, in->pointer, sizeof(request));
    wmi_calls++;
    return AE_OK;
}

#include "keyboard_callbacks.h"

int main(void)
{
    char input[32];
    for (int quirk = 0; quirk < 2; quirk++) {
        model.an515_58_rgb_fix = quirk;
        for (int mode = 0; mode <= 7; mode++) {
            int n = snprintf(input, sizeof(input), "%d,7,50,1,130,0,255", mode);
            u8 expected[16] = {mode, 7, 50, quirk && mode == 3 ? 8 : 0,
                               1, 130, 0, 255, quirk ? 0 : 3, 1};
            assert(restore_four_zone_mode_store(NULL, NULL, input, n) == n);
            assert(!memcmp(expected, request, sizeof(expected)));
            assert(four_zoned_rgb_kb_store(NULL, NULL, input, n) == n);
            /* Upstream interactive defaults for modes 0 through 7. */
            const u8 speed[] = {0, quirk ? 7 : 0, 7, 7, 7, 7, 7, 7};
            const u8 direction[] = {0, 0, 0, 1, 1, 0, 0, 0};
            expected[1] = speed[mode];
            expected[4] = direction[mode];
            if (mode == 2 || mode == 3)
                memset(&expected[5], 0, 3);
            assert(!memcmp(expected, request, sizeof(expected)));
        }
    }
    const char *invalid[] = {"8,7,50,1,130,0,255", "3,7,50,0,130,0,255",
                             "0,7,50,1,256,0,255", "0,7,50,1,130,0,255,1"};
    for (int i = 0; i < ARRAY_SIZE(invalid); i++)
        assert(restore_four_zone_mode_store(NULL, NULL, invalid[i], strlen(invalid[i])) == -EINVAL);
    model.nitro_hid_kb = true;
    const char *neon = "2,7,50,1,130,0,255";
    assert(restore_four_zone_mode_store(NULL, NULL, neon, strlen(neon)) > 0);
    assert(cached_effect.gmOutput[5] == 0 && cached_effect.gmOutput[7] == 0);
    assert(hid_calls == 1 && wmi_calls == 32);
    return 0;
}
