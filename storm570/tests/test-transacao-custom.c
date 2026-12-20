// SPDX-License-Identifier: GPL-2.0-or-later
/* Hypotheses only. This model is confined to a memory-backed EC in userspace.
 * The outer Office/Custom transaction is NOT a feature of the kernel driver. */
#include "ec-curvas.h"

enum { MODE = 0x0751, FLAGS = 0x0727, BANK = 0x0f00 };
enum fixture { GX, LINUX, V47, V48, FIXTURES };
enum order { FLAG_FIRST, MODE_FIRST };

struct image {
	u8 mode, flags, split, enable, profile;
	u8 bank[sizeof(gx_base)];
};

struct transaction {
	struct image state[3]; /* Office, intermediate, Custom */
	u16 reg[2];
	unsigned int depth;
	bool uncertain;
};

static struct wmi_device *const w = &dev.wmi;
static u8 original[sizeof(dev.wmi.ec)];

static struct image snapshot(void)
{
	struct image s = {
		w->ec[MODE], w->ec[FLAGS], w->ec[0x07c5], w->ec[0x07c6], w->ec[0x0741], {0}
	};
	memcpy(s.bank, w->ec + BANK, sizeof(s.bank));
	return s;
}

static bool matches(const struct image *expected_state)
{
	struct image s = snapshot();
	return !memcmp(&s, expected_state, sizeof(s));
}

/* Simplified PMSC classification for these four pairs only. */
static unsigned int pmsc(void)
{
	if (w->ec[FLAGS] & BIT(6))
		return 3;
	return w->ec[MODE] & BIT(7) ? 0 : 1;
}

static void prepare(struct transaction *tx, enum fixture fixture, enum order order)
{
	static const u8 split[FIXTURES] = { [GX] = 0x20, [LINUX] = 0x20, [V47] = 0x08, [V48] = 0x08 };
	static const u8 profile[FIXTURES] = { [GX] = 1, [LINUX] = 4, [V47] = 0x80, [V48] = 0 };
	setup(0xa0, split[fixture], profile[fixture], 0x80);
	if (fixture == GX) {
		/* Canary contents, not a claim about the active GX curve. */
		w->ec[0x07c6] = 4;
		for (size_t i = 0; i < sizeof(gx_base); i++)
			w->ec[BANK + i] = i + 1;
	}
	memcpy(original, w->ec, sizeof(original));
	memset(&curve_failure, 0, sizeof(curve_failure));
	scenario = NORMAL;
	*tx = (struct transaction){0};
	tx->state[0] = snapshot();
	tx->state[1] = tx->state[0];
	if (order == FLAG_FIRST) {
		tx->reg[0] = FLAGS;
		tx->reg[1] = MODE;
		tx->state[1].flags |= BIT(6);
	} else {
		tx->reg[0] = MODE;
		tx->reg[1] = FLAGS;
		tx->state[1].mode = 0;
	}
	tx->state[2] = tx->state[0];
	tx->state[2].mode = 0;
	tx->state[2].flags |= BIT(6);
}

static int change(struct transaction *tx, bool entering)
{
	if (curve_phase != IDLE || restore_needed || !matches(&tx->state[tx->depth]))
		return -EBUSY;
	if (entering) {
		int status = custom_temperature(w);
		if (status)
			return status;
	}
	unsigned int next = entering ? tx->depth + 1 : tx->depth - 1;
	assert(next < ARRAY_SIZE(tx->state));
	u16 reg = tx->reg[entering ? tx->depth : next];
	u8 value = reg == MODE ? tx->state[next].mode : tx->state[next].flags;

	/* A transport error does not tell us whether the byte changed. Keep
	 * both possible states until an independent read confirms ownership. */
	if (entering)
		tx->depth++;
	tx->uncertain = true;
	mutex_lock(&test_lock);
	mutex_lock(&snapshot_lock);
	w->allow_pair = true;
	int ret = checked_write(w, reg, value);
	w->allow_pair = false;
	mutex_unlock(&snapshot_lock);
	mutex_unlock(&test_lock);
	if (ret || !matches(&tx->state[next]))
		return ret ? ret : -EIO;
	tx->depth = next;
	tx->uncertain = false;
	return 0;
}

static int enter(struct transaction *tx)
{
	if (tx->depth || tx->uncertain)
		return -EBUSY;
	int ret = change(tx, true);
	if (ret)
		return ret;
	assert(pmsc() == (tx->reg[0] == FLAGS ? 3 : 1));
	ret = change(tx, true);
	if (!ret)
		assert(pmsc() == 3);
	return ret;
}

