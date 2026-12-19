/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Included after the fixed-address WMI helpers. Protected by test_lock.
 * Baseline must match the inactive, zero-filled EC 1.14 tables.
 */
enum curve_phase { IDLE, STAGING, ACTIVE, RESTORING, RECOVERY };
static enum curve_phase curve_phase;
static bool curve_dirty[96], split_dirty, enable_dirty;

/* Only curve operations populate this record, under snapshot_lock. An
 * explicit restore preserves the original failure until the next test. */
static struct {
	const char *operation;
	enum curve_phase phase;
	u16 addr;
	int expected, observed, error;
} curve_failure;
static unsigned int curve_attempt;

static int record_failure(const char *operation, u16 addr, int expected, int observed, int error)
{
	if (!curve_failure.operation) {
		curve_failure.operation = operation;
		curve_failure.phase = curve_phase;
		curve_failure.addr = addr;
		curve_failure.expected = expected;
		curve_failure.observed = observed;
		curve_failure.error = error;
	}
	return error;
}

static int curve_read(struct wmi_device *wdev, u16 addr, int expected, u8 *observed)
{
	int ret = read_byte(wdev, addr, observed);

	return ret ? record_failure("read-transfer", addr, expected, -1, ret) : 0;
}

static int checked_write(struct wmi_device *wdev, u16 addr, u8 value)
{
	u8 observed;
	int ret = ec_transfer(wdev, addr, false, value, NULL);

	if (ret)
		return record_failure("write-transfer", addr, value, -1, ret);
	ret = read_byte(wdev, addr, &observed);
	if (ret)
		return record_failure("readback-transfer", addr, value, -1, ret);
	if (observed != value)
		return record_failure("readback-mismatch", addr, value, observed, -EIO);
	return 0;
}

static int selector(struct wmi_device *wdev, u16 addr, u8 mask, bool on)
{
	u8 value, next;
	int ret = curve_read(wdev, addr, -1, &value);

	if (ret)
		return ret;
	next = on ? value | mask : value & ~mask;
	return value == next ? 0 : checked_write(wdev, addr, next);
}

/* EC 1.14: M4T1 image read before and after the verified GX request. */
#define GPU_T1_OFFSET 0x51
static const u8 gx_base[] = {
	48, 52, 56, 60, 64, 68, 72, 76, 80, 85, 255, 255, 255, 255, 255, 255,
	0, 46, 50, 54, 58, 62, 66, 70, 74, 78, 82, 255, 255, 255, 255, 255,
	0, 60, 70, 80, 100, 110, 120, 140, 160, 180, 200, 200, 200, 200, 200, 200,
	46, 50, 54, 58, 62, 66, 70, 74, 78, 81, 255, 255, 255, 255, 255, 255,
	0, 44, 48, 52, 56, 60, 64, 68, 72, 76, 80, 255, 255, 255, 255, 255,
	0, 60, 70, 80, 100, 110, 120, 140, 160, 180, 200, 200, 200, 200, 200, 200,
};
static bool gpu_t1_pending, gpu_t1_blank;

/* Recheck the enable byte immediately before touching an inactive table. */
static int blank_write_ready(struct wmi_device *wdev)
{
	u8 value;
	int ret = curve_read(wdev, 0x07c6, 0, &value);

	if (!ret && value)
		ret = record_failure("bank-enabled", 0x07c6, 0, value, -EBUSY);
	return ret;
}

static int write_gpu_t1(struct wmi_device *wdev, u8 value)
{
	int ret = gpu_t1_blank ? blank_write_ready(wdev) : 0;

	return ret ? ret : checked_write(wdev, 0x0f51, value);
}

static int verify_gx_image(struct wmi_device *wdev, u8 t1)
{
	int i, ret;
	u8 observed, expected;

	for (i = 0; i < ARRAY_SIZE(gx_base); i++) {
		expected = gpu_t1_blank ? 0 : gx_base[i];
		if (i == GPU_T1_OFFSET)
			expected = t1;
		ret = curve_read(wdev, 0x0f00 + i, expected, &observed);
		if (ret)
			return ret;
		if (observed != expected)
			return record_failure("gx-table", 0x0f00 + i, expected, observed, -EAGAIN);
	}
	return 0;
}

static int restore_gpu_t1(struct wmi_device *wdev)
{
	u8 value, original = gpu_t1_blank ? 0 : 60;
	int ret = curve_read(wdev, 0x0f51, original, &value);

	if (ret)
		return ret;
	if (value == 70 || (gpu_t1_blank && value == 60)) {
		ret = write_gpu_t1(wdev, original);
		if (ret)
			return ret;
	}
	ret = verify_gx_image(wdev, original);
	if (!ret && gpu_t1_blank)
		ret = blank_write_ready(wdev);
	if (!ret)
		gpu_t1_pending = false;
	return ret;
}

/* Inactive M4T1 rehearsal. Keep ownership until the full zero
 * image has been verified, including after an ambiguous WMI failure. */
static bool gpu_stage_pending, gpu_stage_dirty[ARRAY_SIZE(gx_base)];

static bool floor_applied, hold_gpu_floor, custom_duties;
static u8 requested_duty[2][16]; /* EC duty units, two per percent. */
static int duty_offset = 0x50; /* First duty byte in the selected M4T1 channel. */
static u8 live_floor_attempts;

static u8 stage_value(int offset)
{
	/* Each 48-byte channel ends with sixteen duty points. */
	if (custom_duties && offset % 48 >= 32)
		return requested_duty[offset / 48][offset % 48 - 32];
	if (hold_gpu_floor && offset >= 0x50 && offset < 0x54)
		return 100;
	if (floor_applied && offset >= duty_offset && offset < duty_offset + 4)
		return 100;
	return gx_base[offset];
}

