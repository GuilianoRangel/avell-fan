// SPDX-License-Identifier: GPL-2.0-or-later
#include <linux/acpi.h>
#include <linux/dmi.h>
#include <linux/delay.h>
#include <linux/ktime.h>
#include <linux/hwmon.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/wmi.h>
#include <linux/platform_profile.h>
#include <linux/power_supply.h>
#include <linux/workqueue.h>

/* Bytes associados ao RPM em ECSpec do GCUService 5.24.51.53.
 * O formato final depende da revisão do EC. Preserve a ordem do fabricante.
 */
static const u16 addresses[] = { 0x0464, 0x0465, 0x046c, 0x046b, 0x0751 };
static DEFINE_MUTEX(snapshot_lock);

static int ec_transfer(struct wmi_device *wdev, u16 address, bool read, u8 data, u8 *value)
{
	u8 request[8] = { address & 0xff, address >> 8, data, 0, 0, read };
	struct acpi_buffer input = { sizeof(request), request };
	struct acpi_buffer output = { ACPI_ALLOCATE_BUFFER, NULL };
	union acpi_object *obj;
	acpi_status status;
	int ret = -EIO;

	status = wmidev_evaluate_method(wdev, 0, 4, &input, &output);
	obj = output.pointer;
	if (ACPI_SUCCESS(status) && obj && obj->type == ACPI_TYPE_BUFFER &&
	    obj->buffer.length >= 4 &&
	    memcmp(obj->buffer.pointer, "\xfe\xfe\xfe\xfe", 4)) {
		if (read)
			*value = obj->buffer.pointer[0];
		ret = 0;
	}
	kfree(obj);
	return ret;
}

static int read_byte(struct wmi_device *wdev, u16 address, u8 *value)
{
	return ec_transfer(wdev, address, true, 0, value);
}

/* Full fan (Uniwill): só o bit 6 de 0x0751 é controlado pelo teste. */
static DEFINE_MUTEX(test_lock);
static bool restore_needed;

#include "storm570_curves.h"

static int set_full_fan(struct wmi_device *wdev, bool enable)
{
	u8 current_mode, next, observed;
	int ret;

	ret = read_byte(wdev, 0x0751, &current_mode);
	if (ret)
		return ret;
	if (enable && current_mode != 0xa0)
		return -EBUSY;
	next = enable ? current_mode | BIT(6) : current_mode & ~BIT(6);
	if (current_mode == next)
		return 0;
	if (enable)
		restore_needed = true; /* Mesmo se a resposta da escrita falhar. */
	ret = ec_transfer(wdev, 0x0751, false, next, NULL);
	if (ret)
		return ret;
	ret = read_byte(wdev, 0x0751, &observed);
	if (ret)
		return ret;
	return observed == next ? 0 : -EIO;
}

/* Chamado com test_lock; nenhuma espera segura a trava de telemetria. */
static int restore_full_fan(struct wmi_device *wdev)
{
	int i, ret = 0;

	for (i = 0; restore_needed && i < 3; i++) {
		mutex_lock(&snapshot_lock);
		ret = set_full_fan(wdev, false);
		mutex_unlock(&snapshot_lock);
		if (!ret)
			restore_needed = false;
		else
			msleep(100);
	}
	return ret;
}

