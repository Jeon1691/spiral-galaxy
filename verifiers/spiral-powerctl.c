// SPDX-License-Identifier: GPL-2.0-only
/*
 * Minimal static reboot/poweroff utility for SpiralGalaxy Debian chroots
 * running under fail-closed initramfs PID 1 (without systemd/sysvinit).
 *
 * Invoke as `spiral-reboot` / `reboot` for RB_AUTOBOOT, or as
 * `spiral-poweroff` / `poweroff` / `halt` (or with `-p` / `--poweroff`)
 * for RB_POWER_OFF. Always flushes filesystems before issuing reboot(2).
 */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE
#include <stdio.h>
#include <string.h>
#include <sys/reboot.h>
#include <time.h>
#include <unistd.h>

int main(int argc, char **argv)
{
	int cmd = RB_AUTOBOOT;
	const char *path = (argc > 0 && argv[0]) ? argv[0] : "spiral-reboot";
	const char *slash = strrchr(path, '/');
	const char *prog = slash ? slash + 1 : path;
	struct timespec flush_delay = { 0, 200000000L };

	if (strstr(prog, "poweroff") || strstr(prog, "halt") ||
	    (argc > 1 && (!strcmp(argv[1], "-p") || !strcmp(argv[1], "--poweroff")))) {
		cmd = RB_POWER_OFF;
	}

	sync();
	nanosleep(&flush_delay, NULL);
	sync();

	if (reboot(cmd) != 0) {
		perror("reboot");
		return 1;
	}
	return 0;
}