static int gpu_stage_cell(struct wmi_device *wdev, int index, u8 from, u8 to)
{
	u16 addr = 0x0f00 + index;
	u8 value;
	int ret = curve_read(wdev, addr, from, &value);

	if (ret)
		return ret;
	if (value != from)
		return record_failure("gpu-stage-owner", addr, from, value, -EBUSY);
	ret = blank_write_ready(wdev);
	if (ret)
		return ret;
	gpu_stage_dirty[index] = true;
	return checked_write(wdev, addr, to);
}

static int verify_gpu_stage(struct wmi_device *wdev, int first, u8 t1, u8 enable)
{
	int i, ret;
	u8 value, expected;

	for (i = 0; i < ARRAY_SIZE(gx_base); i++) {
		expected = i < first ? 0 : stage_value(i);
		if (!custom_duties && !hold_gpu_floor && !floor_applied && i == GPU_T1_OFFSET)
			expected = t1;
		ret = curve_read(wdev, 0x0f00 + i, expected, &value);
		if (ret)
			return ret;
		if (value != expected)
			return record_failure("gpu-stage-image", 0x0f00 + i, expected, value, -EIO);
	}
	ret = curve_read(wdev, 0x07c6, enable, &value);
	if (ret || value == enable)
		return ret;
	return record_failure("gpu-stage-enable", 0x07c6, enable, value, -EBUSY);
}

static int restore_gpu_stage(struct wmi_device *wdev)
{
	int i, ret;
	u8 value;

	for (i = 0; i < ARRAY_SIZE(gpu_stage_dirty); i++) {
		if (!gpu_stage_dirty[i])
			continue;
		ret = curve_read(wdev, 0x0f00 + i, 0, &value);
		if (ret)
			return ret;
		if (value) {
			if (value != stage_value(i) &&
			    !(i >= duty_offset && i < duty_offset + 4 && (live_floor_attempts & BIT(i - duty_offset)) &&
			      value == 100) &&
			    !(!custom_duties && !hold_gpu_floor && !floor_applied && i == GPU_T1_OFFSET && value == 70))
				return record_failure("gpu-stage-restore", 0x0f00 + i,
						      stage_value(i), value, -EBUSY);
			ret = gpu_stage_cell(wdev, i, value, 0);
			if (ret)
				return ret;
		}
		gpu_stage_dirty[i] = false;
	}
	ret = verify_gx_image(wdev, 0);
	if (!ret)
		ret = blank_write_ready(wdev);
	if (!ret)
		gpu_stage_pending = false;
	return ret;
}

static int stage_m4t1(struct wmi_device *wdev, bool both_channels)
{
	int i, ret = 0;
	int first = both_channels ? 0 : 48;

	gpu_stage_pending = true;
	for (i = first; i < ARRAY_SIZE(gpu_stage_dirty); i++) {
		if (!stage_value(i))
			continue;
		ret = gpu_stage_cell(wdev, i, 0, stage_value(i));
		if (ret)
			return ret;
	}
	ret = verify_gpu_stage(wdev, first, 60, 0);
	if (custom_duties || floor_applied || duty_offset == 0x20)
		return ret;
	if (!ret)
		ret = gpu_stage_cell(wdev, GPU_T1_OFFSET, 60, 70);
	if (!ret)
		ret = verify_gpu_stage(wdev, first, 70, 0);
	if (!ret)
		ret = gpu_stage_cell(wdev, GPU_T1_OFFSET, 70, 60);
	if (!ret)
		ret = verify_gpu_stage(wdev, first, 60, 0);
	return ret;
}

/* Short enable-only experiment with both OEM curves already verified. */
static bool m4t1_enable_pending, m4t1_split_pending;
static u8 m4t1_split_base;
static bool gpu_command_pending;
static u8 gpu_command_before;
static const u16 sample_addr[] = {
	0x0751, 0x07c5, 0x07c6, 0x043e, 0x044f, 0x1804, 0x1809,
	0x0464, 0x0465, 0x046c, 0x046d,
};
static u8 m4t1_samples[14][ARRAY_SIZE(sample_addr)];
static int m4t1_count, m4t1_return_slot;
static int m4t1_verified;
static u8 active_points[12][4];
static int active_point_count;

/* Extra reads between samples 8 and 9 of the single-write GPU pulse. */
static struct {
	s64 gpu_us;
	u8 gpu, cpu;
} gpu_trace[13];
static int gpu_trace_count;

static int trace_gpu_command(struct wmi_device *wdev, ktime_t start)
{
	static const unsigned int offset_ms[] = { 0, 1, 5, 10, 25, 50, 100, 250, 500, 1000, 1500, 2000, 3000 };
	int i, ret;
	s64 wait;

	static_assert(ARRAY_SIZE(offset_ms) == ARRAY_SIZE(gpu_trace));
	for (i = 0; i < ARRAY_SIZE(gpu_trace); i++) {
		wait = offset_ms[i] * 1000 - ktime_us_delta(ktime_get(), start);
		if (wait > 0)
			usleep_range(wait, wait + 100);
		ret = curve_read(wdev, 0x1809, -1, &gpu_trace[i].gpu);
		if (ret)
			return ret;
		gpu_trace[i].gpu_us = ktime_us_delta(ktime_get(), start);
		ret = curve_read(wdev, 0x1804, -1, &gpu_trace[i].cpu);
		if (ret)
			return ret;
		gpu_trace_count++;
	}
	return 0;
}

