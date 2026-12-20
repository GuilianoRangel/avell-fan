// Exercise the driver's native selector using measured button cycles and simulated AC.
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
enum platform_profile_option { PLATFORM_PROFILE_LOW_POWER, PLATFORM_PROFILE_BALANCED,
			       PLATFORM_PROFILE_PERFORMANCE, PLATFORM_PROFILE_CUSTOM };

struct wmi_device {
	u8 ec[0x800];
	unsigned int mode_reads, writes, split_reads, profile_reads;
	bool toggle_profile;
	bool change_split, fail_split;
	bool changed, dropped;
};

static int read_byte(struct wmi_device *dev, u16 addr, u8 *value)
{
	if (addr == 0x07c5 && ++dev->split_reads == 2) {
		if (dev->fail_split)
			return -EIO;
		if (dev->change_split)
			dev->ec[addr] = 0x48;
	}
	if (addr == 0x0741 && ++dev->profile_reads == 2 && dev->toggle_profile)
		dev->ec[addr] ^= 0x80;
	*value = dev->ec[addr];
	if (addr == 0x0751 && ++dev->mode_reads == 2 && dev->changed)
		*value = 0x30;
	return 0;
}

static int ec_transfer(struct wmi_device *dev, u16 addr, bool read, u8 value, u8 *out)
{
	assert(!read && addr == 0x0751 && !out);
	dev->writes++;
	if (!dev->dropped)
		dev->ec[addr] = value;
	return 0;
}

static int ac_online;

static int storm_ac_online(void)
{
	return ac_online;
}

#include "../driver/storm570_profiles.h"

static void check_cycle(u8 split, u8 profile)
{
	struct wmi_device dev = { .ec = { [0x0751] = 0xa0, [0x0727] = 0x80,
					   [0x0741] = profile, [0x07c5] = split } };
	const u16 guards[] = { 0x07c5, 0x07c6, 0x0741, 0x0727 };
	const int unavailable[] = { 0, -ENODEV, -EIO, 2 };

	for (size_t i = 0; i < ARRAY_SIZE(unavailable); i++) {
		ac_online = unavailable[i];
		assert(select_native_mode(&dev, PLATFORM_PROFILE_PERFORMANCE) == -EBUSY);
		assert(dev.ec[0x0751] == 0xa0 && !dev.writes);
	}
	ac_online = 1;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_LOW_POWER) == 0 && !dev.writes);
	assert(mode_profile(0xa0) == PLATFORM_PROFILE_LOW_POWER);
	assert(select_native_mode(&dev, PLATFORM_PROFILE_PERFORMANCE) == 0 && dev.ec[0x0751] == 0x30);
	assert(mode_profile(0x30) == PLATFORM_PROFILE_PERFORMANCE);
	assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == 0 && dev.ec[0x0751] == 0x20);
	assert(mode_profile(0x20) == PLATFORM_PROFILE_BALANCED);
	assert(select_native_mode(&dev, PLATFORM_PROFILE_LOW_POWER) == 0 && dev.ec[0x0751] == 0xa0);
	assert(dev.writes == 3);

	ac_online = 0;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == 0 && dev.ec[0x0751] == 0x20);
	assert(select_native_mode(&dev, PLATFORM_PROFILE_PERFORMANCE) == -EBUSY);
	assert(dev.ec[0x0751] == 0x20 && dev.writes == 4);
	assert(select_native_mode(&dev, PLATFORM_PROFILE_LOW_POWER) == 0 && dev.ec[0x0751] == 0xa0);
	assert(dev.writes == 5);
	ac_online = 1;
	for (size_t i = 0; i < ARRAY_SIZE(guards); i++) {
		dev.ec[guards[i]] ^= 1;
		assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == -EBUSY);
		dev.ec[guards[i]] ^= 1;
	}
	assert(select_native_mode(&dev, PLATFORM_PROFILE_CUSTOM) == -EINVAL);
	dev.ec[0x0751] = 0;
	assert(mode_profile(0) == PLATFORM_PROFILE_CUSTOM);
	assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == -EBUSY);
	dev.ec[0x0751] = 0xa0;
	dev.changed = true;
	dev.mode_reads = 0;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == -EAGAIN);
	assert(dev.writes == 5);
	dev.dropped = true;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == -EIO);
}