/* Undo only owned bytes in reverse order. Never force a saved image over
 * someone else's profile or release Custom with inner recovery pending. */
static int leave(struct transaction *tx)
{
	if (curve_phase != IDLE || restore_needed)
		return -EBUSY;
	if (tx->uncertain) {
		assert(tx->depth);
		if (matches(&tx->state[tx->depth - 1]))
			tx->depth--;
		else if (!matches(&tx->state[tx->depth]))
			return -EBUSY;
		tx->uncertain = false;
	}
	while (tx->depth) {
		int ret = change(tx, false);
		if (ret)
			return ret;
		if (tx->depth == 1)
			assert(pmsc() == (tx->reg[0] == FLAGS ? 3 : 1));
	}
	return matches(&tx->state[0]) ? 0 : -EBUSY;
}

static int cycle(struct transaction *tx, bool curves)
{
	/* A rejected request must never clean up the previous transaction. */
	if (tx->depth || tx->uncertain)
		return -EBUSY;
	int ret = enter(tx);
	if (!ret && curves) {
		ret = fan_gpu_t1_test_store(&dev, NULL, command, strlen(command));
		if (ret > 0) {
			assert((size_t)ret == strlen(command));
			ret = 0;
		}
	}
	for (int i = 0; i < 3; i++) {
		int cleanup = leave(tx);
		if (!cleanup)
			return ret;
		if (cleanup != -EIO)
			return cleanup;
		ret = cleanup;
	}
	return -EIO;
}

static void recovered(struct transaction *tx)
{
	assert(!tx->depth && !tx->uncertain && !w->allow_pair && !w->fail_read);
	assert(curve_phase == IDLE && !restore_needed && !test_lock && !snapshot_lock && !session_lock);
	assert(!gpu_stage_pending && !m4t1_split_pending && !m4t1_enable_pending && !profile_pending);
	for (size_t i = 0; i < ARRAY_SIZE(gpu_stage_dirty); i++)
		assert(!gpu_stage_dirty[i]);
	unsigned int transfers = w->transfers;
	assert(!leave(tx) && transfers == w->transfers); /* idempotence */
	assert(!memcmp(original, w->ec, sizeof(original)));
	assert(pmsc() == 0);
}

static unsigned int sweep(enum fixture fixture, enum order order)
{
	struct transaction tx;
	bool curves = fixture == LINUX;
	prepare(&tx, fixture, order);
	assert(probe_custom(w) == -EBUSY && !w->transfers);
	prepare(&tx, fixture, order);
	assert(!cycle(&tx, curves));
	assert(w->steps == 4 && w->path[0] == tx.reg[0] && w->path[1] == tx.reg[1]);
	assert(w->path[2] == tx.reg[1] && w->path[3] == tx.reg[0]);
	if (curves)
		assert(w->activations == 1 && m4t1_verified == 2 && last_session.checks == 6);
	else
		assert(!w->activations && w->writes == 4);
	recovered(&tx);

	unsigned int length = w->transfers;
	assert(length == (curves ? 196u : 4u));
	for (unsigned int n = 1; n <= length; n++) {
		for (enum fault fault = BEFORE; fault <= READBACK; fault++) {
			prepare(&tx, fixture, order);
			w->inject_at = n;
			w->fault = fault;
			int ret = cycle(&tx, curves);
			/* Inner restoration may succeed on retry, with the first error recorded. */
			assert(w->hits == 1 && curve_failure.error == -EIO);
			assert(ret == -EIO || (!ret && curve_failure.phase == RESTORING));
			if (n <= 2)
				assert(!w->activations && w->transfers <= 4);
			recovered(&tx);
		}
	}
	return length * 4;
}

