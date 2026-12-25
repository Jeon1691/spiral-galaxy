// SPDX-License-Identifier: GPL-2.0-only
/*
 * Atomic fail-closed A/B rootfs OTA slot state machine for SpiralGalaxy.
 *
 * State file format (stored inside bounded persistent overlay state partition):
 *   ACTIVE_SLOT=a|b
 *   PENDING_SLOT=none|a|b
 *   TRIAL_LEFT=0..3
 *   GENERATION=<u64>
 *   PENDING_GENERATION=<u64>
 *
 * Commands:
 *   spiral-ota-slot status  <state_file>
 *   spiral-ota-slot select  <state_file>
 *   spiral-ota-slot stage   <state_file> <slot:a|b> <generation> [trials:1..3]
 *   spiral-ota-slot confirm <state_file>
 *
 * Fail-closed guarantees:
 * - Missing state file defaults cleanly to ACTIVE_SLOT=a, PENDING_SLOT=none.
 * - `stage` rejects anti-rollback/downgrade (generation <= current) and staging onto active slot.
 * - `select` decrements TRIAL_LEFT atomically BEFORE mounting a trial slot; when TRIAL_LEFT
 *   reaches 0 on a subsequent unconfirmed boot, `select` clears PENDING_SLOT and automatically
 *   rolls back to ACTIVE_SLOT.
 * - Every mutation writes `<state_file>.tmp`, fsyncs, and atomically renames into place.
 */
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

struct ota_state {
	char active;           /* 'a' or 'b' */
	char pending;          /* 0 (none), 'a', or 'b' */
	unsigned int trial;    /* 0..3 */
	uint64_t generation;
	uint64_t pending_gen;
};

static bool parse_slot(const char *s, char *out, bool allow_none)
{
	if (!strcmp(s, "a")) {
		*out = 'a';
		return true;
	}
	if (!strcmp(s, "b")) {
		*out = 'b';
		return true;
	}
	if (allow_none && !strcmp(s, "none")) {
		*out = 0;
		return true;
	}
	return false;
}

static bool parse_u64(const char *s, uint64_t *out)
{
	char *end = NULL;
	unsigned long long v;

	if (!s || !*s || *s == '-')
		return false;
	errno = 0;
	v = strtoull(s, &end, 10);
	if (errno != 0 || !end || *end != '\0')
		return false;
	*out = (uint64_t)v;
	return true;
}

static int load_state(const char *path, struct ota_state *st)
{
	FILE *f;
	char line[256];

	st->active = 'a';
	st->pending = 0;
	st->trial = 0;
	st->generation = 1;
	st->pending_gen = 0;

	f = fopen(path, "r");
	if (!f) {
		if (errno == ENOENT)
			return 0;
		return -1;
	}

	while (fgets(line, sizeof(line), f)) {
		size_t n = strlen(line);
		char *eq;

		while (n > 0 && (line[n - 1] == '\n' || line[n - 1] == '\r'))
			line[--n] = '\0';
		if (n == 0 || line[0] == '#')
			continue;
		eq = strchr(line, '=');
		if (!eq) {
			fclose(f);
			return -1;
		}
		*eq = '\0';
		const char *k = line;
		const char *v = eq + 1;
		uint64_t num = 0;

		if (!strcmp(k, "ACTIVE_SLOT")) {
			if (!parse_slot(v, &st->active, false)) {
				fclose(f);
				return -1;
			}
		} else if (!strcmp(k, "PENDING_SLOT")) {
			if (!parse_slot(v, &st->pending, true)) {
				fclose(f);
				return -1;
			}
		} else if (!strcmp(k, "TRIAL_LEFT")) {
			if (!parse_u64(v, &num) || num > 3) {
				fclose(f);
				return -1;
			}
			st->trial = (unsigned int)num;
		} else if (!strcmp(k, "GENERATION")) {
			if (!parse_u64(v, &st->generation)) {
				fclose(f);
				return -1;
			}
		} else if (!strcmp(k, "PENDING_GENERATION")) {
			if (!parse_u64(v, &st->pending_gen)) {
				fclose(f);
				return -1;
			}
		}
	}

	fclose(f);
	return 0;
}

static int save_state_atomic(const char *path, const struct ota_state *st)
{
	char tmp[PATH_MAX];
	int fd;
	FILE *f;

	if (snprintf(tmp, sizeof(tmp), "%s.tmp", path) >= (int)sizeof(tmp))
		return -1;

	fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0600);
	if (fd < 0)
		return -1;

	f = fdopen(fd, "w");
	if (!f) {
		close(fd);
		unlink(tmp);
		return -1;
	}

	if (fprintf(f,
		    "ACTIVE_SLOT=%c\n"
		    "PENDING_SLOT=%s\n"
		    "TRIAL_LEFT=%u\n"
		    "GENERATION=%" PRIu64 "\n"
		    "PENDING_GENERATION=%" PRIu64 "\n",
		    st->active,
		    st->pending == 'a' ? "a" : (st->pending == 'b' ? "b" : "none"),
		    st->trial,
		    st->generation,
		    st->pending_gen) < 0 ||
	    fflush(f) != 0 || fsync(fd) != 0) {
		fclose(f);
		unlink(tmp);
		return -1;
	}
	if (fclose(f) != 0) {
		unlink(tmp);
		return -1;
	}
	if (rename(tmp, path) != 0) {
		unlink(tmp);
		return -1;
	}
	return 0;
}