static bool collect_profile, pulse_profile, profile_pending;
static int initial_profile = -1;
static u8 profile_state[ARRAY_SIZE(m4t1_samples)][2];
static int profile_count;
/* Readers of the last timed session never take the EC transaction lock. */
static DEFINE_MUTEX(session_lock);
static struct wmi_device *live_session_wdev; /* Protected by session_lock. */
static struct {
	unsigned int attempt, checks, total;
	u8 row[ARRAY_SIZE(sample_addr)];
} last_session;
static DECLARE_WAIT_QUEUE_HEAD(session_wait);
static bool stop_requested, stopped_early;
static int session_checks;
static u8 session_peak[2];
/* Six 50-second intervals, one sample every ten seconds. */
static struct {
	s64 elapsed_ms;
	u8 row[ARRAY_SIZE(sample_addr)];
} session_history[30];

static int sample_m4t1(struct wmi_device *wdev, int slot, u8 enable)
{
	u8 *row = m4t1_samples[slot];
	int i, ret;

	for (i = 0; i < ARRAY_SIZE(sample_addr); i++) {
		ret = curve_read(wdev, sample_addr[i], -1, &row[i]);
		if (ret)
			return ret;
	}
	if (collect_profile) {
		ret = curve_read(wdev, 0x0741, -1, &profile_state[slot][0]);
		if (!ret)
			ret = curve_read(wdev, 0x0727, -1, &profile_state[slot][1]);
		if (ret)
			return ret;
		profile_count = slot + 1;
		if (pulse_profile) {
			u8 expected = profile_pending ? 1 : initial_profile;

			if (profile_state[slot][0] != expected)
				return record_failure("profile-state", 0x0741, expected, profile_state[slot][0], -EBUSY);
			if (profile_state[slot][1] != 0xc0)
				return record_failure("profile-state", 0x0727, 0xc0, profile_state[slot][1], -EBUSY);
		}
	}
	m4t1_count = slot + 1;
	for (i = 0; i < 3; i++) {
		u8 split = m4t1_split_base | (m4t1_split_pending ? BIT(7) : 0);
		u8 expected = i == 0 ? 0 : (i == 1 ? split : enable);

		if (row[i] != expected)
			return record_failure("m4t1-selector", sample_addr[i], expected, row[i], -EBUSY);
	}
	for (i = 3; i <= 4; i++)
		if (!row[i] || row[i] >= 75)
			return record_failure("m4t1-temperature", sample_addr[i], 74, row[i], -ERANGE);
	return 0;
}

static ssize_t fan_m4t1_samples_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	int i, len;

	mutex_lock(&snapshot_lock);
	len = sysfs_emit(buf, "phase 0751 07c5 07c6 043e 044f 1804 1809 0464 0465 046c 046d (hex)\n");
	for (i = 0; i < m4t1_count; i++)
		len += sysfs_emit_at(buf, len, "%s %11ph\n",
				     i == 0 ? "before" : (i == m4t1_return_slot ? "return" : "enabled"),
				     m4t1_samples[i]);
	if (pulse_profile && initial_profile >= 0)
		len += sysfs_emit_at(buf, len, "profile_base_0741=%02x\n", initial_profile);
	for (i = 0; i < profile_count; i++)
		len += sysfs_emit_at(buf, len, "profile[%d] 0741=%02x 0727=%02x\n",
				     i, profile_state[i][0], profile_state[i][1]);
	for (i = 0; i < active_point_count; i++)
		len += sysfs_emit_at(buf, len, "%s_T0_T3[%d] %4ph\n",
				     duty_offset == 0x20 ? "cpu" : "gpu", i + 1, active_points[i]);
	if (stopped_early)
		len += sysfs_emit_at(buf, len, "session_stopped=1\n");
	if (stopped_early || m4t1_return_slot == ARRAY_SIZE(m4t1_samples) - 1)
		len += sysfs_emit_at(buf, len, "active_image_checks=%d/2\n", m4t1_verified);
	if (session_checks)
		len += sysfs_emit_at(buf, len, "session_checks=%d cpu_peak=%u gpu_peak=%u\n",
				     session_checks, session_peak[0], session_peak[1]);
	for (i = 0; i < session_checks; i++)
		len += sysfs_emit_at(buf, len, "timed[%d] %lld %11ph\n", i + 1,
				     session_history[i].elapsed_ms, session_history[i].row);
	for (i = 0; i < gpu_trace_count; i++)
		len += sysfs_emit_at(buf, len, "trace_gpu_us=%lld duty_1809=%u duty_1804=%u\n",
				     gpu_trace[i].gpu_us, gpu_trace[i].gpu, gpu_trace[i].cpu);
	mutex_unlock(&snapshot_lock);
	return len;
}
static DEVICE_ATTR_RO(fan_m4t1_samples);

static int apply_live_floor(struct wmi_device *wdev)
{
	static const u16 regs[] = { 0x0751, 0x07c5, 0x07c6 };
	static const u8 expected[] = { 0, 0xa0, 4 };
	int i, j, ret;
	u8 value;

	/* Raise the higher points first so the live curve stays monotonic. */
	for (i = 3; i >= 0; i--) {
		for (j = 0; j < ARRAY_SIZE(regs); j++) {
			ret = curve_read(wdev, regs[j], expected[j], &value);
			if (ret || value != expected[j])
				return ret ? ret : record_failure("live-selector", regs[j], expected[j], value, -EBUSY);
		}
		ret = curve_read(wdev, 0x0f00 + duty_offset + i, gx_base[duty_offset + i], &value);
		if (ret || value != gx_base[duty_offset + i])
			return ret ? ret : record_failure("live-point", 0x0f00 + duty_offset + i, gx_base[duty_offset + i], value, -EBUSY);
		gpu_stage_dirty[duty_offset + i] = true;
		live_floor_attempts |= BIT(i);
		ret = checked_write(wdev, 0x0f00 + duty_offset + i, 100);
		if (ret)
			return ret;
	}
	floor_applied = true;
	return verify_gpu_stage(wdev, 0, 100, 4);
}

