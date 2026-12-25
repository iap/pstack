#!/usr/bin/env bash
# Worktree prune audit. Classifies every git worktree by size, merge
# state, uncommitted work, remote/PR state, and the most recent chat that
# operated in it. Emits a table sorted by size with a suggested bucket. Never
# deletes anything; deletion stays a human-gated step in the playbook. The
# audit fetches shared remote-tracking refs (it is not read-only), so skip it
# for foreign linked worktrees unless the user asks.
#
# Usage: worktree-audit.sh [repo-path] [--transcripts-dir <dir>]
set -u
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR GIT_NAMESPACE GH_REPO
# Command-scoped Git config can rewrite URLs (url.*.insteadOf) too.
while IFS= read -r entry; do
	key=${entry%%=*}
	case "$key" in
	GIT_CONFIG_COUNT | GIT_CONFIG_PARAMETERS | GIT_CONFIG_KEY_* | GIT_CONFIG_VALUE_*) unset "$key" ;;
	esac
done < <(env)

# F10-F12 fix: GNU coreutils vs BSD/macOS mtime + epoch conversion.
if stat -c '%Y' / >/dev/null 2>&1; then
	stat_mtime() { stat -c '%Y' "$1" 2>/dev/null; }
else
	stat_mtime() { stat -f '%m' "$1" 2>/dev/null; }
fi
# Epoch probe: GNU date prints the epoch itself for -d @0 ('0'); BSD date's
# -d flag means something unrelated (kernel DST), so it never prints '0'.
# A plain exit-status probe on '-d @0' is NOT safe: BSD date may accept it.
if [ "$(date -d @0 '+%s' 2>/dev/null)" = "0" ]; then
	date_epoch() { date -d "@$1" '+%Y-%m-%d' 2>/dev/null; }
else
	date_epoch() { date -r "$1" '+%Y-%m-%d' 2>/dev/null; }
fi

repo=""
transcripts=""
transcripts_explicit=no
while [ $# -gt 0 ]; do
	case "$1" in
		-h|--help)
			echo "Usage: worktree-audit.sh [repo-path] [--transcripts-dir <dir>]"
			exit 0
			;;
		--transcripts-dir)
			[ $# -ge 2 ] || { echo "error: --transcripts-dir requires a directory argument" >&2; exit 2; }
			transcripts="$2"; transcripts_explicit=yes; shift 2 ;;
		--transcripts-dir=*)
			transcripts="${1#--transcripts-dir=}"; transcripts_explicit=yes; shift ;;
		-*)
			echo "unknown option: $1" >&2; exit 2 ;;
		*)
			repo="$1"; shift ;;
	esac
done
if [ "$transcripts_explicit" = yes ] && [ -z "$transcripts" ]; then
	echo "error: --transcripts-dir requires a non-empty directory argument" >&2; exit 2