static ssize_t run_pulse(struct device *dev, const char *buf, size_t count,
			 const u8 *targets)
{
	struct wmi_device *wdev = to_wmi_device(dev);
	static const u16 guard_addr[] = { 0x0740, 0x078e, 0x07c5, 0x07c6 };
	static const u8 expected[] = { 0x1a, 0xfc, 0x20, 0x00 };
	static const u16 direct[] = { 0x1804, 0x1809 };
	u8 value;
	size_t i;
	int ret = 0, restore_ret;

	if (!sysfs_streq(buf, "pulse") && !sysfs_streq(buf, "restore"))
		return -EINVAL;
	if (!mutex_trylock(&test_lock))
		return -EBUSY;
	if (curve_phase != IDLE) {
		ret = -EBUSY;
		goto out;
	}
	if (sysfs_streq(buf, "restore") || restore_needed) {
		ret = restore_full_fan(wdev);
		if (!ret && sysfs_streq(buf, "pulse"))
			ret = -EAGAIN;
		goto out;
	}
	mutex_lock(&snapshot_lock);
	for (i = 0; i < ARRAY_SIZE(expected); i++) {
		ret = read_byte(wdev, guard_addr[i], &value);
		if (ret || value != expected[i]) {
			ret = ret ? ret : -EBUSY;
			break;
		}
	}
	/* Testes iniciais apenas em repouso: nunca reduzir o comando de base. */
	if (!ret && targets) {
		for (i = 0; i < ARRAY_SIZE(direct); i++) {
			ret = read_byte(wdev, direct[i], &value);
			if (ret || value > targets[i]) {
				ret = ret ? ret : -EBUSY;
				break;
			}
		}
	}
	if (!ret)
		ret = set_full_fan(wdev, true);
	if (!ret && targets) {
		for (i = 0; !ret && i < ARRAY_SIZE(direct); i++)
			ret = ec_transfer(wdev, direct[i], false, targets[i], NULL);
		for (i = 0; !ret && i < ARRAY_SIZE(direct); i++) {
			ret = read_byte(wdev, direct[i], &value);
			if (!ret && value != targets[i])
				ret = -EIO;
		}
	}
	mutex_unlock(&snapshot_lock);
	if (!ret)
		msleep(5000);
	restore_ret = restore_full_fan(wdev);
	if (restore_ret) {
		dev_err(dev, "fan pulse: firmware mode restoration unconfirmed\n");
		ret = restore_ret;
	}
out:
	mutex_unlock(&test_lock);
	return ret ? ret : count;
}
static ssize_t fan_pulse_store(struct device *dev, struct device_attribute *attr,
			       const char *buf, size_t count)
{
	return run_pulse(dev, buf, count, NULL);
}
static DEVICE_ATTR_WO(fan_pulse);

/* Dois percentuais decimais separados por espaço; 200 unidades = 100%. */
static ssize_t fan_percent_store(struct device *dev, struct device_attribute *attr,
				 const char *buf, size_t count)
{
	char args[16], *cursor, *field;
	u8 targets[2], percent;
	int i;

	if (!count || count >= sizeof(args) || memchr(buf, 0, count))
		return -EINVAL;
	memcpy(args, buf, count);
	args[count] = 0;
	cursor = strim(args);
	for (i = 0; i < ARRAY_SIZE(targets); i++) {
		field = strsep(&cursor, " ");
		if (!field || kstrtou8(field, 10, &percent) ||
		    percent < 50 || percent > 100)
			return -EINVAL;
		targets[i] = 2 * percent;
	}
	if (cursor)
		return -EINVAL;
	return run_pulse(dev, "pulse", count, targets);
}
static DEVICE_ATTR_WO(fan_percent);

static void storm_remove(struct wmi_device *wdev)
{
	mutex_lock(&test_lock);
	mutex_lock(&snapshot_lock);
	if (restore_curves(wdev))
		dev_err(&wdev->dev, "curve restoration failed on removal\n");
	mutex_unlock(&snapshot_lock);
	if (restore_full_fan(wdev))
		dev_err(&wdev->dev, "fan pulse: restoration failed on removal\n");
	mutex_unlock(&test_lock);
}

static ssize_t fan_snapshot_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	u8 values[ARRAY_SIZE(addresses)];
	int ret = 0;
	size_t i;

	mutex_lock(&snapshot_lock);
	for (i = 0; i < ARRAY_SIZE(addresses); i++) {
		ret = read_byte(to_wmi_device(dev), addresses[i], &values[i]);
		if (ret)
			break;
	}
	mutex_unlock(&snapshot_lock);
	if (ret)
		return ret;
	return sysfs_emit(buf, "main_bytes=%02x,%02x second_bytes=%02x,%02x mode=%02x\n",
			  values[0], values[1], values[2], values[3], values[4]);
}
static DEVICE_ATTR_RO(fan_snapshot);