static int pulse_gpu_command(struct wmi_device *wdev, bool trace)
{
	u8 value;
	int ret = curve_read(wdev, 0x1809, -1, &value);

	if (ret)
		return ret;
	if (value >= 100)
		return record_failure("gpu-command-base", 0x1809, 99, value, -EBUSY);
	gpu_command_before = value;
	gpu_command_pending = true;
	if (!trace)
		return checked_write(wdev, 0x1809, 100);
	/* The first timed sample is the readback, even if the EC has already
	 * changed the command. A failed WMI transfer still aborts the test. */
	ret = ec_transfer(wdev, 0x1809, false, 100, NULL);
	if (ret)
		return record_failure("write-transfer", 0x1809, 100, -1, ret);
	return trace_gpu_command(wdev, ktime_get());
}

static int release_gpu_command(struct wmi_device *wdev)
{
	u8 value;
	int ret = curve_read(wdev, 0x1809, -1, &value);

	/* A changed command belongs to the firmware again. */
	if (!ret && value == 100)
		ret = checked_write(wdev, 0x1809, gpu_command_before);
	if (!ret)
		gpu_command_pending = false;
	return ret;
}

static bool split_before_table;

static int select_m4t1_split(struct wmi_device *wdev)
{
	u8 split;
	int ret = curve_read(wdev, 0x07c5, m4t1_split_base, &split);

	if (ret || split != m4t1_split_base)
		return ret ? ret : record_failure("split-base", 0x07c5, m4t1_split_base, split, -EBUSY);
	m4t1_split_pending = true;
	return checked_write(wdev, 0x07c5, split | BIT(7));
}

/* Capture before staging, under the same locks used for the pulse. */
static int capture_profile_base(struct wmi_device *wdev)
{
	u8 value;
	int ret = curve_read(wdev, 0x0741, -1, &value);

	if (ret)
		return ret;
	initial_profile = value;
	if (value != 0 && value != 4)
		return record_failure("profile-initial", 0x0741, -1, value, -EBUSY);
	return 0;
}

static int check_profile_state(struct wmi_device *wdev, bool staged)
{
	static const u16 addr[] = { 0x0751, 0x07c5, 0x07c6, 0x0727, 0x0741 };
	const u8 expected[] = { 0, staged ? 0xa0 : 0x20, staged ? 4 : 0, 0xc0, initial_profile };
	u8 value;
	int i, ret;

	for (i = 0; i < ARRAY_SIZE(addr); i++) {
		ret = curve_read(wdev, addr[i], expected[i], &value);
		if (ret || value != expected[i])
			return ret ? ret : record_failure("profile-base", addr[i], expected[i], value, -EBUSY);
	}
	return 0;
}

static int start_profile_pulse(struct wmi_device *wdev)
{
	int ret = check_profile_state(wdev, true);

	if (ret)
		return ret;
	profile_pending = true;
	return checked_write(wdev, 0x0741, 1);
}

static int restore_profile(struct wmi_device *wdev)
{
	u8 value;
	int ret = curve_read(wdev, 0x0741, 1, &value);

	if (!ret && value == 1)
		ret = checked_write(wdev, 0x0741, initial_profile);
	else if (!ret && value != initial_profile)
		ret = record_failure("profile-restore", 0x0741, initial_profile, value, -EBUSY);
	if (!ret)
		profile_pending = false;
	return ret;
}

static int pulse_m4t1(struct wmi_device *wdev, bool respective, bool live, bool direct_gpu, bool trace, int interval_s)
{
	bool fixed_profile = live && pulse_profile;
	ktime_t session_start = 0;
	int i, ret = sample_m4t1(wdev, 0, 0);

	if (ret)
		return ret;
	ret = blank_write_ready(wdev);
	if (ret)
		return ret;
	m4t1_enable_pending = true;
	ret = checked_write(wdev, 0x07c6, 4);
	if (!ret && respective && !split_before_table)
		ret = select_m4t1_split(wdev);
	if (!ret && fixed_profile)
		ret = start_profile_pulse(wdev);
	if (!ret)
		WRITE_ONCE(curve_phase, ACTIVE);
	for (i = 1; !ret && i < m4t1_return_slot; i++) {
		if (interval_s && i > 6) {
			int elapsed;

			for (elapsed = 0; elapsed < interval_s; elapsed += 10) {
				/* Schedule from activation so EC reads do not shift later samples. */
				s64 target_ms = (session_checks + 1) * 10000LL;
				s64 wait_ms = target_ms - ktime_ms_delta(ktime_get(), session_start);

				if (wait_ms > 0 && wait_event_interruptible_timeout(session_wait,
						READ_ONCE(stop_requested), msecs_to_jiffies(wait_ms)) < 0)
					return -EINTR;
				if (READ_ONCE(stop_requested)) {
					/* Keep completed summary slots, then append the return sample. */
					m4t1_return_slot = i;
					stopped_early = true;
					ret = verify_gpu_stage(wdev, 0, 60, 4);
					if (!ret)
						m4t1_verified++;
					return ret;
				}
				ret = sample_m4t1(wdev, i, 4);
				if (ret)
					return ret;
				if (session_checks >= ARRAY_SIZE(session_history))
					return -EOVERFLOW;
				session_history[session_checks].elapsed_ms = ktime_ms_delta(ktime_get(), session_start);
				memcpy(session_history[session_checks].row, m4t1_samples[i], sizeof(m4t1_samples[i]));
				session_checks++;
				mutex_lock(&session_lock);
				live_session_wdev = wdev;
				last_session.checks = session_checks;
				memcpy(last_session.row, m4t1_samples[i], sizeof(last_session.row));
				mutex_unlock(&session_lock);
				session_peak[0] = max(session_peak[0], m4t1_samples[i][3]);
				session_peak[1] = max(session_peak[1], m4t1_samples[i][4]);
			}
		} else {
			if (!(trace && i == 9))
				msleep((fixed_profile || ((live || pulse_profile) && i > 6)) ? 3000 : (respective ? 1500 : 500));
			ret = sample_m4t1(wdev, i, 4);
		}
		if (!ret && m4t1_return_slot == ARRAY_SIZE(m4t1_samples) - 1) {
			u8 *points = active_points[i - 1];
			int j;

			for (j = 0; j < 4; j++) {
				ret = curve_read(wdev, 0x0f00 + duty_offset + j, stage_value(duty_offset + j), &points[j]);
				if (ret)
					break;
			}
			if (!ret)
				active_point_count++;
			if (!ret && direct_gpu && i == 8)
				ret = pulse_gpu_command(wdev, trace);
			if (!ret && (i == 6 || i == 12)) {
				ret = verify_gpu_stage(wdev, 0, 60, 4);
				if (!ret)
					m4t1_verified++;
				if (!ret && pulse_profile && !fixed_profile && i == 6) {
					ret = start_profile_pulse(wdev);
					session_start = ktime_get();
				}
				if (!ret && live && i == 6)
					ret = apply_live_floor(wdev);
			}
		}
	}
	return ret;
}

