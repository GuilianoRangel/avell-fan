// SPDX-License-Identifier: GPL-2.0-or-later
/* Native modes measured on NB004703 EC 1.14. Caller holds both hardware locks. */
static const struct {
	enum platform_profile_option profile;
	u8 mode;
} native_modes[] = {
	{ PLATFORM_PROFILE_LOW_POWER,   0xa0 }, /* Office */
	{ PLATFORM_PROFILE_BALANCED,    0x20 }, /* Game */
	{ PLATFORM_PROFILE_PERFORMANCE, 0x30 }, /* Turbo */
};

static enum platform_profile_option mode_profile(u8 mode)
{
	size_t i;

	for (i = 0; i < ARRAY_SIZE(native_modes); i++)
		if (native_modes[i].mode == mode)
			return native_modes[i].profile;
	return PLATFORM_PROFILE_CUSTOM;
}

/* One row per complete button cycle, in 07c5/07c6/0741/0727 order. */
static const u16 native_regs[] = { 0x07c5, 0x07c6, 0x0741, 0x0727 };

static int read_native_selectors(struct wmi_device *wdev, u8 *selectors)
{
	size_t i;
	int ret;

	for (i = 0; i < ARRAY_SIZE(native_regs); i++) {
		ret = read_byte(wdev, native_regs[i], &selectors[i]);
		if (ret)
			return ret;
	}
	return 0;
}

static bool known_native_cycle(const u8 *selectors)
{
	static const u8 cycles[][ARRAY_SIZE(native_regs)] = {
		{ 0x20, 0x00, 0x04, 0x80 }, /* V40 */
		{ 0x48, 0x00, 0x80, 0x80 }, /* V42 */
		{ 0x40, 0x00, 0x80, 0x80 }, /* V43 */
		{ 0x68, 0x00, 0x84, 0x80 }, /* V44 */
		{ 0x60, 0x00, 0x04, 0x80 }, /* V45 */
		{ 0x08, 0x00, 0x80, 0x80 }, /* V47: after s2idle on AC */
		{ 0x08, 0x00, 0x00, 0x80 }, /* V49: V48 button cycles on AC and battery */
	};
	size_t i;

	for (i = 0; i < ARRAY_SIZE(cycles); i++)
		if (!memcmp(selectors, cycles[i], sizeof(cycles[i])))
			return true;
	return false;
}

static int select_native_mode(struct wmi_device *wdev, enum platform_profile_option profile)
{
	u8 selectors[ARRAY_SIZE(native_regs)], recheck[ARRAY_SIZE(native_regs)];
	u8 before, observed, target;
	size_t i;
	int ret;

	for (i = 0; i < ARRAY_SIZE(native_modes); i++)
		if (native_modes[i].profile == profile)
			break;
	if (i == ARRAY_SIZE(native_modes))
		return -EINVAL;
	target = native_modes[i].mode;
	ret = read_byte(wdev, 0x0751, &before);
	if (ret)
		return ret;
	if (mode_profile(before) == PLATFORM_PROFILE_CUSTOM)
		return -EBUSY;
	ret = read_native_selectors(wdev, selectors);
	if (ret)
		return ret;
	if (!known_native_cycle(selectors))
		return -EBUSY;
	/* The firmware may change selectors even if 0751 stays the same. */
	if (before != target) {
		ret = read_native_selectors(wdev, recheck);
		if (ret)
			return ret;
		if (memcmp(selectors, recheck, sizeof(selectors)))
			return -EAGAIN;
	}
	/* The same selectors occur on battery. Check AC before the final mode read. */
	if (profile == PLATFORM_PROFILE_PERFORMANCE && storm_ac_online() != 1)
		return -EBUSY;
	ret = read_byte(wdev, 0x0751, &observed);
	if (ret || observed != before)
		return ret ? ret : -EAGAIN;
	if (before == target)
		return 0;
	ret = ec_transfer(wdev, 0x0751, false, target, NULL);
	if (ret)
		return ret;
	ret = read_byte(wdev, 0x0751, &observed);
	return ret ? ret : (observed == target ? 0 : -EIO);
}