static void persistent_failures(enum order order)
{
	struct transaction tx;
	/* From the second entry write onwards, an outage leaves at least
	 * one byte owned. A new cycle must not replace the recovery state. */
	for (unsigned int step = 2; step <= 4; step++) {
		prepare(&tx, LINUX, order);
		w->inject_at = step;
		w->fault = BEFORE;
		w->persistent = true;
		assert(cycle(&tx, false) == -EIO && w->hits >= 3);
		assert(tx.depth && tx.uncertain && !matches(&tx.state[0]));
		unsigned int attempts = w->transfers;
		assert(enter(&tx) == -EBUSY && w->transfers == attempts);
		w->persistent = false;
		assert(cycle(&tx, true) == -EBUSY && tx.uncertain && w->transfers == attempts);
		assert(!leave(&tx));
		recovered(&tx);
	}

	/* Fail continuously when the driver tries to release the active
	 * profile. Only its own restore handler may clear the active bank. */
	prepare(&tx, LINUX, order);
	assert(!cycle(&tx, true));
	unsigned int release = w->activation_at + 1;
	prepare(&tx, LINUX, order);
	w->inject_at = release;
	w->fault = BEFORE;
	w->persistent = true;
	assert(cycle(&tx, true) == -EBUSY && curve_phase == RECOVERY);
	assert(w->hits == 3 && w->steps == 2 && tx.depth == 2);
	assert(w->ec[0x0741] == 1 && w->ec[0x07c6] == 4);
	assert(!memcmp(w->ec + BANK, expected, sizeof(expected)));
	assert(leave(&tx) == -EBUSY && enter(&tx) == -EBUSY);
	w->persistent = false;
	assert(fan_curve_test_store(&dev, NULL, "restore", 7) == 7);
	assert(matches(&tx.state[2]) && !leave(&tx));
	recovered(&tx);
}

static void interruptions(enum order order)
{
	struct transaction tx;
	for (enum fixture f = GX; f < FIXTURES; f++) {
		if (f == LINUX)
			continue;
		/* Even after reaching 00/c0, these bases do not permit curve staging. */
		prepare(&tx, f, order);
		assert(cycle(&tx, true) == -EBUSY && !w->activations && w->writes == 4);
		recovered(&tx);
	}

	/* Abort between the two entry writes on either missing or hot sensor. */
	prepare(&tx, LINUX, order);
	assert(!change(&tx, true));
	w->fail_read = true;
	assert(change(&tx, true) == -EIO && w->writes == 1);
	assert(!leave(&tx));
	recovered(&tx);

	prepare(&tx, LINUX, order);
	assert(!change(&tx, true));
	w->ec[0x043e] = 75;
	assert(change(&tx, true) == -ERANGE && w->writes == 1);
	assert(!leave(&tx));
	original[0x043e] = 75; /* A sensor reading must not be restored. */
	recovered(&tx);

	prepare(&tx, LINUX, order);
	scenario = HOT;
	assert(cycle(&tx, true) == -ERANGE && w->activations == 1);
	original[0x044f] = 75;
	recovered(&tx);

	prepare(&tx, LINUX, order);
	scenario = STOP;
	assert(!cycle(&tx, true) && stopped_early && last_session.checks == 1);
	recovered(&tx);
}

static void foreign_changes(enum order order)
{
	struct transaction tx;
	const u16 guards[] = { MODE, FLAGS, 0x07c5, 0x07c6, 0x0741, BANK, BANK + 95 };
	for (size_t i = 0; i < ARRAY_SIZE(guards); i++) {
		u16 addr = guards[i];
		prepare(&tx, LINUX, order);
		w->ec[addr] ^= 1;
		assert(enter(&tx) == -EBUSY && !w->transfers);
		w->ec[addr] ^= 1;
		assert(!enter(&tx));

		/* Lost acknowledgement on exit, then a third party changes
		 * a byte. Do not retry based on stale ownership. */
		w->inject_at = 3;
		w->fault = AFTER;
		assert(leave(&tx) == -EIO && tx.uncertain);
		u8 saved = w->ec[addr];
		w->ec[addr] ^= 1;
		assert(leave(&tx) == -EBUSY && w->transfers == 3);
		assert(w->ec[addr] == (saved ^ 1) && tx.uncertain);
		w->ec[addr] = saved; /* The other writer releases its change. */
		assert(!leave(&tx));
		recovered(&tx);
	}
}

int main(void)
{
	prepare_command(NULL);
	unsigned int count = 0;
	for (enum order order = FLAG_FIRST; order <= MODE_FIRST; order++) {
		for (enum fixture f = GX; f < FIXTURES; f++)
			count += sweep(f, order);
		persistent_failures(order);
		interruptions(order);
		foreign_changes(order);
		printf("%s: entrada, saída, parada, calor, conflito e recuperação confirmados.\n",
		       order == FLAG_FIRST ? "Via a0/c0 (Custom)" : "Via 00/80 (Game)");
	}
	printf("Custom simulado: %u falhas isoladas com retorno integral.\n", count);
}
