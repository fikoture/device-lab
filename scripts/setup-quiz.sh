#!/usr/bin/env bash
# setup-quiz.sh
# Installs the RyanAI Soru Makinesi (endless practice questions from Ollama) on the AI server, port 8091.
# Questions use only topics already taught (ai/quiz/topics.json); every question is checked before it is shown.
#
# Usage: sudo ./setup-quiz.sh
#   First run: it asks for your admin account name, then its password (typed, not shown).
# Users:  sudo ryanai-quiz-user add <name> | passwd <name> | remove <name> | list   (each user: own progress)
# Open: http://<aiserver-ip>:8091   (LAN / Tailscale only. NEVER port-forward 8091: this app runs code.)
# Update later: git pull, then run this script again (keeps accounts and scores).

set -euo pipefail
if [ "$(id -u)" -ne 0 ]; then echo "Run with sudo: sudo $0" >&2; exit 1; fi

HERE="$(cd "$(dirname "$0")/.." && pwd)"
DIR=/opt/ryanai-quiz
DATA=/var/lib/ryanai-quiz
SVC_USER=ryanai-quiz

apt-get install -y python3-venv curl xz-utils bubblewrap   # bubblewrap = the sandbox that runs users' code
# TypeScript questions need Node 22.6+ (runs .ts directly). Ubuntu's own nodejs is older, so if the system node
# cannot do it, install the official Node 22 build from nodejs.org into /opt/node22 (checksum verified).
NODE_BIN=""
if command -v node >/dev/null && node --experimental-strip-types -e "const x: number = 1" >/dev/null 2>&1; then
    NODE_BIN="$(command -v node)"
else
    NV=v22.12.0
    ARCH="$(uname -m)"; case "$ARCH" in x86_64) NA=x64 ;; aarch64) NA=arm64 ;; *) NA="" ;; esac
    if [ -n "$NA" ] && [ ! -x /opt/node22/bin/node ]; then
        T="$(mktemp -d)"
        curl -fsSL "https://nodejs.org/dist/$NV/node-$NV-linux-$NA.tar.xz" -o "$T/node.tar.xz"
        curl -fsSL "https://nodejs.org/dist/$NV/SHASUMS256.txt" -o "$T/SHASUMS256.txt"
        (cd "$T" && grep " node-$NV-linux-$NA.tar.xz\$" SHASUMS256.txt | sed "s/node-$NV-linux-$NA.tar.xz/node.tar.xz/" | sha256sum -c -)
        mkdir -p /opt/node22 && tar -xJf "$T/node.tar.xz" -C /opt/node22 --strip-components=1
        rm -rf "$T"
    fi
    [ -x /opt/node22/bin/node ] && NODE_BIN=/opt/node22/bin/node
fi
if [ -n "$NODE_BIN" ]; then echo "Node $($NODE_BIN --version) at $NODE_BIN: TypeScript questions ON"
else echo "No usable Node: TypeScript coding questions OFF (Python, concept and TS multiple choice still work)."; fi