/* Compare o mapa OEM com o usado em uniwill-acpi.c no mesmo ciclo. */
static ssize_t fan2_candidates_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct wmi_device *wdev = to_wmi_device(dev);
	u8 high, oem_low, uniwill_low, check;
	int ret;

	mutex_lock(&snapshot_lock);
	ret = read_byte(wdev, 0x046c, &high);
	if (!ret)
		ret = read_byte(wdev, 0x046b, &oem_low);
	if (!ret)
		ret = read_byte(wdev, 0x046d, &uniwill_low);
	if (!ret)
		ret = read_byte(wdev, 0x046c, &check);
	mutex_unlock(&snapshot_lock);
	if (ret)
		return ret;
	return sysfs_emit(buf, "high=%02x low_046b=%02x low_046d=%02x high_after=%02x\n",
			  high, oem_low, uniwill_low, check);
}
static DEVICE_ATTR_RO(fan2_candidates);

/* Campos consultados pelo backend Uniwill antes de selecionar o controle. */
static ssize_t fan_capabilities_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct wmi_device *wdev = to_wmi_device(dev);
	u8 model, status;
	int ret;

	mutex_lock(&snapshot_lock);
	ret = read_byte(wdev, 0x0740, &model);
	if (!ret)
		ret = read_byte(wdev, 0x078e, &status);
	mutex_unlock(&snapshot_lock);
	if (ret)
		return ret;
	return sysfs_emit(buf, "model_0740=%02x status_078e=%02x bit6=%u\n",
			  model, status, !!(status & BIT(6)));
}
static DEVICE_ATTR_RO(fan_capabilities);

/* Estado que deve ser preservado antes de experimentar curvas próprias. */
static ssize_t fan_control_state_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	static const u16 ctrl[] = { 0x0751, 0x07c5, 0x07c6, 0x1804, 0x1809 };
	struct wmi_device *wdev = to_wmi_device(dev);
	u8 flags[ARRAY_SIZE(ctrl)], tables[6][16];
	size_t i, row;
	ssize_t len;
	int ret;

	mutex_lock(&snapshot_lock);
	for (i = 0; i < ARRAY_SIZE(ctrl); i++) {
		ret = read_byte(wdev, ctrl[i], &flags[i]);
		if (ret)
			goto unlock;
	}
	for (row = 0; row < ARRAY_SIZE(tables); row++) {
		for (i = 0; i < ARRAY_SIZE(tables[row]); i++) {
			ret = read_byte(wdev, 0x0f00 + row * 16 + i, &tables[row][i]);
			if (ret)
				goto unlock;
		}
	}
unlock:
	mutex_unlock(&snapshot_lock);
	if (ret)
		return ret;
	len = sysfs_emit(buf, "mode_0751=%02x split_07c5=%02x enable_07c6=%02x direct_1804=%02x direct_1809=%02x\n",
			 flags[0], flags[1], flags[2], flags[3], flags[4]);
	for (row = 0; row < ARRAY_SIZE(tables); row++)
		len += sysfs_emit_at(buf, len, "%04zx: %16ph\n", 0x0f00 + row * 16, tables[row]);
	return len;
}
static DEVICE_ATTR_RO(fan_control_state);

/* Sample the native profile while the firmware owns the fans. */
static ssize_t fan_profile_state_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	static const u16 regs[] = { 0x0751, 0x07c5, 0x07c6, 0x0741, 0x0727, 0x0751 };
	u8 values[ARRAY_SIZE(regs)];
	int ret = -EBUSY;
	size_t i;

	if (!mutex_trylock(&test_lock))
		return -EBUSY;
	mutex_lock(&snapshot_lock);
	if (curve_phase != IDLE || restore_needed)
		goto unlock;
	for (i = 0; i < ARRAY_SIZE(regs); i++) {
		ret = read_byte(to_wmi_device(dev), regs[i], &values[i]);
		if (ret)
			goto unlock;
	}
	if (values[0] != values[ARRAY_SIZE(regs) - 1])
		ret = -EAGAIN;