static int stop_m4t1(struct wmi_device *wdev)
{
	u8 value;
	int ret = curve_read(wdev, 0x07c6, 4, &value);

	if (!ret && value == 4)
		ret = checked_write(wdev, 0x07c6, 0);
	else if (!ret && value)
		ret = record_failure("m4t1-restore-owner", 0x07c6, 4, value, -EBUSY);
	if (!ret)
		m4t1_enable_pending = false;
	return ret;
}

#include "storm570_custom.h"

static int restore_curves(struct wmi_device *wdev)
{
	int i, ret;

	if (curve_phase == IDLE)
		return 0;
	WRITE_ONCE(curve_phase, RESTORING);
	if (custom_trial.pending) {
		ret = restore_custom(wdev);
		if (ret)
			goto failed;
		WRITE_ONCE(curve_phase, IDLE);
		return 0;
	}
	if (profile_pending) {
		ret = restore_profile(wdev);
		if (ret)
			goto failed;
	}
	if (gpu_command_pending) {
		ret = release_gpu_command(wdev);
		if (ret)
			goto failed;
	}
	if (split_before_table && m4t1_enable_pending) {
		ret = stop_m4t1(wdev);
		if (ret)
			goto failed;
	}
	if (m4t1_split_pending) {
		ret = selector(wdev, 0x07c5, BIT(7), false);
		if (ret)
			goto failed;
		m4t1_split_pending = false;
	}
	if (m4t1_enable_pending) {
		ret = stop_m4t1(wdev);
		if (ret)
			goto failed;
	}
	if (gpu_stage_pending || gpu_t1_pending) {
		ret = gpu_stage_pending ? restore_gpu_stage(wdev) : restore_gpu_t1(wdev);
		if (ret)
			goto failed;
		WRITE_ONCE(curve_phase, IDLE);
		return 0;
	}
	/* Never erase a table that could still be active. */
	if (enable_dirty) {
		ret = selector(wdev, 0x07c6, BIT(2), false);
		if (ret)
			goto failed;
		enable_dirty = false;
	}
	if (split_dirty) {
		ret = selector(wdev, 0x07c5, BIT(7), false);
		if (ret)
			goto failed;
		split_dirty = false;
	}
	for (i = 0; i < ARRAY_SIZE(curve_dirty); i++) {
		if (!curve_dirty[i])
			continue;
		ret = checked_write(wdev, 0x0f00 + i, 0);
		if (ret)
			goto failed;
		curve_dirty[i] = false;
	}
	WRITE_ONCE(curve_phase, IDLE);
	return 0;
failed:
	WRITE_ONCE(curve_phase, RECOVERY);
	return ret;
}

static int curve_ready(struct wmi_device *wdev, const u8 target[2])
{
	static const u16 addr[] = { 0x0740, 0x078e, 0x0751, 0x07c5, 0x07c6 };
	static const u8 expected[] = { 0x1a, 0xfc, 0xa0, 0x20, 0x00 };
	static const u16 duty[] = { 0x1804, 0x1809 };
	static const u16 temp[] = { 0x043e, 0x044f };
	int i, ret;
	u8 v;

	for (i = 0; i < ARRAY_SIZE(addr); i++) {
		ret = curve_read(wdev, addr[i], expected[i], &v);
		if (ret || v != expected[i])
			return ret ? ret : record_failure("guard-equal", addr[i], expected[i], v, -EBUSY);
	}
	for (i = 0; i < 2; i++) {
		ret = curve_read(wdev, duty[i], target[i], &v);
		if (ret || v > target[i])
			return ret ? ret : record_failure("guard-maximum", duty[i], target[i], v, -EBUSY);
		ret = curve_read(wdev, temp[i], 74, &v);
		if (ret || v >= 75)
			return ret ? ret : record_failure("guard-maximum", temp[i], 74, v, -EBUSY);
	}
	return 0;
}

