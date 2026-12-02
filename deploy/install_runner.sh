#!/usr/bin/env bash
# Installs the GitHub Actions runner that deploys this bot, and the single sudo
# rule the deploy needs. Run it on the production server, as root:
#
#   sudo bash install_runner.sh <run-user> <checkout-dir> <registration-token>
#
# e.g. sudo bash install_runner.sh bots /home/bots/TT <token>
#
# Get the token (valid one hour, used once) from a machine logged in to GitHub
# as the repository owner:
#   GH_HOST=github.com gh api -X POST repos/daring667/tiktokloaderhub_bot/actions/runners/registration-token --jq .token
#
# Nothing is changed until the checks in step 1 pass. See deploy/RUNNER_SETUP.md.
set -euo pipefail

RUN_USER=${1:?usage: sudo bash install_runner.sh <run-user> <checkout-dir> <registration-token>}
CHECKOUT=${2:?missing <checkout-dir>}
TOKEN=${3:?missing <registration-token>}
SERVICE=${SERVICE:-tiktokbot.service}
REPO_URL=${REPO_URL:-https://github.com/daring667/tiktokloaderhub_bot}
LABEL=homeserver

step() { printf '\n== %s\n' "$*"; }
fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
as_user() { sudo -H -u "$RUN_USER" "$@"; }
g() { as_user git -c safe.directory="$CHECKOUT" -C "$CHECKOUT" "$@"; }

[ "$(id -u)" -eq 0 ] || fail "run this with sudo"
id "$RUN_USER" >/dev/null 2>&1 || fail "no such user: $RUN_USER"
USER_HOME=$(getent passwd "$RUN_USER" | cut -d: -f6)
RUNNER_DIR="$USER_HOME/actions-runner"

step "1/4 Checking what the deploy will act on (as $RUN_USER)"
as_user test -d "$CHECKOUT/.git" || fail "$CHECKOUT is not a git checkout readable by $RUN_USER"
as_user test -x "$CHECKOUT/venv/bin/python" || fail "no virtualenv at $CHECKOUT/venv"
systemctl cat "$SERVICE" >/dev/null 2>&1 || fail "unit $SERVICE is not installed"

REMOTE=$(g remote get-url origin 2>/dev/null || echo "none")
echo "remote  : $REMOTE"
echo "HEAD    : $(g log -1 --format='%h %ad %s' --date=short)"
echo "VERSION : $(as_user cat "$CHECKOUT/VERSION" 2>/dev/null || echo unknown)"
echo "python  : $(as_user "$CHECKOUT/venv/bin/python" --version 2>&1)"
echo "dirty   : $(g status --porcelain --untracked-files=no | wc -l) tracked file(s) with local changes (a deploy stashes them first)"
case "$REMOTE" in
  *daring667/tiktokloaderhub_bot*) ;;
  *) echo "WARNING: origin does not look like daring667/tiktokloaderhub_bot; a deploy would pull from there" ;;
esac
UNIT_USER=$(systemctl show -p User --value "$SERVICE")
[ "$UNIT_USER" = "$RUN_USER" ] || echo "WARNING: $SERVICE runs as '${UNIT_USER:-root}', not $RUN_USER"

step "2/4 Letting $RUN_USER restart $SERVICE, and nothing else"
SYSTEMCTL=$(command -v systemctl)
JOURNALCTL=$(command -v journalctl)
# Exact commands, no wildcards: a wildcard on journalctl would let it start a
# pager as root, and a pager is a shell escape.
RULE="$RUN_USER ALL=(root) NOPASSWD: $SYSTEMCTL restart $SERVICE, $JOURNALCTL -u $SERVICE -n 50 --no-pager"
TMP=$(mktemp)
printf '%s\n' "$RULE" > "$TMP"
visudo -cf "$TMP" >/dev/null || { rm -f "$TMP"; fail "the generated sudoers rule did not validate"; }
install -m 440 -o root -g root "$TMP" /etc/sudoers.d/tiktokbot-deploy
rm -f "$TMP"
echo "$RULE"

step "3/4 Installing the runner in $RUNNER_DIR"
case "$(uname -m)" in
  x86_64)  ARCH=x64 ;;
  aarch64) ARCH=arm64 ;;
  *) fail "unsupported CPU: $(uname -m)" ;;
esac

if [ ! -x "$RUNNER_DIR/config.sh" ]; then
  VER=$(curl -fsS https://api.github.com/repos/actions/runner/releases/latest | grep -oP '"tag_name":\s*"v\K[^"]+' || true)
  [ -n "$VER" ] || fail "could not work out the latest runner version"
  echo "downloading runner v$VER ($ARCH)"
  as_user mkdir -p "$RUNNER_DIR"
  as_user curl -fsSL -o "$RUNNER_DIR/runner.tar.gz" \
    "https://github.com/actions/runner/releases/download/v${VER}/actions-runner-linux-${ARCH}-${VER}.tar.gz"
  as_user tar xzf "$RUNNER_DIR/runner.tar.gz" -C "$RUNNER_DIR"
  as_user rm -f "$RUNNER_DIR/runner.tar.gz"
else
  echo "runner files already present, reusing them"
fi

# Libraries the bundled .NET runtime needs (libicu and friends). Uses the
# system package manager, which is why this step needs root.
"$RUNNER_DIR/bin/installdependencies.sh"

if as_user test -f "$RUNNER_DIR/.runner"; then
  echo "this runner is already registered, leaving its registration alone"
else
  as_user bash -c 'cd "$1" && ./config.sh --url "$2" --token "$3" --name homeserver --labels "$4" --unattended --replace' \
    _ "$RUNNER_DIR" "$REPO_URL" "$TOKEN" "$LABEL"
fi

# With SELinux enforcing, systemd refuses to execute a script that lives in a
# home directory (labelled user_home_t): the service dies instantly with
# status=203/EXEC and "SELinux is preventing /usr/lib/systemd/systemd from
# execute access on runsvc.sh". The fix that setroubleshoot suggests -- an
# audit2allow module -- would let systemd execute *any* file in *any* home
# directory. Labelling only the runner's own directory as executable does the
# job without that, and `semanage` makes it survive a relabel.
if command -v getenforce >/dev/null 2>&1 && [ "$(getenforce)" = "Enforcing" ]; then
  step "SELinux is enforcing: marking $RUNNER_DIR as executable for services"
  command -v semanage >/dev/null 2>&1 || fail "semanage is missing (dnf install policycoreutils-python-utils)"
  semanage fcontext -a -t bin_t "$RUNNER_DIR(/.*)?" 2>/dev/null \
    || semanage fcontext -m -t bin_t "$RUNNER_DIR(/.*)?"
  restorecon -R "$RUNNER_DIR"
fi

step "4/4 Starting the runner as a service"
cd "$RUNNER_DIR"
./svc.sh install "$RUN_USER" || echo "(service already installed?)"
./svc.sh start
sleep 3
UNIT=$(cat "$RUNNER_DIR/.service" 2>/dev/null || true)
[ -n "$UNIT" ] || fail "no .service file in $RUNNER_DIR, so the unit name is unknown"
# `svc.sh start` exits 0 even when the service dies a moment later, so ask
# systemd rather than trusting it.
if ! systemctl is-active --quiet "$UNIT"; then
  systemctl status "$UNIT" --no-pager -l | head -12 || true
  fail "the runner service is not running. Look at: journalctl -u $UNIT -n 30 --no-pager  and  journalctl -t setroubleshoot --since -10min -o cat"
fi
systemctl status "$UNIT" --no-pager | head -4

printf '\nDone. The runner should show as Idle under Settings > Actions > Runners.\n'