static void print_status(const struct ota_state *st)
{
	printf("ACTIVE_SLOT=%c PENDING_SLOT=%s TRIAL_LEFT=%u GENERATION=%" PRIu64 " PENDING_GENERATION=%" PRIu64 "\n",
	       st->active,
	       st->pending == 'a' ? "a" : (st->pending == 'b' ? "b" : "none"),
	       st->trial,
	       st->generation,
	       st->pending_gen);
}

int main(int argc, char **argv)
{
	struct ota_state st;

	if (argc < 3) {
		fprintf(stderr,
			"Usage:\n"
			"  spiral-ota-slot status  <state_file>\n"
			"  spiral-ota-slot select  <state_file>\n"
			"  spiral-ota-slot stage   <state_file> <a|b> <generation> [trials]\n"
			"  spiral-ota-slot confirm <state_file>\n");
		return 64;
	}

	const char *cmd = argv[1];
	const char *path = argv[2];

	if (load_state(path, &st) != 0) {
		fprintf(stderr, "OTA_STATE_CORRUPT_OR_UNREADABLE\n");
		return 65;
	}

	if (!strcmp(cmd, "status")) {
		print_status(&st);
		return 0;
	}

	if (!strcmp(cmd, "select")) {
		if (st.pending != 0 && st.trial > 0) {
			st.trial--;
			if (save_state_atomic(path, &st) != 0) {
				fprintf(stderr, "OTA_STATE_WRITE_FAILED\n");
				return 74;
			}
			printf("SLOT=%c MODE=TRIAL TRIAL_LEFT=%u ACTIVE=%c GENERATION=%" PRIu64 "\n",
			       st.pending, st.trial, st.active, st.pending_gen);
			return 0;
		}
		if (st.pending != 0 && st.trial == 0) {
			/* Exhausted unconfirmed trials -> automatic rollback to known-good ACTIVE_SLOT */
			st.pending = 0;
			st.pending_gen = 0;
			if (save_state_atomic(path, &st) != 0) {
				fprintf(stderr, "OTA_STATE_WRITE_FAILED\n");
				return 74;
			}
			printf("SLOT=%c MODE=ROLLBACK_TO_ACTIVE TRIAL_LEFT=0 ACTIVE=%c GENERATION=%" PRIu64 "\n",
			       st.active, st.active, st.generation);
			return 0;
		}
		printf("SLOT=%c MODE=CONFIRMED TRIAL_LEFT=0 ACTIVE=%c GENERATION=%" PRIu64 "\n",
		       st.active, st.active, st.generation);
		return 0;
	}

	if (!strcmp(cmd, "stage")) {
		char target = 0;
		uint64_t gen = 0;
		uint64_t trials = 2;

		if (argc < 5 || argc > 6) {
			fprintf(stderr, "Usage: spiral-ota-slot stage <state_file> <a|b> <generation> [trials]\n");
			return 64;
		}
		if (!parse_slot(argv[3], &target, false) || !parse_u64(argv[4], &gen)) {
			fprintf(stderr, "OTA_STAGE_INVALID_ARGS\n");
			return 64;
		}
		if (argc == 6 && (!parse_u64(argv[5], &trials) || trials < 1 || trials > 3)) {
			fprintf(stderr, "OTA_STAGE_INVALID_TRIALS\n");
			return 64;
		}
		if (target == st.active) {
			fprintf(stderr, "OTA_STAGE_REJECTED_ACTIVE_SLOT\n");
			return 66;
		}
		if (gen <= st.generation) {
			fprintf(stderr, "OTA_STAGE_REJECTED_DOWNGRADE cur=%" PRIu64 " req=%" PRIu64 "\n",
				st.generation, gen);
			return 67;
		}
		st.pending = target;
		st.pending_gen = gen;
		st.trial = (unsigned int)trials;
		if (save_state_atomic(path, &st) != 0) {
			fprintf(stderr, "OTA_STATE_WRITE_FAILED\n");
			return 74;
		}
		printf("OTA_STAGED SLOT=%c GENERATION=%" PRIu64 " TRIAL_LEFT=%u ACTIVE=%c\n",
		       st.pending, st.pending_gen, st.trial, st.active);
		return 0;
	}

	if (!strcmp(cmd, "confirm")) {
		if (st.pending == 0) {
			printf("OTA_ALREADY_CONFIRMED ACTIVE=%c GENERATION=%" PRIu64 "\n",
			       st.active, st.generation);
			return 0;
		}
		st.active = st.pending;
		st.generation = st.pending_gen > st.generation ? st.pending_gen : st.generation + 1;
		st.pending = 0;
		st.pending_gen = 0;
		st.trial = 0;
		if (save_state_atomic(path, &st) != 0) {
			fprintf(stderr, "OTA_STATE_WRITE_FAILED\n");
			return 74;
		}
		printf("OTA_CONFIRMED ACTIVE=%c GENERATION=%" PRIu64 "\n", st.active, st.generation);
		return 0;
	}

	fprintf(stderr, "Unknown command: %s\n", cmd);
	return 64;
}
