// SPDX-License-Identifier: GPL-2.0-or-later
/* Exercise the V47 lock protocol with POSIX mutexes and no EC access. */
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdbool.h>
#include <stdio.h>
#include <unistd.h>

#define DEFINE_MUTEX(name) pthread_mutex_t name = PTHREAD_MUTEX_INITIALIZER
#define mutex_lock(m) assert(pthread_mutex_lock(m) == 0)
#define mutex_trylock(m) (pthread_mutex_trylock(m) == 0)
#define mutex_unlock(m) assert(pthread_mutex_unlock(m) == 0)
static DEFINE_MUTEX(test_lock);
static DEFINE_MUTEX(snapshot_lock);
static enum { IDLE, STAGING, ACTIVE, RESTORING, RECOVERY } curve_phase;
static bool restore_needed;

#include "../driver/storm570_access.h"

static void *reader(void *sensor)
{
	for (int i = 0; i < 1000; i++) {
		if (sensor) {
			assert(hwmon_lock_snapshot());
			sched_yield();
			hwmon_unlock_snapshot();
		} else {
			assert(profile_lock_idle() == 0);
			sched_yield();
			profile_unlock();
		}
	}
	return NULL;
}

int main(void)
{
	pthread_t workers[4];
	bool sensor = true;

	alarm(10);
	mutex_lock(&test_lock);
	assert(profile_lock_idle() == -EBUSY);
	mutex_lock(&snapshot_lock);
	assert(!hwmon_lock_snapshot());
	mutex_unlock(&snapshot_lock);
	mutex_unlock(&test_lock);

	for (curve_phase = STAGING; curve_phase <= RECOVERY; curve_phase++)
		assert(profile_lock_idle() == -EBUSY);
	curve_phase = IDLE;
	restore_needed = true;
	assert(profile_lock_idle() == -EBUSY);
	restore_needed = false;

	for (int i = 0; i < 4; i++)
		assert(pthread_create(&workers[i], NULL, reader, i % 2 ? &sensor : NULL) == 0);
	for (int i = 0; i < 4; i++)
		assert(pthread_join(workers[i], NULL) == 0);
	puts("V47: 4000 acessos concorrentes simulados, exclusão dos ensaios e recuperação conferidos.");
	return 0;
}