fi
if [ -n "$transcripts" ]; then
	case "$transcripts" in
	/*) ;;
	*) transcripts="$PWD/$transcripts" ;;
	esac
	[ -d "$transcripts" ] || { echo "error: --transcripts-dir is not a directory: $transcripts" >&2; exit 2; }
fi
[ -z "$repo" ] && repo=$(git rev-parse --show-toplevel 2>/dev/null || true)
[ -z "$repo" ] && { echo "not in a git repo; pass a repo path" >&2; exit 1; }
cd "$repo" || exit 1

# Main worktree is the first entry; everything else is a candidate.
main_wt=$(git worktree list --porcelain | awk '/^worktree /{print substr($0, 10); exit}')

# The remote default branch drives the merge check. Use the main worktree's
# upstream only when that branch is its remote's default, so a checked-out
# feature branch cannot select the wrong trunk remote. Both network steps are
# best-effort so the audit still works offline.
main_ref=$(git -C "$main_wt" symbolic-ref --quiet HEAD 2>/dev/null || true)
main_branch=${main_ref#refs/heads/}
candidate_remote=$(git -C "$main_wt" config --get "branch.$main_branch.remote" 2>/dev/null || true)
candidate_merge=$(git -C "$main_wt" config --get "branch.$main_branch.merge" 2>/dev/null || true)
default_remote=""
discovery_failed=no
if [ -n "$candidate_remote" ] && [ "$candidate_remote" != "." ]; then
	git -C "$main_wt" fetch --no-prune --no-prune-tags "$candidate_remote" --quiet 2>/dev/null || true
	candidate_head=""
	if git -C "$main_wt" remote set-head "$candidate_remote" --auto >/dev/null 2>&1; then
		candidate_head=$(git -C "$main_wt" symbolic-ref --quiet "refs/remotes/$candidate_remote/HEAD" 2>/dev/null || true)
	else
		advertised=$(git -C "$main_wt" ls-remote --symref "$candidate_remote" HEAD 2>/dev/null | awk '$1 == "ref:" { print $2; exit }')
		[ -n "$advertised" ] && candidate_head="refs/remotes/$candidate_remote/${advertised#refs/heads/}"
	fi
	if [ -z "$candidate_head" ]; then
		discovery_failed=yes
	elif [ "$candidate_head" = "refs/remotes/$candidate_remote/${candidate_merge#refs/heads/}" ]; then
		default_remote=$candidate_remote
	fi
fi
fetched_refs=""
trunk=""
if [ "$discovery_failed" = yes ]; then
	echo "warn: trunk remote discovery failed; merged column unavailable" >&2
else
	[ -z "$default_remote" ] && default_remote=$(git -C "$main_wt" remote 2>/dev/null | sed -n '1p')
	[ -z "$default_remote" ] && default_remote=origin
	git -C "$main_wt" fetch --no-prune --no-prune-tags "$default_remote" --quiet 2>/dev/null || echo "warn: could not fetch $default_remote; merged and pushed columns may be stale" >&2
	if git -C "$main_wt" remote set-head "$default_remote" --auto >/dev/null 2>&1; then
		trunk_ref=$(git -C "$main_wt" symbolic-ref --quiet "refs/remotes/$default_remote/HEAD" 2>/dev/null || true)
		trunk=${trunk_ref#"refs/remotes/$default_remote/"}
	else
		remote_head=$(git -C "$main_wt" ls-remote --symref "$default_remote" HEAD 2>/dev/null | awk '$1 == "ref:" { print $2; exit }')
		trunk=${remote_head#refs/heads/}
	fi
	if [ -z "$trunk" ]; then
		echo "warn: remote default branch unknown; merged column unavailable" >&2
	else
		if git -C "$main_wt" fetch --no-prune --no-prune-tags "$default_remote" "+refs/heads/$trunk:refs/remotes/$default_remote/$trunk" --quiet 2>/dev/null; then
			trunk_url=$(git -C "$main_wt" remote get-url "$default_remote" 2>/dev/null || echo "$default_remote")
			fetched_refs=$(printf '%s	%s	%s' "$default_remote/$trunk" "$trunk_url" "$trunk")
			# Capture the trunk commit once. A linked worktree's publication fetch
			# can overwrite the shared remote-tracking ref (worktreeConfig URL), so
			# later rows must compare against this pinned commit, not the shared ref.
			trunk_commit=$(git -C "$main_wt" rev-parse "refs/remotes/$default_remote/$trunk" 2>/dev/null || true)
			[ -z "$trunk_commit" ] && { echo "warn: could not resolve trunk commit; merged column unavailable" >&2; trunk=""; }
		else
			echo "warn: could not fetch $default_remote/$trunk; merged column unavailable" >&2
			trunk=""
		fi
	fi
fi

# PR state by branch, fetched once. pr_fetch_failed=yes when gh is unavailable
# or returns unusable data; the bucket logic then never emits "safe".
prs=$(mktemp)
pr_fetch_failed=no
if ! gh pr list --author "@me" --state all --limit 1000 \
        --json number,state,headRefName 2>/dev/null > "$prs"; then
    echo "warn: gh pr list unavailable; PR column will report pr-unknown" >&2
    echo "[]" > "$prs"
    pr_fetch_failed=yes
fi

# Transcripts dir: ~/.cursor/projects/<slugified-repo-path>/agent-transcripts by
# default (Cursor-specific; on Hermes, sessions live in SQLite). Override with
# --transcripts-dir. When the store is absent or rg is missing, recency is
# reported unavailable instead of silently skipped, so the recent-chat guard
# cannot evaluate to a permanently-off no-op.
if [ -z "$transcripts" ]; then
	slug=$(printf '%s' "$main_wt" | sed 's#^/##; s#/#-#g')
	transcripts="$HOME/.cursor/projects/$slug/agent-transcripts"
fi
now=$(date +%s)

printf "SIZE\tAGE\tMERGED\tDIRTY\tREMOTE\tPR\tLAST_CHAT\tBUCKET\tWORKTREE\n"

git worktree list --porcelain | awk '/^worktree /{print substr($0, 10)}' | while read -r wt; do
	[ "$wt" = "$main_wt" ] && continue

	size=$(du -sh "$wt" 2>/dev/null | awk '{print $1}')
	head=$(git -C "$wt" rev-parse HEAD 2>/dev/null)
	head_ts=$(git -C "$wt" log -1 --format='%ct' HEAD 2>/dev/null || echo 0)
	age=$([ "$head_ts" -gt 0 ] 2>/dev/null && echo "$(( (now - head_ts) / 86400 ))d" || echo "?")

	# Squash-merged branches are not ancestors of the trunk, so PR state is the
	# real signal; merge-base only catches fast-forward/rebase merges.
	if [ -z "$trunk" ]; then merged=unknown
	elif [ -n "$trunk_commit" ] && git merge-base --is-ancestor "$head" "$trunk_commit" 2>/dev/null; then merged=YES
	else merged=no; fi

	# Distinguish real WIP (tracked edits) from disposable untracked scratch.
	porcelain=$(git -C "$wt" status --porcelain 2>/dev/null)
	if [ -z "$porcelain" ]; then dirty=clean
	elif printf '%s\n' "$porcelain" | grep -qv '^??'; then
		dirty="wip:$(printf '%s\n' "$porcelain" | grep -cv '^??')"
	else dirty="scratch:$(printf '%s\n' "$porcelain" | grep -c '^??')"; fi

	branch_ref=$(git -C "$wt" symbolic-ref --quiet HEAD 2>/dev/null || true)
	branch=${branch_ref#refs/heads/}
	push_remote=$(git -C "$wt" config --get "branch.$branch.remote" 2>/dev/null || true)
	local_upstream=no
	[ "$push_remote" = "." ] && { push_remote=""; local_upstream=yes; }
	if [ -z "$push_remote" ]; then
		push_remote=$default_remote
		[ -z "$push_remote" ] && push_remote=$candidate_remote
		[ "$push_remote" = "." ] && push_remote=""
		[ -z "$push_remote" ] && push_remote=origin
	fi
	merge_ref=$(git -C "$wt" config --get "branch.$branch.merge" 2>/dev/null || true)
	[ "$local_upstream" = yes ] && merge_ref=""
	compare_ref="$push_remote/$branch"
	if [ -n "$merge_ref" ] && [ -n "$push_remote" ]; then
		compare_ref="$push_remote/${merge_ref#refs/heads/}"
	fi
	upstream_branch=$branch
	if [ -n "$merge_ref" ]; then upstream_branch=${merge_ref#refs/heads/}; fi
	push_url=$(git -C "$wt" remote get-url "$push_remote" 2>/dev/null || echo "$push_remote")
	cache_key=$(printf '%s	%s	%s' "$compare_ref" "$push_url" "$upstream_branch")
	if [ -n "$branch" ] && ! printf '%s\n' "$fetched_refs" | grep -qxF "$cache_key"; then
		git -C "$wt" fetch --no-prune --no-prune-tags "$push_remote" "+refs/heads/$upstream_branch:refs/remotes/$compare_ref" --quiet 2>/dev/null || echo "warn: could not fetch $compare_ref; pushed column may be stale" >&2
		fetched_refs="$fetched_refs
$cache_key"
	fi
	if [ -z "$branch" ]; then remote=detached
	elif git -C "$wt" show-ref --verify --quiet "refs/remotes/$compare_ref"; then
		[ "$(git -C "$wt" rev-parse "refs/remotes/$compare_ref" 2>/dev/null)" = "$head" ] \
			&& remote=pushed \
			|| remote="ahead$(git -C "$wt" rev-list --count "refs/remotes/$compare_ref..HEAD" 2>/dev/null)"
	else remote=no-remote; fi

	pr="-"
	pr_lookup_failed=no
	if [ -n "$branch" ]; then
		jq_out=$(mktemp)
		if ! jq -r --arg b "$branch" \
			'.[] | select(.headRefName==$b) | "#\(.number)/\(.state)"' "$prs" > "$jq_out" 2>/dev/null; then
			echo "warn: jq unavailable or failed; PR lookup unreliable" >&2
			pr_lookup_failed=yes
		fi
		pr=$(head -1 "$jq_out")
		rm -f "$jq_out"
		[ -z "$pr" ] && pr="-"
		if [ "$pr_fetch_failed" = yes ] || [ "$pr_lookup_failed" = yes ]; then pr="pr-unknown"; fi
	fi

	# Most recent chat whose transcript operated in this worktree. Match path
	# followed by "/" or a quote so glint-482 does not match glint-482-r37.
	# Fixed-string matching: worktree paths are literal, not regexes, so
	# metacharacters (., +, *, [, ]) cannot cause false matches or misses.
	# rg exit 1 means "no matches" (a successful empty scan); anything above
	# 1 is a scan error and makes recency unavailable. A matched transcript
	# whose mtime cannot be read also makes recency unavailable: never mark
	# a merged worktree safe from an incomplete scan.
	last="-"; last_ts=0; recency_available=no; have_chat=no
	if [ -d "$transcripts" ]; then
	    if ! command -v rg >/dev/null 2>&1; then
		echo "warn: rg not found; transcript recency unavailable for $wt" >&2
	    else
		scan_rc=0
		matches=$(mktemp)
		trap 'rm -f "$matches"' EXIT
		trap 'rm -f "$matches"; exit 130' INT
		trap 'rm -f "$matches"; exit 143' TERM
		rg -F -l -e "${wt}/" -e "${wt}\"" "$transcripts" > "$matches" 2>/dev/null || scan_rc=$?
		if [ "$scan_rc" -gt 1 ]; then
		    echo "warn: rg scan failed for $transcripts; transcript recency unavailable" >&2
		else
		    # rg exit 0 (matches) or 1 (no matches) both mean the scan completed.
		    recency_available=yes
		    if [ -s "$matches" ]; then have_chat=yes; fi
		    best_ts=0
		    while IFS= read -r tfile; do
			mt=$(stat_mtime "$tfile")
			if [ -z "$mt" ]; then
				echo "warn: transcript timestamp lookup failed for $wt; recency unavailable" >&2
				recency_available=no; break
			fi
			[ "$mt" -gt "$best_ts" ] && best_ts=$mt
		    done < "$matches"
		    if [ "$recency_available" = yes ] && [ "$best_ts" -gt 0 ]; then
			last_ts=$best_ts
			last=$(date_epoch "$last_ts")
		    fi
		fi
		rm -f "$matches"
	    fi
	else
	    echo "warn: transcript store not found: $transcripts; recency unavailable" >&2
	fi
	recent=$([ "$last_ts" -gt 0 ] 2>/dev/null && [ $(( (now - last_ts) / 86400 )) -le 4 ] && echo yes || echo no)

	case "$dirty" in wip:*) bucket=hold-wip ;; *)
		case "$pr" in *OPEN*) bucket=hold-open-pr ;; *)
			# Fail safe: never emit "safe" when PR state or transcript
			# recency could not be verified. On Hermes there is no Cursor
			# transcript store, so recency is unavailable and rows land in
			# "review" unless a human cross-checks session history.
			if [ "$recent" = yes ]; then bucket=verify-recent-chat
			elif [ "$pr_fetch_failed" = yes ] || [ "$pr_lookup_failed" = yes ] \
				    || [ "$recency_available" = no ]; then
				    bucket=review
			elif [ "$merged" = YES ]; then
				    # Qodo finding 1: a merged worktree without any chat
				    # evidence must not become "safe" — recency was never
				    # verified. Human look in "review" instead. An
				    # alternate --transcripts-dir store is only partial
				    # evidence (it may lag the live store), so its chats
				    # route to verify-recent-chat, never safe.
				    if [ "$have_chat" = yes ] && [ "$transcripts_explicit" = no ]; then bucket=safe
				    elif [ "$have_chat" = yes ]; then bucket=verify-recent-chat
				    else bucket=review; fi
			elif [ "$pr" != "-" ]; then
				    if [ "$transcripts_explicit" = yes ]; then bucket=verify-recent-chat
				    else bucket=safe; fi
			else bucket=review; fi ;;
		esac ;;
	esac

	printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
		"$size" "$age" "$merged" "$dirty" "$remote" "$pr" "$last" "$bucket" "$wt"
done | sort -t$'\t' -k1,1 -rh

rm -f "$prs"
