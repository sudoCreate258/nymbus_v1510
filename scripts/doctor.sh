#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Read-only check of this machine and repo for Nymbus. Changes nothing, prints no secrets.
# Usage: bash scripts/doctor.sh
set -u
cd "$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "doctor: run this inside the repo."; exit 1; }
fails=0
ok()   { printf '  ok    %s\n' "$*"; }
warn() { printf '  WARN  %s\n' "$*"; }
bad()  { printf '  FIX   %s\n' "$*"; fails=$((fails+1)); }
section() { printf '\n%s\n' "$*"; }
vge() { [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n1)" = "$2" ]; }  # vge have need

section "Machine"
. /etc/os-release 2>/dev/null && ok "$PRETTY_NAME"

section "Docker"
if ! command -v docker >/dev/null; then bad "docker missing: bash scripts/bootstrap-ubuntu.sh"
else
  case "$(command -v docker)" in /snap/*) warn "snap Docker: bind mounts outside \$HOME and compose can misbehave; bootstrap-ubuntu.sh --replace-old-docker";; esac
  if docker info >/dev/null 2>&1; then ok "daemon reachable as ${USER:-$(id -un)}"
  elif id -nG "${USER:-$(id -un)}" | tr ' ' '\n' | grep -qx docker; then bad "in docker group but this shell isn't: log out/in or run: newgrp docker"
  else bad "can't reach the daemon without sudo: bash scripts/bootstrap-ubuntu.sh (adds you to the docker group)"; fi
  cv=$(docker compose version --short 2>/dev/null || true)
  if [ -n "$cv" ]; then ok "compose v2 $cv"; else bad "compose v2 plugin missing (docker-compose v1 won't do): bootstrap-ubuntu.sh"; fi
  docker buildx version >/dev/null 2>&1 && ok "buildx" || warn "buildx missing (builds still work, slower)"
fi

section "GitHub CLI"
if command -v gh >/dev/null; then
  gv=$(gh --version | head -n1 | awk '{print $3}')
  if vge "$gv" 2.40.0; then ok "gh $gv"; else bad "gh $gv is too old: bootstrap-ubuntu.sh"; fi
  gh auth status >/dev/null 2>&1 && ok "gh signed in" || bad "gh not signed in: gh auth login"
else bad "gh missing: bootstrap-ubuntu.sh"; fi

section "Kiro"
k=$(command -v kiro-cli || command -v kiro || true)
[ -n "$k" ] && ok "Kiro CLI at $k" || warn "Kiro CLI not on PATH"
[ -d .kiro/steering ] && ok ".kiro/steering present" || warn ".kiro/steering missing"

section "Git"
br=$(git rev-parse --abbrev-ref HEAD); ok "branch $br"
git fetch -q origin 2>/dev/null || warn "couldn't fetch origin"
if git rev-parse -q --verify "origin/$br" >/dev/null; then
  read -r behind ahead < <(git rev-list --left-right --count "origin/$br...HEAD")
  [ "$ahead" = 0 ] && [ "$behind" = 0 ] && ok "in sync with origin/$br" || warn "origin/$br: $ahead ahead, $behind behind"
else warn "branch not on origin yet"; fi
mod=$(git status --porcelain --untracked-files=no | wc -l)
unt=$(git status --porcelain | grep -c '^??' || true)
[ "$mod" = 0 ] && ok "no uncommitted changes" || warn "$mod changed tracked file(s)"
if [ "$unt" != 0 ]; then warn "$unt untracked (update.sh refuses until they're committed, moved or ignored):"; git status --porcelain | grep '^??' | sed 's/^/          /'; fi
[ -x "$(git rev-parse --git-path hooks)/pre-push" ] && ok "pre-push hook installed" || warn "pre-push hook not installed: bash scripts/install-hooks.sh"
[ -d .planner ] && ok ".planner present" || warn ".planner missing (gitignored; copy it from the laptop)"

section ".env (names only)"
if [ ! -f .env ]; then bad "no .env: bash scripts/env-init.sh"
else
  [ "$(stat -c %a .env)" = 600 ] && ok ".env is private (600)" || warn ".env readable by others: chmod 600 .env"
  val() { grep -E "^[[:space:]]*$1[[:space:]]*=" .env | tail -n1 | cut -d= -f2- | tr -d '[:space:]'; }
  for kname in DJANGO_SECRET_KEY POSTGRES_PASSWORD; do
    v=$(val "$kname"); { [ -z "$v" ] || [ "$v" = change-me ]; } && bad "$kname not set: bash scripts/env-init.sh" || ok "$kname set"
  done
  [ -n "$(val DTOM_INGEST_TOKEN)" ] && ok "DTOM_INGEST_TOKEN set" || warn "DTOM_INGEST_TOKEN empty (dtom live ingest off): env-init.sh"
  [ -n "$(val TWIN_CONTRIBUTOR)" ] && ok "TWIN_CONTRIBUTOR=$(val TWIN_CONTRIBUTOR)" || warn "TWIN_CONTRIBUTOR empty: env-init.sh"
  [ "$(val DJANGO_DEBUG)" = 1 ] && [ -n "$(val TWIN_LAN_HOST)" ] && bad "DJANGO_DEBUG=1 with LAN mode: the app refuses to start"
  h=$(val TWIN_HTTPS_HOST); [ -n "$h" ] && { [ -f certs/server/server.crt ] && ok "LAN HTTPS on $h (cert present)" || bad "TWIN_HTTPS_HOST=$h but no certs/server/server.crt: bash scripts/lan-https.sh"; }
fi

section "Network"
src=$(ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="src"){print $(i+1); exit}}')
dev=$(ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="dev"){print $(i+1); exit}}')
[ -n "$src" ] && ok "LAN address $src via $dev (for the phone: NYMBUS_LAN_IP=$src, TWIN_HTTPS_HOST=$src)" || warn "no default route (offline?)"
case "$dev" in docker*|br-*|tun*|wg*|tailscale*) warn "default route goes through $dev (VPN/Docker), phones won't reach $src";; esac
for p in 8000 8443 8765; do
  # $4 is the local address; the process column only appears with permission, so it's optional.
  who=$(ss -ltnp 2>/dev/null | awk -v p=":$p" '$4 ~ p"$" {u=""; if ($NF ~ /users:/) u=" " $NF; print $4 u; exit}')
  [ -n "$who" ] && ok "port $p listening on ${who}" || printf '  -     port %s free\n' "$p"
done
warn "dtom's phone server and the twin's web-https both use port 8443: run one at a time"
if command -v ufw >/dev/null && sudo -n true 2>/dev/null; then
  st=$(sudo ufw status | head -n1); case "$st" in *inactive*) ok "ufw inactive";; *) sudo ufw status | grep -q 8443 && ok "ufw allows 8443" || warn "ufw on, no 8443 rule: sudo ufw allow from 192.168.0.0/16 to any port 8443 proto tcp; sudo ufw allow from 172.20.10.0/28 to any port 8443 proto tcp";; esac
else warn "skipped ufw check (needs sudo): sudo ufw status"; fi

# web (re)started in the last 24 h, and why. Read-only. Docker keeps only its last 256 events (the db healthcheck fills
# them in minutes), so the reason comes from the persistent web log: 'web started' lines, and the line before each
# ('web stopping (clean exit)', '... changed, reloading.', or nothing = no clean stop); docker inspect adds recreation/OOM.
web_restarts() {
  local cid created started restarts oom st cr extra
  cid=$(docker compose ps -q web 2>/dev/null | head -n1); [ -n "$cid" ] || return 0
  read -r created started restarts oom < <(docker inspect -f '{{.Created}} {{.State.StartedAt}} {{.RestartCount}} {{.State.OOMKilled}}' "$cid")
  st=$(date -d "$started" +%s 2>/dev/null || echo 0); cr=$(date -d "$created" +%s 2>/dev/null || echo 0)
  extra=""
  [ "$st" -ge $(( $(date +%s) - 86400 )) ] && { [ $((st - cr)) -lt 5 ] && extra="container recreated $(date -d "$started" '+%a %H:%M') (docker compose up after a config or image change, e.g. up.sh)" \
    || extra="container restarted in place $(date -d "$started" '+%a %H:%M') (restart policy or reboot; Docker count $restarts)"; }
  [ "$oom" = true ] && extra="$extra; last stop: out of memory"
  if [ ! -f logs/web.log ]; then
    [ -n "$extra" ] && warn "web restarted in the last 24 h: $extra (no logs/web.log yet for the reason)" || ok "web: no restart in the last 24 h"
    return 0
  fi
  local report
  report=$(python3 - logs/web.log <<'PY'
import datetime, re, sys
since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
lines = [l.rstrip("\n") for l in open(sys.argv[1], encoding="utf-8", errors="replace")]
prev = None
for line in lines:
    if " twin.lifecycle web started" in line and line[:20] >= since:
        t = datetime.datetime.strptime(line[:20], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).astimezone()
        if prev is None:
            why = "first start in the log"
        elif "web stopping" in prev:
            why = "stopped cleanly (docker stop / compose recreate / reboot)"
        elif "changed, reloading" in prev:
            m = re.search(r"(\S+) changed, reloading", prev)
            why = f"code change, runserver reload ({m.group(1) if m else 'a file'})"
        else:
            why = "previous run ended without a clean stop (killed, crashed, out of memory or power loss)"
        print(f"{t:%a %d %b %H:%M}  {why}")
    if " twin.lifecycle web st" in line or "changed, reloading" in line:
        prev = line
PY
)
  local n; n=$(printf '%s' "$report" | grep -c . || true)
  if [ "$n" -gt 0 ] || [ -n "$extra" ]; then
    warn "web restarted in the last 24 h: ${n} start(s) in logs/web.log${extra:+; $extra}"
    [ -n "$report" ] && printf '%s\n' "$report" | sed 's/^/          /'
  else ok "web: no restart in the last 24 h (logs/web.log)"; fi
}

# db recreated (or restarted) in the last 24 h, and why. Read-only: docker inspect + host boot time. The compose
# working_dir label says where the command that created it ran (another folder = a worktree or a test run).
db_recreated() {
  local cid created started wd cr st since boot here
  cid=$(docker compose ps -q db 2>/dev/null | head -n1); [ -n "$cid" ] || return 0
  read -r created started wd < <(docker inspect -f '{{.Created}} {{.State.StartedAt}} {{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$cid")
  cr=$(date -d "$created" +%s 2>/dev/null || echo 0); st=$(date -d "$started" +%s 2>/dev/null || echo 0)
  since=$(( $(date +%s) - 86400 )); boot=$(date -d "$(uptime -s 2>/dev/null)" +%s 2>/dev/null || echo 0); here=$(pwd -P)
  if [ "$cr" -ge "$since" ]; then
    if [ -n "$wd" ] && [ "$wd" != "$here" ]; then
      warn "db recreated in the last 24 h: $(date -d "$created" '+%a %d %b %H:%M'), by a compose command run in $wd (not this checkout: a worktree or test run)"
    else
      warn "db recreated in the last 24 h: $(date -d "$created" '+%a %d %b %H:%M'), by docker compose up in this checkout after a config or image change (e.g. up.sh, docker-compose.yml)"
    fi
  elif [ "$st" -ge "$since" ]; then
    if [ "$boot" -gt 0 ] && [ "$st" -ge "$boot" ] && [ $((st - boot)) -lt 600 ]; then
      warn "db restarted in the last 24 h: $(date -d "$started" '+%a %d %b %H:%M'), after the reboot at $(date -d "@$boot" '+%a %H:%M') (restart policy)"
    else warn "db restarted in the last 24 h: $(date -d "$started" '+%a %d %b %H:%M'), in place (docker restart or restart policy)"; fi
  else ok "db up since $(date -d "$started" '+%a %d %b %H:%M') (not recreated in the last 24 h)"; fi
}

section "Twin services"
if docker info >/dev/null 2>&1; then
  running=$(docker compose --profile https --profile backup ps --services --filter status=running 2>/dev/null | xargs)
  [ -n "$running" ] && ok "running: $running" || printf '  -     nothing running (bash scripts/up.sh)\n'
  web_restarts
  db_recreated
  docker volume ls -q | grep "_pgdata$" | grep -qv "^nymbus-test-" && ok "database volume exists ($(docker volume ls -q | grep '_pgdata$' | grep -v '^nymbus-test-' | tr '\n' ' '))" || printf '  -     no database volume yet (first up.sh creates it)\n'
fi

printf '\n%s\n' "$([ $fails -eq 0 ] && echo 'doctor: nothing to fix.' || echo "doctor: $fails thing(s) to fix (FIX lines above).")"
exit $([ $fails -eq 0 ] && echo 0 || echo 1)