static int stage_curves(struct wmi_device *wdev, const u8 target[2], bool apply_direct)
{
	u8 image[96] = {};
	int i, channel, level, ret;

	ret = curve_ready(wdev, target);
	if (ret)
		return ret;
	ret = zero_bank(wdev);
	if (ret)
		return ret;
	/* Nine working levels. The final range extends beyond operating
	 * temperatures. Leave 0xf5d..0xf5f alone: some OEM maps use flags there.
	 */
	for (channel = 0; channel < 2; channel++) {
		u8 *table = image + channel * 48;

		for (level = 0; level < 9; level++) {
			table[level] = level == 8 ? 125 : 75 + level;
			table[16 + level] = level == 0 ? 0 : 74 + level;
			table[32 + level] = level == 0 ? target[channel] : 200;
		}
	}
	WRITE_ONCE(curve_phase, STAGING);
	for (i = 0; i < sizeof(image); i++) {
		if (!image[i])
			continue;
		curve_dirty[i] = true; /* WMI can fail after committing. */
		ret = checked_write(wdev, 0x0f00 + i, image[i]);
		if (ret)
			return ret;
	}
	ret = curve_ready(wdev, target);
	if (ret)
		return ret;
	split_dirty = true;
	ret = selector(wdev, 0x07c5, BIT(7), true);
	if (ret)
		return ret;
	enable_dirty = true;
	ret = selector(wdev, 0x07c6, BIT(2), true);
	/* uw_set_fan updates the live table entry and then the direct command.
	 * Restoration deselects these tables; the EC owns direct duty in auto.
	 */
	for (channel = 0; !ret && apply_direct && channel < 2; channel++) {
		ret = checked_write(wdev, channel ? 0x0f50 : 0x0f20, target[channel]);
		if (!ret)
			ret = checked_write(wdev, channel ? 0x1809 : 0x1804, target[channel]);
	}
	if (!ret)
		WRITE_ONCE(curve_phase, ACTIVE);
	return ret;
}

static const char * const phase_names[] = { "idle", "staging", "active", "restoring", "recovery" };

static ssize_t fan_curve_error_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	ssize_t len;

	mutex_lock(&snapshot_lock);
	if (curve_failure.operation)
		len = sysfs_emit(buf, "attempt=%u operation=%s phase=%s addr=0x%04x expected=%d observed=%d errno=%d\n",
				 curve_attempt, curve_failure.operation, phase_names[curve_failure.phase],
				 curve_failure.addr, curve_failure.expected, curve_failure.observed, curve_failure.error);
	else
		len = sysfs_emit(buf, "attempt=%u operation=none\n", curve_attempt);
	mutex_unlock(&snapshot_lock);
	return len;
}
static DEVICE_ATTR_RO(fan_curve_error);

static ssize_t fan_curve_phase_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%s\n", phase_names[READ_ONCE(curve_phase)]);
}
static DEVICE_ATTR_RO(fan_curve_phase);

static ssize_t fan_session_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	const u8 *row = last_session.row;
	ssize_t len;

	mutex_lock(&session_lock);
	len = sysfs_emit(buf, "phase=%s attempt=%u checks=%u total=%u",
			 phase_names[READ_ONCE(curve_phase)], last_session.attempt,
			 last_session.checks, last_session.total);
	if (last_session.checks)
		len += sysfs_emit_at(buf, len,
			" cpu_temp=%u gpu_temp=%u cpu_duty=%u gpu_duty=%u cpu_count=%u gpu_count=%u",
			row[3], row[4], row[5], row[6], row[7] * 256 + row[8], row[9] * 256 + row[10]);
	len += sysfs_emit_at(buf, len, "\n");
	mutex_unlock(&session_lock);
	return len;
}
static DEVICE_ATTR_RO(fan_session);

/* The attempt number prevents a delayed request from stopping a later run. */
static ssize_t fan_session_stop_store(struct device *dev, struct device_attribute *attr,
				      const char *buf, size_t count)
{
	unsigned int attempt;
	int ret = kstrtouint(buf, 10, &attempt);

	if (ret)
		return ret;
	mutex_lock(&session_lock);
	if (live_session_wdev != to_wmi_device(dev) || last_session.attempt != attempt ||
	    last_session.checks >= last_session.total)
		ret = -ESTALE;
	else {
		WRITE_ONCE(stop_requested, true);
		wake_up_interruptible(&session_wait);
	}
	mutex_unlock(&session_lock);
	return ret ? ret : count;
}
static DEVICE_ATTR_WO(fan_session_stop);

static ssize_t fan_curve_test_store(struct device *dev, struct device_attribute *attr,
				    const char *buf, size_t count)
{
	struct wmi_device *wdev = to_wmi_device(dev);
	static const u8 profiles[][2] = { { 160, 110 }, { 110, 160 } };
	const u8 *target;
	int ret = 0, cleanup = 0, i;

	bool apply_direct = !strncmp(buf, "apply ", 6);

	if (apply_direct)
		buf += 6;
	if (sysfs_streq(buf, "80 55"))
		target = profiles[0];
	else if (sysfs_streq(buf, "55 80"))
		target = profiles[1];
	else if (sysfs_streq(buf, "restore"))
		target = NULL;
	else
		return -EINVAL;
	if (!mutex_trylock(&test_lock))
		return -EBUSY;
	if (target && (curve_phase != IDLE || restore_needed)) {
		mutex_unlock(&test_lock);
		return -EBUSY;
	}
	if (target) {
		mutex_lock(&snapshot_lock);
		curve_attempt++;
		memset(&curve_failure, 0, sizeof(curve_failure));
		ret = stage_curves(wdev, target, apply_direct);
		mutex_unlock(&snapshot_lock);
		if (!ret)
			msleep(8000);
	}
	for (i = 0; i < 3 && curve_phase != IDLE; i++) {
		mutex_lock(&snapshot_lock);
		cleanup = restore_curves(wdev);
		mutex_unlock(&snapshot_lock);
	}
	mutex_unlock(&test_lock);
	return cleanup ? cleanup : (ret ? ret : count);
}
static DEVICE_ATTR_WO(fan_curve_test);

