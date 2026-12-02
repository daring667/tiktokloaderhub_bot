#!/usr/bin/env bash
# Makes a machine that doubles as a laptop behave like an always-on server.
# Run as root, once; it is safe to run again:
#
#   sudo bash harden_server.sh
#
# What it fixes, each of which was observed on the production laptop:
#   1. It could suspend. systemd-logind logged "Power key pressed short" then
#      "The system will suspend now!" and the machine slept, although
#      HandleLidSwitch=ignore was already set. The lid is one of several ways
#      in: the power button, an idle timeout and the desktop's own menu all end
#      at the same sleep targets, so those are masked rather than each trigger
#      being chased separately.
#   2. The journal lived in memory only, so after any reboot or hang there was
#      nothing left to explain it.
#   3. The GitHub runner service has no restart policy, so if it ever died the
#      deploys would stop without a sound.
#   4. The laptop was reported to fall into airplane mode with the lid closed
#      and stay unreachable until someone rebooted it by hand (the previous boot
#      ended in a "crash" after 4 days 22 hours, with the host offline for about
#      eighteen of them). The cause was NOT established: that boot's journal was
#      memory-only and is gone, which is what step 2 now prevents. So this does
#      not guess at the trigger; it removes the consequence. A server should never
#      sit in airplane mode, so any soft block of a radio is undone at once.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "ERROR: run this with sudo" >&2; exit 1; }
step() { printf '\n== %s\n' "$*"; }

step "1/4 Never suspend"
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
mkdir -p /etc/systemd/logind.conf.d
cat > /etc/systemd/logind.conf.d/50-always-on.conf <<'EOF'
[Login]
HandlePowerKey=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
IdleAction=ignore
EOF

step "2/4 Keep the journal across reboots (capped at 500 MB)"
mkdir -p /var/log/journal /etc/systemd/journald.conf.d
systemd-tmpfiles --create --prefix /var/log/journal
cat > /etc/systemd/journald.conf.d/50-persistent.conf <<'EOF'
[Journal]
Storage=persistent
SystemMaxUse=500M
EOF

step "3/4 Restart the runner service if it dies"
RUNNERS=$(systemctl list-unit-files --no-legend 'actions.runner.*.service' | awk '{print $1}')
if [ -z "$RUNNERS" ]; then
  echo "no GitHub runner service installed here, skipping"
fi
for unit in $RUNNERS; do
  mkdir -p "/etc/systemd/system/$unit.d"
  printf '[Service]\nRestart=always\nRestartSec=10\n' > "/etc/systemd/system/$unit.d/restart.conf"
  echo "$unit"
done

step "4/4 Undo airplane mode whenever it happens"
RFKILL=$(command -v rfkill || true)
if [ -z "$RFKILL" ]; then
  echo "rfkill is not installed, skipping"
else
  # Soft blocks only: a hardware switch cannot be undone from software, and
  # this does not try. The unblock itself produces a change event with soft=0,
  # which the rule does not match, so it cannot loop.
  cat > /etc/udev/rules.d/90-no-airplane-mode.rules <<EOF
SUBSYSTEM=="rfkill", ACTION=="change", ATTR{soft}=="1", RUN+="$RFKILL unblock all"
EOF
  udevadm control --reload
  # Prove the mechanism on Bluetooth: blocking Wi-Fi here would cut the very
  # session this script is probably running in.
  if LC_ALL=C "$RFKILL" list bluetooth 2>/dev/null | grep -q .; then
    "$RFKILL" block bluetooth
    sleep 2
    if [ "$(LC_ALL=C "$RFKILL" -n -o SOFT list bluetooth | head -1)" = "unblocked" ]; then
      echo "self-test passed: a blocked radio was unblocked again"
    else
      echo "WARNING: self-test failed, the rule did not undo a soft block" >&2
    fi
  else
    echo "no Bluetooth radio to self-test on; rule installed but unproven here"
  fi
fi

systemctl daemon-reload
systemctl restart systemd-journald
systemctl restart systemd-logind
journalctl --flush || true

step "Result"
for t in sleep.target suspend.target hibernate.target hybrid-sleep.target; do
  printf '%-22s %s\n' "$t" "$(systemctl is-enabled "$t" 2>&1 || true)"
done
printf 'journal on disk       %s\n' "$( [ -d /var/log/journal ] && echo yes || echo NO )"
printf 'airplane-mode rule    %s\n' "$( [ -f /etc/udev/rules.d/90-no-airplane-mode.rules ] && echo installed || echo "not installed" )"
for unit in $RUNNERS; do
  printf '%s restart=%s\n' "$unit" "$(systemctl show -p Restart --value "$unit")"
done