static void check_unstable_selectors(void)
{
	/* V43 and V42 are both known, but a transition is not a stable cycle. */
	struct wmi_device dev = { .ec = { [0x0751] = 0x30, [0x0727] = 0x80,
					   [0x0741] = 0x80, [0x07c5] = 0x40 } };

	ac_online = 1;
	dev.change_split = true;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == -EAGAIN);
	dev.change_split = false;
	dev.split_reads = 0;
	dev.fail_split = true;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == -EIO);
	assert(dev.ec[0x0751] == 0x30 && dev.writes == 0);
}

static void check_profile_transition(void)
{
	/* Both selector sets are valid individually, never across the same write. */
	for (int i = 0; i < 2; i++) {
		struct wmi_device dev = {
			.ec = { [0x0751] = 0x20, [0x0727] = 0x80,
				[0x0741] = i ? 0x80 : 0, [0x07c5] = 0x08 },
			.toggle_profile = true,
		};
		ac_online = 1;
		assert(select_native_mode(&dev, PLATFORM_PROFILE_LOW_POWER) == -EAGAIN);
		assert(!dev.writes && dev.ec[0x0751] == 0x20);
	}
}

int main(void)
{
	struct wmi_device dev = { .ec = { [0x0751] = 0xa0, [0x0727] = 0x80,
					   [0x0741] = 0x04, [0x07c5] = 0x48 } };

	check_cycle(0x20, 0x04);
	check_cycle(0x48, 0x80);
	check_cycle(0x40, 0x80);
	check_cycle(0x68, 0x84);
	check_cycle(0x60, 0x04);
	check_cycle(0x08, 0x80);
	check_cycle(0x08, 0x00);
	check_unstable_selectors();
	check_profile_transition();

	/* Each mixed pair contains individually known values. */
	assert(select_native_mode(&dev, PLATFORM_PROFILE_PERFORMANCE) == -EBUSY);
	dev.ec[0x07c5] = 0x08;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_PERFORMANCE) == -EBUSY);
	dev.ec[0x0741] = 0x84;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_PERFORMANCE) == -EBUSY);
	dev.ec[0x07c5] = 0;
	dev.ec[0x0741] = 0;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_PERFORMANCE) == -EBUSY);
	dev.ec[0x07c5] = 0x20;
	dev.ec[0x0741] = 0x80;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_PERFORMANCE) == -EBUSY);
	dev.ec[0x07c5] = 0x68;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == -EBUSY);
	dev.ec[0x07c5] = 0x48;
	dev.ec[0x0741] = 0x84;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_PERFORMANCE) == -EBUSY);
	dev.ec[0x07c5] = 0x60;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == -EBUSY);
	/* First boot: no complete button cycle sampled on AC with 0741=00. */
	dev.ec[0x0741] = 0;
	dev.ec[0x0751] = 0x30;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == -EBUSY);
	assert(select_native_mode(&dev, PLATFORM_PROFILE_LOW_POWER) == -EBUSY);
	dev.ec[0x0751] = 0xa0;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_PERFORMANCE) == -EBUSY);
	dev.ec[0x07c5] = 0x40;
	assert(select_native_mode(&dev, PLATFORM_PROFILE_BALANCED) == -EBUSY);
	assert(select_native_mode(&dev, PLATFORM_PROFILE_PERFORMANCE) == -EBUSY);
	assert(dev.writes == 0);
	puts("Ciclos V40, V42, V43, V44, V45, V47 e V49, estabilidade dos seletores e restrição de Turbo conferidos.");
	return 0;
}
