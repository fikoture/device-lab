#!/usr/bin/env bash
# setup-quiz.sh
# Installs the RyanAI Soru Makinesi (endless practice questions from Ollama) on the AI server, port 8091.
# Questions use only topics already taught (ai/quiz/topics.json); every question is checked before it is shown.
#
# Usage: sudo ./setup-quiz.sh
#   It asks for a PIN (typed, not shown). The browser asks for this PIN once.
# Open: http://<aiserver-ip>:8091   (LAN only. NEVER port-forward 8091: this app runs the code you type.)
# Update later: git pull, then run this script again (keeps the PIN and your scores).

set -euo pipefail
if [ "$(id -u)" -ne 0 ]; then echo "Run with sudo: sudo $0" >&2; exit 1; fi

HERE="$(cd "$(dirname "$0")/.." && pwd)"
DIR=/opt/ryanai-quiz
DATA=/var/lib/ryanai-quiz
SVC_USER=ryanai-quiz

apt-get install -y python3-venv nodejs
if node --experimental-strip-types -e "const x: number = 1" >/dev/null 2>&1; then
    echo "Node $(node --version): TypeScript questions ON"
else
    echo "Node is missing or older than 22.6: TypeScript questions OFF (Python and concept questions still work)."
fi

id "$SVC_USER" >/dev/null 2>&1 || useradd --system --home-dir "$DIR" --shell /usr/sbin/nologin "$SVC_USER"
mkdir -p "$DIR" "$DATA"
python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install --upgrade pip
"$DIR/venv/bin/pip" install fastapi "uvicorn[standard]" httpx
cp "$HERE/ai/quiz/quiz_app.py" "$HERE/ai/quiz/quiz_ui.html" "$HERE/ai/quiz/topics.json" "$HERE/ai/quiz/seed.json" "$DIR/"
mkdir -p "$DIR/static" && cp "$HERE"/ai/quiz/static/* "$DIR/static/"

ENV=/etc/ryanai-quiz.env
# Fastest model that still writes these beginner questions well on the GTX 1060. Every question is checked by
# running it, so a wrong one is thrown away, never shown. To go back: QUIZ_MODEL=qwen2.5-coder:7b in $ENV.
MODEL=qwen2.5-coder:3b
if [ ! -f "$ENV" ]; then
    read -r -s -p "Choose a PIN for the quiz page: " PIN; echo
    [ -n "$PIN" ] || { echo "PIN cannot be empty." >&2; exit 1; }
    cat > "$ENV" <<CONF
QUIZ_DATA=$DATA
QUIZ_PIN=$PIN
OLLAMA_URL=http://127.0.0.1:11434
QUIZ_MODEL=$MODEL
CONF
fi
if ! grep -q "^QUIZ_MODEL=" "$ENV"; then echo "QUIZ_MODEL=$MODEL" >> "$ENV"; fi
sed -i "s/^QUIZ_MODEL=qwen2.5-coder:7b$/QUIZ_MODEL=$MODEL/" "$ENV"     # one-time move from 7b to the faster 3b
ollama pull "$(grep '^QUIZ_MODEL=' "$ENV" | cut -d= -f2)"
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
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$DATA

[Install]
WantedBy=multi-user.target
UNIT

# Keep the topic list in step with the lessons: every hour pull this repo and copy a fresh topics.json.
OWNER="$(stat -c %U "$HERE")"
cat > /usr/local/bin/ryanai-quiz-sync <<SYNC
#!/usr/bin/env bash
set -e
sudo -u $OWNER git -C "$HERE" pull --ff-only --quiet
install -o $SVC_USER -g $SVC_USER -m 644 "$HERE/ai/quiz/topics.json" "$DIR/topics.json"
SYNC
chmod 755 /usr/local/bin/ryanai-quiz-sync
cat > /etc/systemd/system/ryanai-quiz-sync.service <<UNIT
[Unit]
Description=Pull device-lab and refresh the quiz topic list
After=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/ryanai-quiz-sync
UNIT
cat > /etc/systemd/system/ryanai-quiz-sync.timer <<UNIT
[Unit]
Description=Refresh quiz topics every hour

[Timer]
OnBootSec=2min
OnUnitActiveSec=1h

[Install]
WantedBy=timers.target
UNIT

systemctl daemon-reload
systemctl enable ryanai-quiz
systemctl restart ryanai-quiz   # restart so an update takes effect
systemctl enable --now ryanai-quiz-sync.timer
sleep 2
systemctl --no-pager --lines=5 status ryanai-quiz || true
IP="$(hostname -I | awk '{print $1}')"
echo
echo "Ready: http://$IP:8091"
