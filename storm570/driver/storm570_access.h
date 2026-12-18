/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Queue short native operations (button poll, platform profiles, diagnostic
 * profile snapshot and hwmon). Long fan tests never take native_lock.
 * Order: native_lock -> test_lock (try only) -> snapshot_lock.
 * Notify the platform core only after releasing all three locks.
 */
static DEFINE_MUTEX(native_lock);

static int profile_lock_idle(void)
{
	mutex_lock(&native_lock);
	if (!mutex_trylock(&test_lock))
		goto busy;
	if (curve_phase != IDLE || restore_needed) {
		mutex_unlock(&test_lock);
		goto busy;
	}
	mutex_lock(&snapshot_lock);
	return 0;
busy:
	mutex_unlock(&native_lock);
	return -EBUSY;
}

static void profile_unlock(void)
{
	mutex_unlock(&snapshot_lock);
	mutex_unlock(&test_lock);
	mutex_unlock(&native_lock);
}

/* A long test may own snapshot_lock. In that case use the session sample. */
static bool hwmon_lock_snapshot(void)
{
	mutex_lock(&native_lock);
	if (mutex_trylock(&snapshot_lock))
		return true;
	mutex_unlock(&native_lock);
	return false;
}

static void hwmon_unlock_snapshot(void)
{
	mutex_unlock(&snapshot_lock);
	mutex_unlock(&native_lock);
}