unlock:
	mutex_unlock(&snapshot_lock);
	mutex_unlock(&test_lock);
	if (ret)
		return ret;
	return sysfs_emit(buf, "mode_0751=%02x split_07c5=%02x enable_07c6=%02x profile_0741=%02x flags_0727=%02x\n",
			  values[0], values[1], values[2], values[3], values[4]);
}
static DEVICE_ATTR_RO(fan_profile_state);

/* A completed store has already released the flag, even if the writer exits. */
static ssize_t fan_custom_probe_store(struct device *dev, struct device_attribute *attr,
				      const char *buf, size_t count)
{
	struct wmi_device *wdev = to_wmi_device(dev);
	int i, ret, cleanup = 0;

	if (!sysfs_streq(buf, "probe"))
		return -EINVAL;
	if (!dmi_match(DMI_PRODUCT_SKU, "NB004703") ||
	    !dmi_match(DMI_EC_FIRMWARE_RELEASE, "1.14"))
		return -ENODEV;
	if (!mutex_trylock(&test_lock))
		return -EBUSY;
	mutex_lock(&snapshot_lock);
	if (curve_phase != IDLE || restore_needed) {
		ret = -EBUSY;
		goto out;
	}
	memset(&custom_trial, 0, sizeof(custom_trial));
	custom_trial.attempt = ++curve_attempt;
	memset(&curve_failure, 0, sizeof(curve_failure));
	ret = probe_custom(wdev);
	for (i = 0; i < 3 && custom_trial.pending; i++)
		cleanup = restore_curves(wdev);
out:
	mutex_unlock(&snapshot_lock);
	mutex_unlock(&test_lock);
	return cleanup ? cleanup : (ret ? ret : count);
}

static ssize_t fan_custom_probe_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	static const char * const steps[] = { "before", "first", "last", "return" };
	ssize_t len;
	int i;

	mutex_lock(&snapshot_lock);
	len = sysfs_emit(buf, "attempt=%u 0751 07c5 07c6 0741 0727 (hex)\n", custom_trial.attempt);
	for (i = 0; i < CUSTOM_STEPS; i++)
		if (custom_trial.valid[i])
			len += sysfs_emit_at(buf, len, "%s %5ph\n", steps[i], custom_trial.rows[i]);
	len += sysfs_emit_at(buf, len, "active_bank_zero=%u returned=%u\n",
			     custom_trial.active_zero, custom_trial.returned);
	mutex_unlock(&snapshot_lock);
	return len;
}
static DEVICE_ATTR_RW(fan_custom_probe);

static struct attribute *storm_attrs[] = {
	&dev_attr_fan_custom_probe.attr,
	&dev_attr_fan_profile_state.attr,
	&dev_attr_fan_gpu_t1_test.attr,
	&dev_attr_fan_m4t1_samples.attr,
	&dev_attr_fan_curve_phase.attr,
	&dev_attr_fan_session.attr,
	&dev_attr_fan_session_stop.attr,
	&dev_attr_fan_curve_error.attr,
	&dev_attr_fan_curve_test.attr,
	&dev_attr_fan_duty.attr,
	&dev_attr_fan_pulse.attr,
	&dev_attr_fan_percent.attr,
	&dev_attr_fan_control_state.attr,
	&dev_attr_fan_capabilities.attr,
	&dev_attr_fan_snapshot.attr,
	&dev_attr_fan2_candidates.attr,
	NULL
};
static const struct attribute_group storm_group = { .attrs = storm_attrs };

