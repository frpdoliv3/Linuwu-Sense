// SPDX-License-Identifier: GPL-2.0-or-later
#include <assert.h>
#include <pthread.h>
#include <semaphore.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef int acpi_status;
#define __packed __attribute__((packed))
#define BIT(n) (1U << (n))
#define ACPI_TYPE_BUFFER 3
#define ACPI_SUCCESS(s) ((s) == 0)
#define ACPI_FAILURE(s) ((s) != 0)
#define pr_info(...) ((void)0)
#define pr_warn(...) ((void)0)
#define pr_err(...) ((void)0)

union acpi_object {
    int type;
    struct { int type; size_t length; void *pointer; } buffer;
};
struct platform_device;
static bool platform_profile_support, ec_raw_mode, rfkill_inited = true;
static int acer_wmi_input_dev = 1, syncs, tablet;
static u8 dock = 1;
static unsigned radios, capabilities;
static bool wireless_rfkill, bluetooth_rfkill, threeg_rfkill;
static struct { int wireless; } device, *quirks = &device;
static bool pause_event, freed;
static sem_t entered, resume_event, waiting;

#define has_cap(c) (capabilities & (c))
#define input_report_switch(dev, code, state) (tablet = (state))
#define input_sync(dev) (++syncs)
static void acer_gsensor_event(void)
{
    if (pause_event) {
        sem_post(&entered);
        sem_wait(&resume_event);
    }
}
#define acer_led_exit() ((void)0)
#define acer_backlight_exit() ((void)0)
#define acer_rfkill_exit() (freed = true)
#define rfkill_set_sw_state(radio, state) (radio = (state))
#define rfkill_set_hw_state(radio, state) (radio = (state))
enum { KEY_WLAN, KEY_BLUETOOTH, KEY_TOUCHPAD_TOGGLE, KEY_TOUCHPAD_ON, KEY_TOUCHPAD_OFF };
static const struct key_entry { int keycode; } wlan = { KEY_WLAN };
#define sparse_keymap_entry_from_scancode(dev, key) (&wlan)
#define sparse_keymap_report_event(dev, code, value, release) ((void)(code))
#define WMID_GUID3 "WMID3"

static int get_u32(u32 *state, u32 cap)
{
    assert(!freed);
    *state = radios & cap;
    return 0;
}

static int acer_wmi_buffer(const char *guid, u32 method, void *input, size_t size,
                           u8 *output, size_t length)
{
    assert(!freed && length == 8);
    memset(output, 0, length);
    output[3] = 5;
    output[4] = dock;
    return 0;
}

/* Signal the test when removal actually tries to lock against a callback. */
static pthread_mutex_t *acquire(pthread_mutex_t *lock)
{
    if (pthread_mutex_trylock(lock)) {
        sem_post(&waiting);
        pthread_mutex_lock(lock);
    }
    return lock;
}

static void release(pthread_mutex_t **lock)
{
    pthread_mutex_unlock(*lock);
}

#define DEFINE_MUTEX(name) pthread_mutex_t name = PTHREAD_MUTEX_INITIALIZER
#define guard(type) pthread_mutex_t *held __attribute__((cleanup(release))) = acquire
#include "callbacks.h"

static void *dock_event(void *data)
{
    struct event_return_value event = {
        .function = WMID_ACCEL_OR_KBD_DOCK_EVENT, .kbd_dock_state = dock,
    };
    union acpi_object obj = { .buffer = { ACPI_TYPE_BUFFER, sizeof(event), &event } };

    acer_wmi_notify(&obj, NULL);
    return NULL;
}

static void *remove_devices(void *data)
{
    acer_platform_remove(NULL);
    return NULL;
}

int main(void)
{
    pthread_t callback, removal;
    struct event_return_value event = { .function = WMID_HOTKEY_EVENT };
    union acpi_object obj = { .buffer = { ACPI_TYPE_BUFFER, sizeof(event), &event } };

    capabilities = ACER_CAP_WIRELESS | ACER_CAP_BLUETOOTH | ACER_CAP_THREEG;
    radios = capabilities;
    capabilities |= ACER_CAP_KBD_DOCK;
    acer_rfkill_refresh();
    acer_kbd_dock_refresh();
    assert(!wireless_rfkill && !bluetooth_rfkill && !threeg_rfkill && !tablet);

    /* Initial reads are stale by the time the profile setup finishes. */
    radios = 0;
    dock = 4;
    acer_wmi_notify(&obj, NULL);
    dock_event(NULL);
    assert(!wireless_rfkill && !tablet && !syncs);
    acer_enable_events(true);
    assert(wireless_rfkill && bluetooth_rfkill && threeg_rfkill && tablet && syncs == 1);

    sem_init(&entered, 0, 0);
    sem_init(&resume_event, 0, 0);
    sem_init(&waiting, 0, 0);
    pause_event = true;
    dock = 1;
    pthread_create(&callback, NULL, dock_event, NULL);
    sem_wait(&entered);
    pthread_create(&removal, NULL, remove_devices, NULL);
    sem_wait(&waiting);
    assert(!freed);
    sem_post(&resume_event);
    pthread_join(callback, NULL);
    pthread_join(removal, NULL);
    assert(freed && !tablet && syncs == 2);
    pause_event = false;
    dock = 4;
    dock_event(NULL);
    assert(!tablet && syncs == 2);
    freed = false;
    radios = ACER_CAP_WIRELESS;
    acer_enable_events(true);
    assert(tablet && syncs == 3 && !wireless_rfkill && bluetooth_rfkill && threeg_rfkill);
    return 0;
}
