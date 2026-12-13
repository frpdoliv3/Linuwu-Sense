// SPDX-License-Identifier: GPL-2.0-or-later
/* Return a scripted reply for one WMI call and success for the other. */
#include <errno.h>
#include <stdint.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef int acpi_status;
#define __packed __attribute__((packed))
#define __init
#define AE_OK 0
#define AE_ERROR 1
#define ACPI_SUCCESS(status) ((status) == AE_OK)
#define ACPI_FAILURE(status) ((status) != AE_OK)
#define ACPI_ALLOCATE_BUFFER ((size_t)-1)
#define ACPI_TYPE_BUFFER 3
#define WMID_GUID3 "WMID3"
#define ACER_CAP_SET_FUNCTION_MODE 1
#define wmi_has_guid(guid) 1
#define kfree(obj) ((void)0)
#define pr_warn(...) (++warning_count)
#define pr_err(...) ((void)0)
#define pr_info(...) ((void)0)

struct acpi_buffer { size_t length; void *pointer; };
union acpi_object {
    int type;
    struct { int type; size_t length; u8 *pointer; } buffer;
};
static struct { int capability; } device = { ACER_CAP_SET_FUNCTION_MODE }, *interface = &device;
static u16 commun_func_bitmap = 1;
static u8 commun_fn_key_number;
static int warning_count, scripted_call;
static union acpi_object scripted;

void reply(int call, int type, u8 *data, size_t length)
{
    warning_count = 0;
    scripted_call = call;
    scripted.buffer.type = type;
    scripted.buffer.pointer = data;
    scripted.buffer.length = length;
}

static acpi_status wmi_evaluate_method(const char *guid, int instance, u32 method,
                                       struct acpi_buffer *input, struct acpi_buffer *output)
{
    static u8 zeros[8];
    static union acpi_object success;

    if (--scripted_call == 0) {
        if (scripted.type < 0)
            return AE_ERROR;
        output->pointer = scripted.type ? &scripted : NULL;
    } else {
        success.buffer.type = ACPI_TYPE_BUFFER;
        success.buffer.length = method == 2 ? 8 : 4;
        success.buffer.pointer = zeros;
        output->pointer = &success;
    }
    return AE_OK;
}

#include "wmid3_callbacks.h"

int warnings(void)
{
    return warning_count;
}

int write_radio(void)
{
    return wmid3_set_device_status(1, 1);
}
