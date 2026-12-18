/* SPDX-License-Identifier: GPL-2.0-or-later */
/* One reversible experiment from the Linux EC 1.14 idle state. Caller holds
 * test_lock and snapshot_lock. Only the observed Custom flag is writable. */
static const u16 custom_regs[] = { 0x0751, 0x07c5, 0x07c6, 0x0741, 0x0727 };
static const u8 custom_base[] = { 0, 0x60, 0, 4, 0x80 };
enum custom_step { CUSTOM_BASE, CUSTOM_FIRST, CUSTOM_LAST, CUSTOM_RETURN, CUSTOM_STEPS };
static struct {
	unsigned int attempt;
	bool pending, flag_pending, valid[CUSTOM_STEPS], active_zero, returned;
	u8 rows[CUSTOM_STEPS][ARRAY_SIZE(custom_regs)];
} custom_trial;

static int expect_byte(struct wmi_device *wdev, u16 addr, u8 expected)
{
	u8 value;
	int ret = curve_read(wdev, addr, expected, &value);

	if (!ret && value != expected)
		return record_failure("custom-guard", addr, expected, value, -EBUSY);
	return ret;
}

static int zero_bank(struct wmi_device *wdev)
{
	u8 value;
	int i, ret;

	for (i = 0; i < ARRAY_SIZE(gx_base); i++) {
		ret = curve_read(wdev, 0x0f00 + i, 0, &value);
		if (ret || value)
			return ret ? ret : record_failure("guard-zero", 0x0f00 + i, 0, value, -EBUSY);
	}
	return 0;
}

static int sample_custom(struct wmi_device *wdev, enum custom_step step)
{
	u8 *row = custom_trial.rows[step];
	bool active = step == CUSTOM_FIRST || step == CUSTOM_LAST;
	int i, ret;

	custom_trial.valid[step] = false;
	for (i = 0; i < ARRAY_SIZE(custom_regs); i++) {
		ret = curve_read(wdev, custom_regs[i], -1, &row[i]);
		if (ret)
			return ret;
	}
	custom_trial.valid[step] = true;
	for (i = 0; i < ARRAY_SIZE(custom_regs); i++) {
		u8 expected = custom_base[i];

		if (active && custom_regs[i] == 0x0727)
			expected |= BIT(6);
		if (active && custom_regs[i] == 0x07c5 && row[i] == 0x20)
			continue;
		if (row[i] != expected)
			return record_failure("custom-state", custom_regs[i], expected, row[i], -EBUSY);
	}
	return 0;
}

static int custom_temperature(struct wmi_device *wdev)
{
	static const u16 temps[] = { 0x043e, 0x044f };
	int i, ret;
	u8 value;

	for (i = 0; i < ARRAY_SIZE(temps); i++) {
		ret = curve_read(wdev, temps[i], 74, &value);
		if (ret || !value || value >= 75)
			return ret ? ret : record_failure("custom-temperature", temps[i], 74, value, -ERANGE);
	}
	return 0;
}

static int probe_custom(struct wmi_device *wdev)
{
	int ret;

	/* No mode, split, enable, table, manual profile or duty writes. */
	ret = expect_byte(wdev, 0x0740, 0x1a);
	if (!ret)
		ret = expect_byte(wdev, 0x078e, 0xfc);
	if (!ret)
		ret = sample_custom(wdev, CUSTOM_BASE);
	if (!ret)
		ret = zero_bank(wdev);
	if (!ret)
		ret = custom_temperature(wdev);
	if (!ret)
		ret = sample_custom(wdev, CUSTOM_BASE);
	if (ret)
		return ret;

	WRITE_ONCE(curve_phase, STAGING);
	custom_trial.pending = true;
	custom_trial.flag_pending = true; /* The transfer may commit before returning an error. */
	ret = checked_write(wdev, 0x0727, 0xc0);
	if (!ret)
		ret = sample_custom(wdev, CUSTOM_FIRST);
	if (!ret)
		ret = zero_bank(wdev);
	if (!ret) {
		custom_trial.active_zero = true;
		msleep(500);
		ret = sample_custom(wdev, CUSTOM_LAST);
	}
	if (!ret)
		ret = custom_temperature(wdev);
	return ret;
}

static int restore_custom(struct wmi_device *wdev)
{
	u8 value;
	int ret;

	if (custom_trial.flag_pending) {
		ret = curve_read(wdev, 0x0727, 0x80, &value);
		if (ret)
			return ret;
		if (value == 0xc0) {
			ret = checked_write(wdev, 0x0727, 0x80);
			if (ret)
				return ret;
		} else if (value != 0x80) {
			return record_failure("custom-restore-owner", 0x0727, 0xc0, value, -EBUSY);
		}
		custom_trial.flag_pending = false;
	}
	ret = zero_bank(wdev);
	if (!ret)
		ret = sample_custom(wdev, CUSTOM_RETURN);
	if (!ret) {
		custom_trial.returned = true;
		custom_trial.pending = false;
	}
	return ret;
}
