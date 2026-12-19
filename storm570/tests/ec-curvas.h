// SPDX-License-Identifier: GPL-2.0-or-later
/* Exercise the driver's actual sysfs handlers with a memory-only EC and
 * virtual time. This tests register transactions, not fan dynamics. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>

#ifdef NDEBUG
#error "The simulated EC tests require assertions"
#endif

typedef uint8_t u8;
typedef uint16_t u16;
typedef long long s64, ktime_t;
struct device_attribute;
enum fault { NONE, BEFORE, AFTER, DROPPED, READBACK };
struct wmi_device {
	u8 ec[0x1810];
	unsigned int writes, activations;
	bool fail_after_enable, switch_after_bank;
	/* The normal curve test never grants access to the mode pair. */
	bool allow_pair, fail_read, persistent;
	unsigned int transfers, inject_at, hits, activation_at;
	enum fault fault;
	u16 path[4];
	unsigned int steps;
};
struct device { struct wmi_device wmi; };
static struct device dev;
static bool restore_needed;
static s64 now_us;
static int wait_for_sample(s64 ms);

#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define BIT(n) (1u << (n))
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define max(a, b) ((a) > (b) ? (a) : (b))
#define max_t(t, a, b) max((t)(a), (t)(b))
#define to_wmi_device(d) (&(d)->wmi)
#define DEVICE_ATTR_RO(name) __typeof__(&name##_show) name __attribute__((unused)) = name##_show
#define DEVICE_ATTR_WO(name) __typeof__(&name##_store) name __attribute__((unused)) = name##_store
#define DEFINE_MUTEX(name) bool name
#define DECLARE_WAIT_QUEUE_HEAD(name) int name
#define mutex_lock(p) do { assert(!*(p)); *(p) = true; } while (0)
#define mutex_unlock(p) do { assert(*(p)); *(p) = false; } while (0)
#define mutex_trylock(p) (!*(p) && (*(p) = true))
#define wake_up_interruptible(p) ((void)(p))
#define ktime_get() now_us
#define ktime_us_delta(t, start) ((t) - (start))
#define ktime_ms_delta(t, start) (((t) - (start)) / 1000)
#define msleep(ms) (now_us += (ms) * 1000LL)
#define usleep_range(us, upper) (now_us += (us))
#define msecs_to_jiffies(ms) (ms)
#define wait_event_interruptible_timeout(q, cond, ms) ((void)(q), (cond) ? 1 : wait_for_sample(ms))
#define scnprintf snprintf
#define sysfs_streq(a, b) (!strcmp(a, b))
#define str_has_prefix(s, p) (!strncmp(s, p, strlen(p)) ? strlen(p) : 0)
#define kstrtouint(s, base, out) (sscanf(s, "%u", out) == 1 ? 0 : -EINVAL)
/* No formatting of Linux-specific %ph strings in this test. */
static int sysfs_emit(char *buf, const char *fmt, ...) { return 0; }
static int sysfs_emit_at(char *buf, int pos, const char *fmt, ...) { return 0; }
static DEFINE_MUTEX(snapshot_lock);
static DEFINE_MUTEX(test_lock);

static int read_byte(struct wmi_device *w, u16 reg, u8 *out)
{
	assert(reg < sizeof(w->ec));
	if (w->fail_read) {
		w->fail_read = false;
		return -EIO;
	}
	*out = w->ec[reg];
	if (reg == 0x0f5f && w->switch_after_bank)
		w->ec[0x0751] = 0x20;
	return 0;
}

static int ec_transfer(struct wmi_device *w, u16 reg, bool read, u8 val, u8 *out)
{
	assert(!read && !out && test_lock && snapshot_lock);
	bool pair = reg == 0x0751 || reg == 0x0727;
	if (w->allow_pair)
		assert(pair);
	else if (reg >= 0x0f00 && reg <= 0x0f5f)
		assert(!w->ec[0x07c6]); /* Never overwrite a live table. */
	else
		assert(reg == 0x07c5 || reg == 0x07c6 || reg == 0x0741);
	w->transfers++;
	bool inject = w->inject_at && (w->transfers == w->inject_at ||
				       (w->persistent && w->transfers > w->inject_at));
	if (inject) {
		w->hits++;
		if (w->fault == BEFORE)
			return -EIO;
		if (w->fault == DROPPED)
			return 0;
		if (w->fault == READBACK)
			w->fail_read = true;
	}
	if (pair) {
		assert(w->steps < ARRAY_SIZE(w->path));
		w->path[w->steps++] = reg;
	}
	if (reg == 0x0741 && val == 1) {
		assert(w->ec[0x07c6] == 4 && w->ec[0x07c5] == 0xa0);
		w->activation_at = w->transfers;
		w->activations++;
	}
	w->ec[reg] = val;
	w->writes++;
	if (inject && w->fault == AFTER)
		return -EIO;
	if (w->fail_after_enable && reg == 0x07c6 && val == 4)
		return -EIO; /* The write committed despite a transport failure. */
	return 0;
}

#include "../driver/storm570_curves.h"

enum scenario { NORMAL, STOP, HOT, IO_ERROR };
static enum scenario scenario;
static u8 expected[96];

static int wait_for_sample(s64 ms)
{
	assert(curve_phase == ACTIVE && dev.wmi.ec[0x0741] == 1);
	assert(!memcmp(dev.wmi.ec + 0x0f00, expected, sizeof(expected)));
	if (last_session.checks == 1 && scenario == STOP) {
		char id[16];
		int n = snprintf(id, sizeof(id), "%u", last_session.attempt);
		assert(fan_session_stop_store(&dev, NULL, "0", 1) == -ESTALE);
		assert(!stop_requested);
		assert(fan_session_stop_store(&dev, NULL, id, n) == n);
		return 1;
	}
	if (scenario == HOT)
		dev.wmi.ec[0x044f] = 75;
	msleep(ms);
	return 0;
}

static void setup(u8 mode, u8 split, u8 profile, u8 flags)
{
	assert(curve_phase == IDLE && !test_lock && !snapshot_lock && !session_lock);
	dev.wmi = (struct wmi_device){ .ec = {
		[0x0740] = 0x1a, [0x078e] = 0xfc, [0x043e] = 53, [0x044f] = 43,
		[0x0751] = mode, [0x07c5] = split, [0x0741] = profile, [0x0727] = flags,
	}};
}

static char command[192];

static int prepare_command(const char *pair)
{
	if (!pair)
		pair = "0,33,35,40,50,55,60,70,80,90,100,100,100,100,100,100/"
		       "30,32,35,40,50,55,60,70,80,90,100,100,100,100,100,100";
	int n = snprintf(command, sizeof(command), "split-curves-60s=%s\n", pair);
	assert(n > 0 && n < sizeof(command));
	memcpy(expected, gx_base, sizeof(expected));
	expected[0x21] = 66;
	expected[0x50] = 60;
	expected[0x51] = 64;
	return n;
}
