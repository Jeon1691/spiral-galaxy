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
 *   TRIAL_SELECTED=0|1  (absent on older installations until the next select)
 *
 * Commands:
 *   spiral-ota-slot status  <state_file>
 *   spiral-ota-slot select  <state_file>
 *   spiral-ota-slot check-stage|stage <state_file> b <generation> [trials:1..3]
 *   spiral-ota-slot confirm <state_file> <trial-line>
 *
 * Fail-closed guarantees:
 * - Missing state file defaults cleanly to ACTIVE_SLOT=a, PENDING_SLOT=none.
 * - `stage` rejects downgrades, pending trials and writes to immutable A.
 * - Confirmation requires a selected trial matching this boot's immutable diagnostic.
 * - `select` decrements TRIAL_LEFT atomically BEFORE mounting a trial slot; when TRIAL_LEFT
 *   reaches 0 on a subsequent unconfirmed boot, `select` clears PENDING_SLOT and automatically
 *   rolls back to ACTIVE_SLOT.
 * - Every mutation syncs both the new file and the directory after atomic rename.
 */
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <libgen.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

struct ota_state {
	char active;           /* 'a' or 'b' */
	char pending;          /* 0 (none), 'a', or 'b' */
	unsigned int trial;    /* 0..3 */
	uint64_t generation;
	uint64_t pending_gen;
	bool selected;
};

/* Lock the directory across state-file renames. During apply the shell keeps
 * fd 9 open across preflight, image transfer and final staging. */
static int lock_state(const char *path)
{
	char buf[PATH_MAX];
	struct stat dir, inherited;
	int fd;

	if (snprintf(buf, sizeof(buf), "%s", path) >= (int)sizeof(buf))
		return -1;
	fd = open(dirname(buf), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
	if (fd < 0)
		return -1;
	if (getenv("SPIRAL_OTA_LOCK_FD9")) {
		if (fstat(fd, &dir) || fstat(9, &inherited) ||
		    dir.st_dev != inherited.st_dev || dir.st_ino != inherited.st_ino)
			return -1;
		fd = 9;
	}
	/* The lock releases automatically when the final descriptor closes. */
	return flock(fd, LOCK_EX | LOCK_NB) == 0 ? fd : -1;
}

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

	if (!s || !*s || s[strspn(s, "0123456789")])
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
	unsigned int fields = 0;

	st->active = 'a';
	st->pending = 0;
	st->trial = 0;
	st->generation = 1;
	st->pending_gen = 0;
	st->selected = false;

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

		unsigned int field;
		if (!strcmp(k, "ACTIVE_SLOT")) {
			field = 1;
			if (!parse_slot(v, &st->active, false))
				goto invalid;
		} else if (!strcmp(k, "PENDING_SLOT")) {
			field = 2;
			if (!parse_slot(v, &st->pending, true))
				goto invalid;
		} else if (!strcmp(k, "TRIAL_LEFT")) {
			field = 4;
			if (!parse_u64(v, &num) || num > 3)
				goto invalid;
			st->trial = (unsigned int)num;
		} else if (!strcmp(k, "GENERATION")) {
			field = 8;
			if (!parse_u64(v, &st->generation))
				goto invalid;
		} else if (!strcmp(k, "PENDING_GENERATION")) {
			field = 16;
			if (!parse_u64(v, &st->pending_gen))
				goto invalid;
		} else if (!strcmp(k, "TRIAL_SELECTED")) {
			field = 32;
			if (!parse_u64(v, &num) || num > 1)
				goto invalid;
			st->selected = num == 1;
		} else {
			goto invalid;
		}
		if (fields & field)
			goto invalid;
		fields |= field;
	}

	/* Existing state must be complete. Only a missing file defaults to A. */
	if (ferror(f) || (fields & 31) != 31 || st->generation == 0)
		goto invalid;
	if (st->pending) {
		if (st->pending != 'b' || st->active != 'a' || st->pending_gen <= st->generation)
			goto invalid;
	} else if (st->trial || st->pending_gen || st->selected) {
		goto invalid;
	}
	fclose(f);
	return 0;
invalid:
	fclose(f);
	return -1;
}

static int save_state_atomic(int dirfd, const char *path, const struct ota_state *st)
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
		    "PENDING_GENERATION=%" PRIu64 "\n"
		    "TRIAL_SELECTED=%d\n",
		    st->active,
		    st->pending == 'a' ? "a" : (st->pending == 'b' ? "b" : "none"),
		    st->trial,
		    st->generation,
		    st->pending_gen, st->selected) < 0 ||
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
	return fsync(dirfd);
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

