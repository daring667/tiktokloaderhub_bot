# Deploy runner

`.github/workflows/deploy.yml` deploys on every push to `master` by running a
job on a **self-hosted runner that lives on the production server**. Nothing
deploys until that runner exists and is online -- until then the `deploy` job
sits in the queue without an error.

The workflow matches `self-hosted`, `Linux` and the custom label `homeserver`.
It does not match CPU architecture, so the same setup works on x86_64 and ARM64.

## 1. Get a registration token (on a machine logged in to GitHub as the repo owner)

```bash
GH_HOST=github.com gh api -X POST repos/daring667/tiktokloaderhub_bot/actions/runners/registration-token --jq .token
```

The token is valid for one hour and is used once.

## 2. Install the runner (on the server, as the user that owns the bot checkout)

```bash
mkdir -p ~/actions-runner && cd ~/actions-runner
case "$(uname -m)" in x86_64) A=x64;; aarch64) A=arm64;; *) echo "unsupported: $(uname -m)"; exit 1;; esac
VER=$(curl -s https://api.github.com/repos/actions/runner/releases/latest | grep -oP '"tag_name":\s*"v\K[^"]+')
curl -sLO "https://github.com/actions/runner/releases/download/v${VER}/actions-runner-linux-${A}-${VER}.tar.gz"
tar xzf "actions-runner-linux-${A}-${VER}.tar.gz"
./config.sh --url https://github.com/daring667/tiktokloaderhub_bot --token <TOKEN> \
  --name homeserver --labels homeserver --unattended --replace
sudo ./svc.sh install "$USER" && sudo ./svc.sh start
```

## 3. Allow exactly the commands the deploy needs

The runner user must restart the unit and read its journal without a password
prompt, and nothing broader:

```bash
echo "$USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart tiktokbot.service, /usr/bin/journalctl -u tiktokbot.service *" \
  | sudo tee /etc/sudoers.d/tiktokbot-deploy >/dev/null
sudo chmod 440 /etc/sudoers.d/tiktokbot-deploy && sudo visudo -cf /etc/sudoers.d/tiktokbot-deploy
command -v systemctl journalctl   # both should be under /usr/bin
```

## 4. Where the checkout lives

The workflow uses `$HOME/tiktokloaderhub_bot` of the runner user. If it is
elsewhere:

```bash
GH_HOST=github.com gh variable set DEPLOY_DIR --repo daring667/tiktokloaderhub_bot --body /path/to/checkout
```

The workflow's first step checks the checkout, the virtualenv, the systemd unit
and the sudo rule, and fails with a message naming whichever is missing.

## 5. Retire runners that no longer exist

```bash
GH_HOST=github.com gh api repos/daring667/tiktokloaderhub_bot/actions/runners --jq '.runners[] | "\(.id)\t\(.name)\t\(.status)"'
GH_HOST=github.com gh api -X DELETE repos/daring667/tiktokloaderhub_bot/actions/runners/<ID>
```

## Security

The repository is public. Do not let workflows triggered by pull requests from
forks run on this runner -- they could execute arbitrary code on the production
server. The `deploy` job only runs for pushes to `master`. Also set
Settings -> Actions -> General -> *Fork pull request workflows* to require
approval for all outside collaborators.