/* Parse the sixteen M4T1 duty points before taking ownership of the EC. */
static int parse_channel_curve(const char *buf, size_t count, const u8 *oem, u8 *out)
{
	int i;
	size_t pos = 0;

	if (count && buf[count - 1] == '\n')
		count--;
	for (i = 0; i < 16; i++) {
		unsigned int pct = 0;
		size_t start = pos;

		while (pos < count && buf[pos] >= '0' && buf[pos] <= '9') {
			if (pos - start >= 3)
				return -EINVAL;
			pct = pct * 10 + buf[pos++] - '0';
		}
		if (pos == start || pct > 100 || pct * 2 < oem[i] ||
		    (i && pct * 2 < out[i - 1]))
			return -EINVAL;
		out[i] = pct * 2;
		if (i < 15 && (pos == count || buf[pos++] != ','))
			return -EINVAL;
	}
	return pos == count ? 0 : -EINVAL;
}

/* Both channels share one staging, activation and restoration cycle. */
static int parse_curve_pair(const char *buf, size_t count, u8 duties[2][16])
{
	const char *sep = memchr(buf, '/', count);
	size_t cpu_len;

	if (!sep)
		return -EINVAL;
	cpu_len = sep - buf;
	if (memchr(buf, '\n', cpu_len) ||
	    parse_channel_curve(buf, cpu_len, gx_base + 0x20, duties[0]))
		return -EINVAL;
	return parse_channel_curve(sep + 1, count - cpu_len - 1,
				   gx_base + 0x50, duties[1]);
}

/* Keep the legacy one-minute spelling used by V32 logs and tools. */
static size_t timed_curve_prefix(const char *buf, int *minutes)
{
	static const char * const prefixes[] = {
		"split-curves-60s=", "split-curves-2min=", "split-curves-3min=",
		"split-curves-4min=", "split-curves-5min=",
	};
	int i;

	for (i = 0; i < ARRAY_SIZE(prefixes); i++) {
		size_t len = str_has_prefix(buf, prefixes[i]);

		if (len) {
			*minutes = i + 1;
			return len;
		}
	}
	*minutes = 0;
	return 0;
}

