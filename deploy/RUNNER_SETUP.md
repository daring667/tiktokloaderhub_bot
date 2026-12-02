# Deploy runner

`.github/workflows/deploy.yml` deploys on every push to `master` by running a
job on a **self-hosted runner that lives on the production server**. Nothing
deploys until that runner exists and is online -- until then the `deploy` job
sits in the queue without an error.

The workflow matches `self-hosted`, `Linux` and the custom label `homeserver`.
It does not match CPU architecture, so the same setup works on x86_64 and ARM64.

## Production layout (homeserver, CentOS Stream 9, SELinux enforcing)

- The bot runs as user `bots` from `/home/bots/TT` (`tiktokbot.service`).
  `/home/bots` is mode 0700, so only `bots` and root can read the checkout.
- The runner therefore has to run as `bots` too, and the workflow needs
  `DEPLOY_DIR=/home/bots/TT` (a repository variable; the default is
  `$HOME/tiktokloaderhub_bot`).

## Install

1. On a machine logged in to GitHub as the repository owner, get a token (valid
   one hour, used once) and set the checkout location:

   ```bash
   GH_HOST=github.com gh api -X POST repos/daring667/tiktokloaderhub_bot/actions/runners/registration-token --jq .token
   GH_HOST=github.com gh variable set DEPLOY_DIR --repo daring667/tiktokloaderhub_bot --body /home/bots/TT
   ```

2. On the server, as a user who can `sudo`:

   ```bash
   sudo bash install_runner.sh bots /home/bots/TT <TOKEN>
   ```

   The script first reads the checkout as `bots` (remote, HEAD, VERSION, Python
   version, local changes) and changes nothing until those checks pass. Then it:

   - writes `/etc/sudoers.d/tiktokbot-deploy`, validated with `visudo`, allowing
     `bots` to run exactly `systemctl restart tiktokbot.service` and
     `journalctl -u tiktokbot.service -n 50 --no-pager` as root. No wildcards:
     a wildcard on `journalctl` would let it start a pager as root, and a pager
     is a shell escape;
   - downloads the latest runner into `/home/bots/actions-runner`, installs the
     libraries its .NET runtime needs with the system package manager, and
     registers it as `homeserver` with the label `homeserver`;
   - installs and starts it as a systemd service running as `bots`.

3. Confirm it shows as **Idle** under Settings > Actions > Runners. The queued
   `deploy` job then starts on its own.

The workflow's first step re-checks the checkout, the virtualenv, the systemd
unit and the sudo rule on every run and fails naming whichever is missing.

## Keep the machine awake, and the runner alive

```bash
sudo bash harden_server.sh
```

It masks the sleep targets (the lid is only one of several ways a laptop falls
asleep: the power button and an idle timeout end at the same place), keeps the
journal across reboots, and gives the runner service `Restart=always`. The unit
`svc.sh` generates has no restart policy, so without this a runner that dies
stops deploying silently. It also installs a udev rule that undoes any soft
radio block, so airplane mode cannot keep the machine offline. Safe to run again.

## If something does not work

- **The service dies at once with `status=203/EXEC` (SELinux).** The journal says
  "SELinux is preventing /usr/lib/systemd/systemd from execute access on
  runsvc.sh": a script in a home directory is labelled `user_home_t`, which
  systemd may not execute. `install_runner.sh` now handles it; to fix an
  existing install by hand:

  ```bash
  sudo semanage fcontext -a -t bin_t '/home/bots/actions-runner(/.*)?'
  sudo restorecon -R /home/bots/actions-runner
  sudo systemctl restart actions.runner.daring667-tiktokloaderhub_bot.homeserver.service
  ```

  Do not take setroubleshoot's `audit2allow` suggestion: it would let systemd
  execute any file in any home directory, where this labels one directory.
  Read the denial with `journalctl -t setroubleshoot --since -10min -o cat`;
  `darling` can read the journal, root is only needed for the audit log.
- **`deploy` stays queued.** No online runner carries all of `self-hosted`,
  `Linux` and `homeserver`. List them:

  ```bash
  GH_HOST=github.com gh api repos/daring667/tiktokloaderhub_bot/actions/runners --jq '.runners[] | "\(.id)\t\(.name)\t\(.status)\t\([.labels[].name] | join(","))"'
  ```

- **Retire a runner that no longer exists** (the old `debian`, on the retired box):

  ```bash
  GH_HOST=github.com gh api -X DELETE repos/daring667/tiktokloaderhub_bot/actions/runners/<ID>
  ```

## Security

The repository is public. Do not let workflows triggered by pull requests from
forks run on this runner -- they could execute arbitrary code on the production
server. The `deploy` job only runs for pushes to `master`. Also set
Settings > Actions > General > *Fork pull request workflows* to require
approval for all outside collaborators.
