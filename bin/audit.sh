#!/bin/bash
set -euo pipefail

# Read-only audit of what every job in a nomad cluster can do to its VMs: volume mounts, host network,
# privileged, devices, capabilities, etc.
#
# Works with both the `docker` and `podman` nomad drivers.  Needs: curl, jq
#
# Usage - once per cluster, with a token that can read jobs in all namespaces:
#   NOMAD_ADDR=https://nomad.example.com  NOMAD_TOKEN=...  bin/audit.sh
#
# For these (space-separated) dirs, VERDICT is:
#   ok       /pv/[PROJECT] or /pv/[PROJECT]-[TASK]
#            (for the jobs [PROJECT] and [PROJECT]-[BRANCH])
#   OTHER    /pv/[NAME] - another project's (or task's) dir
#   NESTED   /pv/[NAME]/[SUBDIR]
#   WHOLE    /pv
# Anything else is `CHECK`:
OK_DIRS=${OK_DIRS:-"/pv"}
#
# These are hidden:
#  - `ok` lines
#  - "review apps" (job `[APP]-[BRANCH]` when there's also a job `[APP]`), unless they have a
#    line that their main app doesn't
#  - our own `kv` task (secrets => consul)
# Set this to 1 to see everything:
SHOW_ALL=${SHOW_ALL:-""}

: "${NOMAD_ADDR:?}" "${NOMAD_TOKEN:?}"
NOMAD_ADDR=${NOMAD_ADDR%/}

# Pass the token via a file descriptor, so it isn't visible in `ps`.
function api() {
  curl -fsS -H @<(echo "X-Nomad-Token: $NOMAD_TOKEN") "$@"
}

# Skip the past runs of cron-like & dispatched jobs - their parent job is listed.
JOBS=$(api "$NOMAD_ADDR/v1/jobs?namespace=*" |jq -c '[.[] | select((.ParentID // "") == "")]')
WANT=$(jq length <<< "$JOBS")
if [ "$WANT" = 0 ]; then
  echo "No jobs found at $NOMAD_ADDR - can this token read jobs?" >&2
  exit 1
fi

# One `curl` for all the jobs, to reuse its connection.  A job can vanish midway, so count after.
DETAILS=$(
  jq -r --arg addr "$NOMAD_ADDR" \
    '.[] | "url = \"\($addr)/v1/job/\(.ID|@uri)?namespace=\(.Namespace // "default"|@uri)\""' <<< "$JOBS" |
  api --config - |jq -c .
) || true
GOT=$(grep -c . <<< "$DETAILS" || true)

ALL=$(jq -c --arg ok "$OK_DIRS" '
  # HCL blocks can arrive as an object or a list of objects
  def list: if . == null then [] elif type == "array" then . else [.] end;

  def verdict($id; $task):
    . as $src |
    if test("(^|/)\\.\\.(/|$)") then "CHECK"
    elif startswith("/") | not  then "ok"    # relative: stays inside the allocation dir
    else ($src | gsub("/(\\./|/)*"; "/") | sub("/\\.?$"; "")) as $src |
      [$ok | split(" ")[] | select(. != "") | sub("/+$"; "")] as $dirs |
      if   any($dirs[]; . == $src) then "WHOLE"
      else
        first(($dirs[] | . as $d | $src | select(startswith($d + "/")) | ltrimstr($d + "/")), null) as $name |
        if   $name == null then "CHECK"
        elif $name | contains("/") then "NESTED"
        elif $name | test("^[a-z0-9][a-z0-9_-]*$") | not then "CHECK"
        elif any($name, ($name | rtrimstr("-" + $task) | select(contains("-"))); . as $p | $id == $p or ($id | startswith($p + "-"))) then "ok"
        else "OTHER" end
      end
    end;

  . as $job | (.TaskGroups // [])[] | . as $group |
  (
    # named `host` volumes are ones the cluster admin allows (including our `/pv/[NAME]` volumes)
    ((.Volumes // {})[] | ["-", (if .Type == "host" then "ok" else "CHECK" end), "\(.Type) volume", .Source]),
    ((.Tasks // [])[] | .Name as $task | (.Config // {}) as $c | (
      ($c.volumes | list[] | tostring | [$task, (split(":")[0] | verdict($job.ID; $task)), "volume", .]),
      (($c.mount, $c.mounts) | list[] | select((.type // "volume") != "tmpfs") | (.source // "") as $s |
        [$task, (if .type == "bind" then ($s | verdict($job.ID; $task)) else "CHECK" end),
         "mount \(.type // "volume")", "\($s):\(.target // "")"]),
      ($c.devices | list[] | [$task, "CHECK", "device", (if type == "object" then .host_path else . end | tostring)]),
      (["cap_add", "security_opt", "apparmor_profile", "sysctl"][] | . as $k |
        $c[$k] | list[] | select(. != "" and . != {}) | [$task, "CHECK", $k, tostring]),
      (["privileged", "network_mode", "pid_mode", "ipc_mode", "userns", "userns_mode"][] | . as $k |
        select(($c[$k] | tostring) as $v | $v == "true" or $v == "host") | [$task, "CHECK", $k, ($c[$k] | tostring)]),
      (select(.Driver | IN("docker", "podman") | not) | [$task, "CHECK", "driver", .Driver])
    ))
  ) | [.[1], $job.Status, $job.Namespace, $job.ID, .[0], .[2], .[3]]
' <<< "$DETAILS" |jq -sc 'unique')

ROWS=$(jq -c --slurpfile jobs <(echo "$JOBS") --arg all "$SHOW_ALL" '
  # rows are: [verdict, status, namespace, job, task, what, value]
  (reduce $jobs[0][] as $j ({}; .["\($j.Namespace // "default") \($j.ID)"] = true)) as $ids |

  # the shortest `[APP]` that `[APP]-[BRANCH]` could be from, or null
  def main_app: .[2] as $ns | (.[3] | split("-")) as $p |
    first((range(1; $p | length) | $p[:.] | join("-") | select($ids["\($ns) \(.)"])), null);

  (reduce .[] as $r ({}; .[$r[2:] | tojson] = true)) as $seen |
  map(select(
    $all != "" or (
      .[0] != "ok" and
      (.[4:] | IN(["kv", "driver", "raw_exec"], ["kv", "network_mode", "host"]) | not) and
      (main_app as $m | $m == null or ($seen[([.[2], $m] + .[4:]) | tojson] | not))
    )))
' <<< "$ALL")

HIDDEN=$(( $(jq length <<< "$ALL") - $(jq length <<< "$ROWS") ))
echo "== $NOMAD_ADDR: read $GOT of $WANT jobs;  ok dirs: $OK_DIRS;  hidden lines: $HIDDEN"
(
  printf 'VERDICT\tSTATUS\tNAMESPACE\tJOB\tTASK\tWHAT\tVALUE\n'
  jq -r '.[] | @tsv' <<< "$ROWS"
) |if command -v column >/dev/null; then column -t -s $'\t'; else cat; fi

if [ "$GOT" != "$WANT" ]; then
  echo "WARNING: incomplete - only read $GOT of $WANT jobs" >&2
  exit 1
fi