static int storm_hwmon_read(struct device *dev, enum hwmon_sensor_types type,
			    u32 attr, int channel, long *val)
{
	struct wmi_device *wdev = dev_get_drvdata(dev);
	int index, ret = 0;
	u8 raw = 0;

	if (channel < 0 || channel > 1)
		return -EOPNOTSUPP;
	if (type == hwmon_temp && attr == hwmon_temp_input)
		index = 3 + channel;
	else if (type == hwmon_pwm && attr == hwmon_pwm_input)
		index = 5 + channel;
	else
		return -EOPNOTSUPP;

	if (mutex_trylock(&snapshot_lock)) {
		ret = read_byte(wdev, sample_addr[index], &raw);
		mutex_unlock(&snapshot_lock);
	} else {
		mutex_lock(&session_lock);
		if (live_session_wdev == wdev)
			raw = last_session.row[index];
		else
			ret = -EAGAIN;
		mutex_unlock(&session_lock);
	}
	if (ret)
		return ret;
	if (type == hwmon_temp) {
		if (raw == 0xff)
			return -ENODATA;
		*val = raw * 1000;
	} else {
		if (raw > 200)
			return -ENODATA;
		*val = DIV_ROUND_CLOSEST(raw * 255, 200);
	}
	return 0;
}

static int storm_hwmon_label(struct device *dev, enum hwmon_sensor_types type,
			     u32 attr, int channel, const char **str)
{
	if (type != hwmon_temp || attr != hwmon_temp_label || channel < 0 || channel > 1)
		return -EOPNOTSUPP;
	*str = channel ? "GPU" : "CPU";
	return 0;
}

static const struct hwmon_ops storm_hwmon_ops = {
	.visible = 0444,
	.read = storm_hwmon_read,
	.read_string = storm_hwmon_label,
};

static const struct hwmon_channel_info * const storm_hwmon_channels[] = {
	HWMON_CHANNEL_INFO(temp, HWMON_T_INPUT | HWMON_T_LABEL, HWMON_T_INPUT | HWMON_T_LABEL),
	HWMON_CHANNEL_INFO(pwm, HWMON_PWM_INPUT, HWMON_PWM_INPUT),
	NULL
};

static const struct hwmon_chip_info storm_hwmon_info = {
	.ops = &storm_hwmon_ops,
	.info = storm_hwmon_channels,
};

/* Opt-in while validating the platform-profile interface on EC 1.14. */
static bool perfis_nativos;
module_param(perfis_nativos, bool, 0444);
MODULE_PARM_DESC(perfis_nativos, "Expose the three native performance modes");

/* Only the notebook's AC adapter can authorize a Turbo request. */
static int storm_ac_online(void)
{
	struct power_supply *ac = power_supply_get_by_name("AC0");
	union power_supply_propval online;
	int ret;

	if (!ac)
		return -ENODEV;
	ret = power_supply_get_property(ac, POWER_SUPPLY_PROP_ONLINE, &online);
	power_supply_put(ac);
	return ret ? ret : online.intval;
}

#include "storm570_profiles.h"

struct storm_profiles {
	struct wmi_device *wdev;
	struct device *classdev;
	struct delayed_work poll;
	enum platform_profile_option last;
};

static int profile_choices(void *data, unsigned long *choices)
{
	size_t i;

	for (i = 0; i < ARRAY_SIZE(native_modes); i++)
		set_bit(native_modes[i].profile, choices);
	return 0;
}

static int profile_lock_idle(void)
{
	if (!mutex_trylock(&test_lock))
		return -EBUSY;
	if (curve_phase != IDLE || restore_needed) {
		mutex_unlock(&test_lock);
		return -EBUSY;
	}
	mutex_lock(&snapshot_lock);
	return 0;
}

