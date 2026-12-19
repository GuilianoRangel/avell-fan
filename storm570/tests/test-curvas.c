// SPDX-License-Identifier: GPL-2.0-or-later
#include "ec-curvas.h"

static int run(const char *command)
{
	u8 before[sizeof(dev.wmi.ec)];
	memcpy(before, dev.wmi.ec, sizeof(before));
	int ret = fan_gpu_t1_test_store(&dev, NULL, command, strlen(command));
	assert(curve_phase == IDLE && !test_lock && !snapshot_lock && !session_lock);
	if (scenario == HOT)
		before[0x044f] = 75;
	if (dev.wmi.switch_after_bank)
		before[0x0751] = 0x20;
	assert(!memcmp(before, dev.wmi.ec, sizeof(before)));
	return ret;
}

int main(int argc, char **argv)
{
	int n = prepare_command(argc > 1 ? argv[1] : NULL);

	const u8 cycle[] = { 0x30, 0x20, 0xa0, 0x30 };
	/* 07c5/0741 seen before and after boot, resume and AC changes. */
	const u8 selectors[][2] = { {0x08, 0x80}, {0x08, 0}, {0, 0}, {0x40, 0} };
	for (int j = 0; j < ARRAY_SIZE(selectors); j++) {
		for (int i = 0; i < ARRAY_SIZE(cycle); i++) {
			setup(cycle[i], selectors[j][0], selectors[j][1], 0x80);
			assert(probe_custom(&dev.wmi) == -EBUSY && !dev.wmi.writes);
			assert(run(command) == -EBUSY && !dev.wmi.writes);
			assert(curve_failure.addr == 0x07c5);
		}
	}
	setup(0, 0x20, 4, 0x80);
	assert(run(command) == -EBUSY && curve_failure.addr == 0x0727 && !dev.wmi.writes);
	setup(0, 0x20, 4, 0xc0);
	dev.wmi.switch_after_bank = true;
	assert(run(command) == -EBUSY && curve_failure.addr == 0x0751 && !dev.wmi.writes);
	const u16 sensors[] = { 0x043e, 0x044f };
	for (int i = 0; i < ARRAY_SIZE(sensors); i++) {
		for (int t = 0; t <= 75; t += 75) {
			setup(0, 0x20, 4, 0xc0);
			dev.wmi.ec[sensors[i]] = t;
			assert(run(command) == -ERANGE && !dev.wmi.writes);
			assert(curve_failure.addr == sensors[i]);
		}
	}
	for (int profile = 0; profile <= 4; profile += 4) {
		for (scenario = NORMAL; scenario <= IO_ERROR; scenario++) {
			setup(0, 0x20, profile, 0xc0);
			dev.wmi.fail_after_enable = scenario == IO_ERROR;
			int ret = run(command);
			assert(dev.wmi.activations == (scenario != IO_ERROR));
			if (scenario == IO_ERROR)
				assert(ret == -EIO && curve_failure.addr == 0x07c6);
			else if (scenario == HOT)
				assert(ret == -ERANGE && curve_failure.addr == 0x044f);
			else {
				assert(ret == n && m4t1_verified == 2 && !curve_failure.operation);
				assert(last_session.checks == (scenario == STOP ? 1 : 6));
				assert(stopped_early == (scenario == STOP));
			}
		}
	}
	puts("V48 simulada. Recusas antes da escrita. T1 33/32, prazo, parada, temperatura e falha WMI com retorno integral.");
}
