/* Exercise the actual V41 transaction with a memory-backed EC, including
 * a write that commits before its transport reports an error. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define BIT(n) (1u << (n))
#define WRITE_ONCE(var, val) ((var) = (val))
enum { IDLE, STAGING } curve_phase;
static const u8 gx_base[96];
struct wmi_device {
	u8 ec[0x1000];
	unsigned int writes;
	bool split_follows, ambiguous;
};

static void msleep(unsigned int ms) { assert(ms == 500); }

static int curve_read(struct wmi_device *dev, u16 addr, int expected, u8 *value)
{
	assert(addr < ARRAY_SIZE(dev->ec));
	*value = dev->ec[addr];
	return 0;
}

static int record_failure(const char *name, u16 addr, int expected, int seen, int error)
{
	return error;
}

static int checked_write(struct wmi_device *dev, u16 addr, u8 value)
{
	assert(addr == 0x0727 && (value == 0xc0 || value == 0x80));
	assert((dev->ec[addr] ^ value) == BIT(6));
	dev->ec[addr] = value;
	dev->writes++;
	if (dev->split_follows)
		dev->ec[0x07c5] = value == 0xc0 ? 0x20 : 0x60;
	return (dev->ambiguous && value == 0xc0) ? -EIO : 0;
}

#include "../driver/storm570_custom.h"

static void reset(struct wmi_device *dev)
{
	memset(dev, 0, sizeof(*dev));
	memset(&custom_trial, 0, sizeof(custom_trial));
	curve_phase = IDLE;
	for (unsigned int i = 0; i < ARRAY_SIZE(custom_regs); i++)
		dev->ec[custom_regs[i]] = custom_base[i];
	dev->ec[0x0740] = 0x1a;
	dev->ec[0x078e] = 0xfc;
	dev->ec[0x043e] = 50;
	dev->ec[0x044f] = 45;
}

int main(void)
{
	struct wmi_device dev;
	const u16 guards[] = { 0x0740, 0x078e, 0x0751, 0x07c5, 0x07c6, 0x0741, 0x0727, 0x0f5f };

	for (unsigned int i = 0; i < ARRAY_SIZE(guards); i++) {
		reset(&dev);
		dev.ec[guards[i]] ^= 1;
		assert(probe_custom(&dev) < 0 && !custom_trial.pending && dev.writes == 0);
	}
	reset(&dev);
	dev.ec[0x044f] = 75;
	assert(probe_custom(&dev) == -ERANGE && dev.writes == 0);

	for (int follow = 0; follow <= 1; follow++) {
		reset(&dev);
		dev.split_follows = follow;
		assert(probe_custom(&dev) == 0 && custom_trial.pending && custom_trial.active_zero);
		assert(custom_trial.rows[CUSTOM_FIRST][1] == (follow ? 0x20 : 0x60));
		assert(custom_trial.rows[CUSTOM_LAST][1] == custom_trial.rows[CUSTOM_FIRST][1]);
		assert(restore_custom(&dev) == 0 && custom_trial.returned && !custom_trial.pending);
		assert(!memcmp(custom_trial.rows[CUSTOM_RETURN], custom_base, sizeof(custom_base)));
		assert(dev.writes == 2);
	}

	reset(&dev);
	dev.ambiguous = true;
	assert(probe_custom(&dev) == -EIO && custom_trial.pending);
	assert(restore_custom(&dev) == 0 && dev.writes == 2);

	reset(&dev);
	assert(probe_custom(&dev) == 0);
	dev.ec[0x0727] = 0xc1;
	assert(restore_custom(&dev) == -EBUSY && dev.ec[0x0727] == 0xc1 && dev.writes == 1);
	dev.ec[0x0727] = 0xc0;
	dev.ec[0x0f5f] = 1;
	assert(restore_custom(&dev) == -EBUSY && custom_trial.pending && !custom_trial.returned);
	assert(dev.ec[0x0f5f] == 1 && dev.writes == 2);
	dev.ec[0x0f5f] = 0;
	dev.ec[0x07c5] = 0x20;
	assert(restore_custom(&dev) == -EBUSY && custom_trial.pending && dev.writes == 2);
	dev.ec[0x07c5] = 0x60;
	dev.ec[0x0727] = 0xc0; /* A new change after release does not belong to us. */
	assert(restore_custom(&dev) == -EBUSY && dev.writes == 2);
	dev.ec[0x0727] = 0x80;
	assert(restore_custom(&dev) == 0 && custom_trial.returned && dev.writes == 2);
	puts("Sonda Custom validada com EC simulado, incluindo recusas e recuperação.");
}