static int profile_get(struct device *dev, enum platform_profile_option *profile)
{
	struct storm_profiles *ctx = dev_get_drvdata(dev);
	u8 mode;
	int ret = profile_lock_idle();

	if (ret)
		return ret;
	ret = read_byte(ctx->wdev, 0x0751, &mode);
	if (!ret)
		*profile = mode_profile(mode);
	mutex_unlock(&snapshot_lock);
	mutex_unlock(&test_lock);
	return ret;
}

static int profile_set(struct device *dev, enum platform_profile_option profile)
{
	struct storm_profiles *ctx = dev_get_drvdata(dev);
	int ret = profile_lock_idle();

	if (ret)
		return ret;
	ret = select_native_mode(ctx->wdev, profile);
	mutex_unlock(&snapshot_lock);
	mutex_unlock(&test_lock);
	return ret;
}

static const struct platform_profile_ops profile_ops = {
	.probe = profile_choices,
	.profile_get = profile_get,
	.profile_set = profile_set,
};

/* The button already cycles the EC. Publish changes; never cycle it again. */
static void profile_poll(struct work_struct *work)
{
	struct storm_profiles *ctx = container_of(to_delayed_work(work), struct storm_profiles, poll);
	enum platform_profile_option profile;

	if (!profile_get(ctx->classdev, &profile) && profile != ctx->last) {
		ctx->last = profile;
		platform_profile_notify(ctx->classdev);
	}
	queue_delayed_work(system_freezable_power_efficient_wq, &ctx->poll, 2 * HZ);
}

static void stop_profile_poll(void *data)
{
	struct storm_profiles *ctx = data;

	disable_delayed_work_sync(&ctx->poll);
}

static int register_profiles(struct wmi_device *wdev)
{
	struct storm_profiles *ctx;

	if (!dmi_match(DMI_PRODUCT_SKU, "NB004703") ||
	    !dmi_match(DMI_EC_FIRMWARE_RELEASE, "1.14"))
		return -ENODEV;
	ctx = devm_kzalloc(&wdev->dev, sizeof(*ctx), GFP_KERNEL);
	if (!ctx)
		return -ENOMEM;
	ctx->wdev = wdev;
	ctx->last = PLATFORM_PROFILE_LAST;
	INIT_DELAYED_WORK(&ctx->poll, profile_poll);
	ctx->classdev = devm_platform_profile_register(&wdev->dev, "avell-storm570",
						      ctx, &profile_ops);
	if (IS_ERR(ctx->classdev))
		return PTR_ERR(ctx->classdev);
	queue_delayed_work(system_freezable_power_efficient_wq, &ctx->poll, 2 * HZ);
	return devm_add_action_or_reset(&wdev->dev, stop_profile_poll, ctx);
}

static int storm_probe(struct wmi_device *wdev, const void *context)
{
	struct device *hwmon;
	int ret;

	if (!dmi_match(DMI_SYS_VENDOR, "Avell") ||
	    !dmi_match(DMI_PRODUCT_NAME, "570 TI") ||
	    !dmi_match(DMI_BOARD_NAME, "STORM 570 TI"))
		return -ENODEV;
	ret = devm_device_add_group(&wdev->dev, &storm_group);
	if (ret)
		return ret;
	hwmon = devm_hwmon_device_register_with_info(&wdev->dev, "avell570", wdev,
						     &storm_hwmon_info, NULL);
	if (IS_ERR(hwmon))
		return PTR_ERR(hwmon);
	return perfis_nativos ? register_profiles(wdev) : 0;
}

static const struct wmi_device_id storm_ids[] = {
	{ "ABBC0F6F-8EA1-11D1-00A0-C90629100000", NULL },
	{}
};

static struct wmi_driver storm_driver = {
	.driver.name = "storm570_wmi",
	.id_table = storm_ids,
	.probe = storm_probe,
	.remove = storm_remove,
	.no_singleton = true,
};
module_wmi_driver(storm_driver);
MODULE_DESCRIPTION("Avell STORM 570 TI fan telemetry and bounded full-fan test");
MODULE_VERSION("46");
MODULE_LICENSE("GPL");