static void trial_line(char *buf, size_t size, const struct ota_state *st)
{
	snprintf(buf, size, "SLOT=%c MODE=TRIAL TRIAL_LEFT=%u ACTIVE=%c GENERATION=%" PRIu64,
		 st->pending, st->trial, st->active, st->pending_gen);
}

int main(int argc, char **argv)
{
	struct ota_state st;
	char trial[128];
	int dirfd = -1;

	if (argc < 3) {
		fprintf(stderr,
			"Usage:\n"
			"  spiral-ota-slot status  <state_file>\n"
			"  spiral-ota-slot select  <state_file>\n"
			"  spiral-ota-slot check-stage|stage <state_file> b <generation> [trials]\n"
			"  spiral-ota-slot confirm <state_file> <trial-line>\n");
		return 64;
	}

	const char *cmd = argv[1];
	const char *path = argv[2];

	if (strcmp(cmd, "status") && (dirfd = lock_state(path)) < 0) {
		fprintf(stderr, "OTA_STATE_LOCK_UNAVAILABLE\n");
		return 75;
	}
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
			st.selected = true;
			if (save_state_atomic(dirfd, path, &st) != 0) {
				fprintf(stderr, "OTA_STATE_WRITE_FAILED\n");
				return 74;
			}
			trial_line(trial, sizeof(trial), &st);
			puts(trial);
			return 0;
		}
		if (st.pending != 0 && st.trial == 0) {
			/* Exhausted unconfirmed trials -> automatic rollback to known-good ACTIVE_SLOT */
			st.pending = 0;
			st.pending_gen = 0;
			st.selected = false;
			if (save_state_atomic(dirfd, path, &st) != 0) {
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

	if (!strcmp(cmd, "stage") || !strcmp(cmd, "check-stage")) {
		char target = 0;
		uint64_t gen = 0;
		uint64_t trials = 2;

		if (argc < 5 || argc > 6) {
			fprintf(stderr, "Usage: spiral-ota-slot %s <state_file> b <generation> [trials]\n", cmd);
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
		if (target == 'a') {
			fprintf(stderr, "OTA_STAGE_REJECTED_IMMUTABLE_A\n");
			return 68;
		}
		if (st.pending) {
			fprintf(stderr, "OTA_STAGE_REJECTED_PENDING_TRIAL\n");
			return 75;
		}
		if (gen <= st.generation) {
			fprintf(stderr, "OTA_STAGE_REJECTED_DOWNGRADE cur=%" PRIu64 " req=%" PRIu64 "\n",
				st.generation, gen);
			return 67;
		}
		if (!strcmp(cmd, "check-stage"))
			return 0;
		st.pending = target;
		st.pending_gen = gen;
		st.trial = (unsigned int)trials;
		if (save_state_atomic(dirfd, path, &st) != 0) {
			fprintf(stderr, "OTA_STATE_WRITE_FAILED\n");
			return 74;
		}
		printf("OTA_STAGED SLOT=%c GENERATION=%" PRIu64 " TRIAL_LEFT=%u ACTIVE=%c\n",
		       st.pending, st.pending_gen, st.trial, st.active);
		return 0;
	}

	if (!strcmp(cmd, "confirm")) {
		if (!st.selected || argc != 4) {
			fprintf(stderr, "OTA_CONFIRM_REFUSED_NO_TRIAL\n");
			return 72;
		}
		trial_line(trial, sizeof(trial), &st);
		if (strcmp(argv[3], trial)) {
			fprintf(stderr, "OTA_CONFIRM_REFUSED_TRIAL_MISMATCH\n");
			return 72;
		}
		st.active = st.pending;
		st.generation = st.pending_gen;
		st.selected = false;
		st.pending = 0;
		st.pending_gen = 0;
		st.trial = 0;
		if (save_state_atomic(dirfd, path, &st) != 0) {
			fprintf(stderr, "OTA_STATE_WRITE_FAILED\n");
			return 74;
		}
		printf("OTA_CONFIRMED ACTIVE=%c GENERATION=%" PRIu64 "\n", st.active, st.generation);
		return 0;
	}

	fprintf(stderr, "Unknown command: %s\n", cmd);
	return 64;
}
