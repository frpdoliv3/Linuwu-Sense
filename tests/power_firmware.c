// SPDX-License-Identifier: GPL-2.0-or-later
/* Single-threaded userspace harness for the driver's power callbacks. */
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int acpi_status;
struct device;
struct device_attribute;
static int power_state_lock, fan_lock, notifications;
static struct device *platform_profile_device = (struct device *)&notifications;
#define IS_ERR_OR_NULL(p) (!(p))
#define mutex_lock(lock) (++*(lock))
#define mutex_unlock(lock) (--*(lock))
static void unlock_guard(int **lock) { mutex_unlock(*lock); }
#define guard(type) int *held __attribute__((cleanup(unlock_guard))) = lock_guard
static int *lock_guard(int *lock) { mutex_lock(lock); return lock; }

static void platform_profile_notify(struct device *device)
{
    if (power_state_lock || !device)
        abort();
    notifications++;
}

int take_notifications(void)
{
    int count = notifications;
    notifications = 0;
    return count;
}
#define pr_warn(...) ((void)0)
#define pr_err(...) ((void)0)
#define pr_info(...) ((void)0)
#define sysfs_emit sprintf
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define BIT(n) (1U << (n))
#define AE_OK 0
#define AE_BAD_PARAMETER 1
#define ACPI_SUCCESS(status) ((status) == AE_OK)
#define ACPI_FAILURE(status) ((status) != AE_OK)
#define GENMASK_ULL(h,l) (((1ULL << ((h) + 1)) - 1) & (~0ULL << (l)))
#define FIELD_PREP(m,x) (((u64)(x) << __builtin_ctzll(m)) & (m))
#define FIELD_GET(m,x) (((x) & (m)) >> __builtin_ctzll(m))
#include "power_commands.h"

static int kstrtoint(const char *s, int base, int *out)
{
    char *end;
    *out = strtol(s, &end, base);
    return end == s || *end ? -EINVAL : 0;
}

enum platform_profile_option {
    PLATFORM_PROFILE_LOW_POWER, PLATFORM_PROFILE_QUIET, PLATFORM_PROFILE_BALANCED,
    PLATFORM_PROFILE_BALANCED_PERFORMANCE, PLATFORM_PROFILE_PERFORMANCE,
};
static struct {
    bool predator_v4, nitro_sense, nitro_v4, ec_mmio_profile;
} model = { .predator_v4 = true }, *quirks = &model;
static bool cycle_gaming_thermal_profile = true;
static int anv15_ec_last_non_turbo_profile = PLATFORM_PROFILE_BALANCED;
static int last_non_turbo_profile = 1, acer_predator_v4_max_perf = 5;
static u8 supported_profile_mask = BIT(0) | BIT(1) | BIT(4) | BIT(5) | BIT(6);
#define anv15_ec_profile_get(p) (-ENODEV)
#define anv15_ec_profile_get_locked(p) (-ENODEV)
#define anv15_ec_profile_set(p) (-ENODEV)
#define anv15_ec_profile_set_locked(p) (-ENODEV)

static int on_ac, profile, reads, writes, fan_commands;
static int fail_read, fail_write, fail_fan;

static int acer_is_on_ac_power(void)
{
    return on_ac;
}

static int WMID_gaming_get_misc_setting(int setting, u8 *value)
{
    if (++reads == fail_read)
        return -EIO;
    *value = profile;
    return 0;
}

/* Each command is one method byte followed by the eight input bytes. */
static u8 commands[9 * 16];
static int command_bytes;

void clear_commands(void)
{
    command_bytes = 0;
}

int copy_commands(char *buf)
{
    memcpy(buf, commands, command_bytes);
    return command_bytes;
}

static acpi_status WMI_gaming_execute_u64(u32 method, u64 value, u64 *out)
{
    if (command_bytes + 9 <= sizeof(commands)) {
        commands[command_bytes++] = method;
        for (int i = 0; i < 8; i++)
            commands[command_bytes++] = value >> (8 * i);
    }
    if (method == ACER_WMID_SET_GAMING_MISC_SETTING_METHODID) {
        if (++writes == fail_write)
            return -EIO;
        profile = FIELD_GET(ACER_GAMING_MISC_SETTING_VALUE_MASK, value);
        *out = 0;
        return AE_OK;
    }
    return ++fan_commands == fail_fan ? -EIO : AE_OK;
}

static acpi_status acer_set_fan_speed(int cpu, int gpu);
#include "power_callbacks.h"

int set_supported_profiles(int mask)
{
    int previous = supported_profile_mask;
    supported_profile_mask = mask;
    return previous;
}

int store(const char *settings)
{
    return power_profiles_store(NULL, NULL, settings, strlen(settings));
}

void inject_failures(int bad_write, int bad_fan)
{
    writes = fan_commands = 0;
    fail_write = bad_write;
    fail_fan = bad_fan;
}

int start(int plugged_in, const char *settings)
{
    on_ac = plugged_in;
    init_power_states();
    return store(settings);
}

void set_supply(int plugged_in)
{
    on_ac = plugged_in;
}

int transition(int plugged_in, int bad_read, int bad_write, int bad_fan)
{
    on_ac = plugged_in;
    reads = writes = fan_commands = 0;
    fail_read = bad_read;
    fail_write = bad_write;
    fail_fan = bad_fan;
    acer_power_changed(on_ac);
    fail_read = fail_write = fail_fan = 0;
    return reads;
}

int active(char *fans)
{
    predator_fan_speed_show(NULL, NULL, fans);
    return profile;
}

int firmware_change(int id)
{
    return WMID_gaming_set_misc_setting(ACER_WMID_MISC_SETTING_PLATFORM_PROFILE, id);
}

int show(char *buf)
{
    return power_profiles_show(NULL, NULL, buf);
}

int set_fans(const char *fans)
{
    return predator_fan_speed_store(NULL, NULL, fans, strlen(fans));
}

int set_profile(int id)
{
    return acer_predator_v4_platform_profile_set(NULL, acer_profile_option(id));
}

int set_profile_without_readback(int id)
{
    reads = 0;
    fail_read = 1;
    int status = set_profile(id);
    fail_read = 0;
    return status ? status : reads;
}

void set_cycling(int enabled)
{
    cycle_gaming_thermal_profile = enabled;
}

int hotkey(void)
{
    return acer_thermal_profile_change();
}