id "$SVC_USER" >/dev/null 2>&1 || useradd --system --home-dir "$DIR" --shell /usr/sbin/nologin "$SVC_USER"
mkdir -p "$DIR" "$DATA"
python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install --upgrade pip
"$DIR/venv/bin/pip" install fastapi "uvicorn[standard]" httpx
cp "$HERE/ai/quiz/quiz_app.py" "$HERE/ai/quiz/quiz_ui.html" "$HERE/ai/quiz/topics.json" "$HERE/ai/quiz/seed.json" "$DIR/"
mkdir -p "$DIR/static" && cp -r "$HERE"/ai/quiz/static/* "$DIR/static/"
# Code editor: Monaco (the editor inside VS Code), served from this server so it also works without internet.
# Pinned version + checksum from the npm registry; skipped if already installed.
MONACO=0.52.2; MONACO_SHA1=53c75a6fcc6802684e99fd1b2700299857002205
if [ ! -f "$DIR/static/monaco/.v$MONACO" ]; then
    T="$(mktemp -d)"
    curl -fsSL "https://registry.npmjs.org/monaco-editor/-/monaco-editor-$MONACO.tgz" -o "$T/m.tgz"
    echo "$MONACO_SHA1  $T/m.tgz" | sha1sum -c -
    tar -xzf "$T/m.tgz" -C "$T" package/min/vs
    rm -rf "$DIR/static/monaco" && mkdir -p "$DIR/static/monaco" && mv "$T/package/min/vs" "$DIR/static/monaco/vs"
    touch "$DIR/static/monaco/.v$MONACO"
    rm -rf "$T"
fi

ENV=/etc/ryanai-quiz.env
# Fastest model that still writes these beginner questions well on the GTX 1060. Every question is checked by
# running it, so a wrong one is thrown away, never shown. To go back: QUIZ_MODEL=qwen2.5-coder:7b in $ENV.
MODEL=qwen2.5-coder:3b
if [ ! -f "$ENV" ]; then
    cat > "$ENV" <<CONF
QUIZ_DATA=$DATA
OLLAMA_URL=http://127.0.0.1:11434
QUIZ_MODEL=$MODEL
CONF
fi
sed -i "/^QUIZ_PIN=/d" "$ENV"      # the PIN is replaced by user accounts
sed -i "/^QUIZ_NODE=/d" "$ENV"
[ -n "$NODE_BIN" ] && echo "QUIZ_NODE=$NODE_BIN" >> "$ENV"
if ! grep -q "^QUIZ_MODEL=" "$ENV"; then echo "QUIZ_MODEL=$MODEL" >> "$ENV"; fi
sed -i "s/^QUIZ_MODEL=qwen2.5-coder:7b$/QUIZ_MODEL=$MODEL/" "$ENV"     # one-time move from 7b to the faster 3b
ollama pull "$(grep '^QUIZ_MODEL=' "$ENV" | cut -d= -f2)"
# Chat, hints and worked examples talk to the learner: they use the bigger, more accurate 7b model.
if ! grep -q "^QUIZ_CHAT_MODEL=" "$ENV"; then echo "QUIZ_CHAT_MODEL=qwen2.5-coder:7b" >> "$ENV"; fi
ollama pull "$(grep '^QUIZ_CHAT_MODEL=' "$ENV" | cut -d= -f2)"
chmod 600 "$ENV"
chown -R "$SVC_USER":"$SVC_USER" "$DIR" "$DATA"
chmod 700 "$DATA"

cat > /etc/systemd/system/ryanai-quiz.service <<UNIT
[Unit]
Description=RyanAI Soru Makinesi (practice questions)
After=network-online.target ollama.service

[Service]
User=$SVC_USER
EnvironmentFile=$ENV
WorkingDirectory=$DIR
ExecStart=$DIR/venv/bin/uvicorn quiz_app:app --host 0.0.0.0 --port 8091
Restart=on-failure
NoNewPrivileges=true
PrivateTmp=true
TasksMax=256
MemoryMax=3G
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$DATA

[Install]
WantedBy=multi-user.target
UNIT

# Topic list: the app itself takes the newest topics.json from GitHub when it starts, when the page opens, and when
# the teacher calls POST /api/sync after a lesson. No hourly timer any more (remove the old one if it is there).
systemctl disable --now ryanai-quiz-sync.timer 2>/dev/null || true
rm -f /etc/systemd/system/ryanai-quiz-sync.timer /etc/systemd/system/ryanai-quiz-sync.service /usr/local/bin/ryanai-quiz-sync

# Accounts: a small command for adding users (runs the app's own CLI as the service user, with its settings).
cat > /usr/local/bin/ryanai-quiz-user <<CLI
#!/usr/bin/env bash
# sudo ryanai-quiz-user add <name> [--admin] | passwd <name> | remove <name> | list
set -e
if [ "\$(id -u)" -ne 0 ]; then echo "Run with sudo" >&2; exit 1; fi
cd $DIR
exec sudo -u $SVC_USER env \$(grep -v '^#' $ENV | xargs) $DIR/venv/bin/python $DIR/quiz_app.py user "\$@"
CLI
chmod 755 /usr/local/bin/ryanai-quiz-user
cat > /usr/local/bin/ryanai-quiz-status <<CLI
#!/usr/bin/env bash
# What the Soru Makinesi is doing right now and how full the question bank is.
set -e
if [ "\$(id -u)" -ne 0 ]; then exec sudo "\$0" "\$@"; fi
cd $DIR
exec sudo -u $SVC_USER env \$(grep -v '^#' $ENV | xargs) $DIR/venv/bin/python $DIR/quiz_app.py status
CLI
chmod 755 /usr/local/bin/ryanai-quiz-status
if [ -z "$(ryanai-quiz-user list 2>/dev/null)" ]; then
    echo; echo "No accounts yet. Create your admin account (your old scores move to it)."
    read -r -p "Admin name (letters/numbers, e.g. fikret): " ADMIN
    ryanai-quiz-user add "$ADMIN" --admin
fi

systemctl daemon-reload
systemctl enable ryanai-quiz
systemctl restart ryanai-quiz   # restart so an update takes effect
sleep 2
systemctl --no-pager --lines=5 status ryanai-quiz || true
IP="$(hostname -I | awk '{print $1}')"
echo
echo "Ready: http://$IP:8091"
if sudo -u $SVC_USER $DIR/venv/bin/python -c "import sys; sys.path.insert(0, '$DIR'); import quiz_app; sys.exit(0 if quiz_app.SANDBOX else 1)" 2>/dev/null; then
    echo "Code sandbox: ON (users' code runs with no network and no access to the app's files)"
else
    echo "Code sandbox: OFF (bubblewrap did not work). Only admins can run code; others get multiple choice only."
fi
echo "Add a user: sudo ryanai-quiz-user add <name>"