/* "pulse" tests the OEM table; "inactive" touches one cell of an empty bank. */
static ssize_t fan_gpu_t1_test_store(struct device *dev, struct device_attribute *attr,
									 const char *buf, size_t count)
{
	struct wmi_device *wdev = to_wmi_device(dev);
	static const u16 addr[] = { 0x0740, 0x078e, 0x07c5, 0x07c6 };
	bool trace = sysfs_streq(buf, "split-trace");
	bool direct_gpu = trace || sysfs_streq(buf, "split-gpu-command");
	bool held_gpu = sysfs_streq(buf, "split-cpu-held-gpu");
	bool cpu_curve = held_gpu || sysfs_streq(buf, "split-profile-cpu");
	bool fixed_profile = cpu_curve || sysfs_streq(buf, "split-profile-live");
	bool live = fixed_profile || direct_gpu || sysfs_streq(buf, "split-live");
	size_t cpu_prefix = str_has_prefix(buf, "split-cpu-curve=");
	size_t gpu_prefix = str_has_prefix(buf, "split-gpu-curve=");
	int minutes;
	size_t long_prefix = timed_curve_prefix(buf, &minutes);
	size_t pair_prefix = long_prefix ? long_prefix : str_has_prefix(buf, "split-curves=");
	bool floors = str_has_prefix(buf, "split-floors=");
	bool custom = floors || cpu_prefix || gpu_prefix || pair_prefix;
	bool manual = custom || fixed_profile || sysfs_streq(buf, "split-profile-pulse");
	bool profile = manual || sysfs_streq(buf, "split-profile");
	bool early_floor = profile || sysfs_streq(buf, "split-first-floor");
	bool early = early_floor || sysfs_streq(buf, "split-first-reference");
	bool split_floor = early_floor || sysfs_streq(buf, "split-floor");
	bool respective = early || live || split_floor || sysfs_streq(buf, "split-reference");
	bool floor_test = split_floor || sysfs_streq(buf, "m4t1-floor");
	bool paired = respective || floor_test || sysfs_streq(buf, "m4t1-reference");
	bool activate = paired || sysfs_streq(buf, "m4t1-enable");
	bool both_channels = activate || sysfs_streq(buf, "m4t1-stage");
	bool stage = both_channels || sysfs_streq(buf, "gpu-stage");
	bool blank = stage || sysfs_streq(buf, "inactive");
	const u8 guard[] = { 0x1a, 0xfc, blank && !live && !manual ? 0x60 : 0x20, blank ? 0x00 : 0x04 };
	int i, ret = 0, cleanup = 0;
	u8 value, duties[2][16];
	unsigned int cpu = 0, gpu = 0;

	if (custom) {
		memcpy(duties[0], gx_base + 0x20, 16);
		memcpy(duties[1], gx_base + 0x50, 16);
	}
	if (floors) {
		char canonical[32];
		int len;

		if (sscanf(buf, "split-floors=%3u,%3u", &cpu, &gpu) != 2 ||
		    cpu > 100 || gpu > 100)
			return -EINVAL;
		len = scnprintf(canonical, sizeof(canonical), "split-floors=%u,%u", cpu, gpu);
		if ((count != len && !(count == len + 1 && buf[len] == '\n')) ||
		    memcmp(buf, canonical, len))
			return -EINVAL;
		for (i = 0; i < 16; i++) {
			duties[0][i] = max_t(u8, duties[0][i], cpu * 2);
			duties[1][i] = max_t(u8, duties[1][i], gpu * 2);
		}
	} else if (pair_prefix) {
		if (parse_curve_pair(buf + pair_prefix, count - pair_prefix, duties))
			return -EINVAL;
	} else if (custom) {
		size_t prefix = cpu_prefix + gpu_prefix;
		int channel = gpu_prefix != 0;

		if (parse_channel_curve(buf + prefix, count - prefix,
					gx_base + (channel ? 0x50 : 0x20), duties[channel]))
			return -EINVAL;
	}
	if (!blank && !sysfs_streq(buf, "pulse"))
		return -EINVAL;
	if (!mutex_trylock(&test_lock))
		return -EBUSY;
	mutex_lock(&snapshot_lock);
	if (curve_phase != IDLE || restore_needed) {
		ret = -EBUSY;
		goto out;
	}
	gpu_t1_blank = blank;
	hold_gpu_floor = held_gpu;
	custom_duties = custom;
	if (custom)
		memcpy(requested_duty, duties, sizeof(duties));
	duty_offset = (cpu_curve || cpu_prefix) ? 0x20 : 0x50;
	floor_applied = floor_test && !fixed_profile && !custom;
	split_before_table = early;
	collect_profile = profile;
	pulse_profile = manual;
	initial_profile = -1;
	profile_count = 0;
	stopped_early = false;
	WRITE_ONCE(stop_requested, false);
	session_checks = 0;
	memset(session_peak, 0, sizeof(session_peak));
	live_floor_attempts = 0;
	m4t1_split_base = 0x60;
	m4t1_return_slot = paired ? ARRAY_SIZE(m4t1_samples) - 1 : 4;
	m4t1_count = 0;
	gpu_trace_count = 0;
	active_point_count = 0;
	m4t1_verified = 0;
	curve_attempt++;
	if (long_prefix) {
		mutex_lock(&session_lock);
		last_session.attempt = curve_attempt;
		last_session.checks = 0;
		last_session.total = minutes * 6;
		mutex_unlock(&session_lock);
	}
	memset(&curve_failure, 0, sizeof(curve_failure));
	for (i = 0; i < ARRAY_SIZE(addr); i++) {
		ret = curve_read(wdev, addr[i], guard[i], &value);
		if (!ret && respective && addr[i] == 0x07c5 && (value == 0x20 || (!live && !manual && value == 0x60)))
			m4t1_split_base = value;
		else if (!ret && value != guard[i])
			ret = record_failure("gx-guard", addr[i], guard[i], value, -EBUSY);
		if (ret)
			goto out;
	}
	ret = curve_read(wdev, 0x0751, -1, &value);
	if (!ret && value != 0 && (activate || value != 0xa0))
		ret = record_failure("gx-mode", 0x0751, -1, value, -EBUSY);
	if (!ret)
		ret = verify_gx_image(wdev, blank ? 0 : 60);
	if (!ret && manual)
		ret = capture_profile_base(wdev);
	/* The full bank read can take seconds. Check again under both locks
	 * before changing the split selector or writing any table cell. */
	if (!ret && manual)
		ret = custom_temperature(wdev);
	if (!ret && manual)
		ret = check_profile_state(wdev, false);
	if (ret)
		goto out;
	WRITE_ONCE(curve_phase, STAGING);
	if (stage) {
		if (early) {
			ret = blank_write_ready(wdev);
			if (!ret)
				ret = select_m4t1_split(wdev);
		}
		if (!ret)
			ret = stage_m4t1(wdev, both_channels);
		if (!ret && activate)
			ret = pulse_m4t1(wdev, respective, live, direct_gpu, trace, minutes * 10);
		goto restore;
	}
	gpu_t1_pending = true;
	if (blank) {
		ret = write_gpu_t1(wdev, 60);
		if (!ret)
			ret = verify_gx_image(wdev, 60);
	}
	if (!ret)
		ret = write_gpu_t1(wdev, 70);
	if (!ret) {
		WRITE_ONCE(curve_phase, ACTIVE);
		mutex_unlock(&snapshot_lock);
		msleep(1000);
		mutex_lock(&snapshot_lock);
		ret = verify_gx_image(wdev, 70);
	}
	if (!ret && blank) {
		ret = write_gpu_t1(wdev, 60);
		if (!ret)
			ret = verify_gx_image(wdev, 60);
	}
restore:
	mutex_lock(&session_lock);
	live_session_wdev = NULL;
	mutex_unlock(&session_lock);
	for (i = 0; i < 3 && curve_phase != IDLE; i++)
		cleanup = restore_curves(wdev);
	if (!ret && !cleanup && activate)
		ret = sample_m4t1(wdev, m4t1_return_slot, 0);
out:
	mutex_unlock(&snapshot_lock);
	mutex_unlock(&test_lock);
	return cleanup ? cleanup : (ret ? ret : count);
}
static DEVICE_ATTR_WO(fan_gpu_t1_test);

static ssize_t fan_duty_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct wmi_device *wdev = to_wmi_device(dev);
	u8 first, second;
	int ret;

	mutex_lock(&snapshot_lock);
	ret = read_byte(wdev, 0x1804, &first);
	if (!ret)
		ret = read_byte(wdev, 0x1809, &second);
	mutex_unlock(&snapshot_lock);
	return ret ? ret : sysfs_emit(buf, "duty_1804=%u duty_1809=%u\n", first, second);
}
static DEVICE_ATTR_RO(fan_duty);
