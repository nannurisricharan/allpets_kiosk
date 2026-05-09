#!/bin/bash
set -e

echo ""
echo "=============================================="
echo "  ALL PETS Kiosk - Setting up environment"
echo "=============================================="
echo ""

# ── Step 1: System libraries ───────────────────────────────────────────────
echo "[1/4] Installing system libraries..."
sudo apt-get update -qq
sudo apt-get install -y -qq \
    libgl1-mesa-glx \
    libgl1-mesa-dri \
    libglib2.0-0 \
    libxcb1 \
    libxcb-xinerama0 \
    libxcb-icccm4 \
    libxcb-image0 \
    libxcb-keysyms1 \
    libxcb-randr0 \
    libxcb-render-util0 \
    libxcb-shape0 \
    libxkbcommon-x11-0 \
    libegl1-mesa \
    libdbus-1-3 \
    pulseaudio \
    pulseaudio-utils \
    alsa-utils \
    libasound2 \
    portaudio19-dev \
    mpg123 \
    flac \
    v4l-utils \
    2>/dev/null || true
echo "[1/4] Done."

# ── Step 2: Virtual audio (PulseAudio) ────────────────────────────────────
echo "[2/4] Setting up virtual audio..."
sudo mkdir -p /run/user/1000
sudo chown -R $(whoami):$(whoami) /run/user/1000 2>/dev/null || true
# Start PulseAudio with a virtual sink so pygame can play audio
pulseaudio --start --exit-idle-time=-1 2>/dev/null || true
sleep 1
pactl load-module module-null-sink   sink_name=virtual_speaker   2>/dev/null || true
pactl load-module module-null-source source_name=virtual_mic     2>/dev/null || true
pactl set-default-sink   virtual_speaker 2>/dev/null || true
pactl set-default-source virtual_mic     2>/dev/null || true
echo "[2/4] Done."

# ── Step 3: Python packages ────────────────────────────────────────────────
echo "[3/4] Installing Python packages (this takes ~2 minutes)..."
pip install --quiet --upgrade pip
pip install --quiet \
    PyQt6 \
    PyQt6-WebEngine \
    opencv-python \
    numpy \
    SpeechRecognition \
    edge-tts \
    pygame \
    pyaudio
echo "[3/4] Done."

# ── Step 4: Create the run script ─────────────────────────────────────────
echo "[4/4] Creating run script..."
cat > /home/codespace/run_kiosk.sh << 'RUN'
#!/bin/bash
# ── ALL PETS Kiosk launcher ──
echo ""
echo "Starting ALL PETS Kiosk..."
echo "Make sure the desktop tab is open first!"
echo "(Look for the tab labelled: 🐾 ALL PETS Kiosk — Click to open desktop)"
echo ""

# Restart PulseAudio if it stopped
pulseaudio --start --exit-idle-time=-1 2>/dev/null || true
pactl load-module module-null-sink   sink_name=virtual_speaker   2>/dev/null || true
pactl load-module module-null-source source_name=virtual_mic     2>/dev/null || true
pactl set-default-sink   virtual_speaker 2>/dev/null || true
pactl set-default-source virtual_mic     2>/dev/null || true

export DISPLAY=:1
export PULSE_SERVER=unix:/run/user/1000/pulse/native
export XDG_RUNTIME_DIR=/run/user/1000
export QT_QPA_PLATFORM=xcb
export QT_OPENGL=software
export QTWEBENGINE_DISABLE_SANDBOX=1
export QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --disable-gpu-compositing --no-sandbox --disable-dev-shm-usage --use-fake-ui-for-media-stream"

cd /workspaces/allpets-kiosk
python main.py
RUN

chmod +x /home/codespace/run_kiosk.sh
echo "[4/4] Done."

echo ""
echo "=============================================="
echo "  Setup complete!"
echo ""
echo "  HOW TO RUN THE KIOSK:"
echo ""
echo "  1. Open the desktop tab in your browser"
echo "     (labelled: 🐾 ALL PETS Kiosk)"
echo "     Password: allpets"
echo ""
echo "  2. In this terminal, run:"
echo "     bash ~/run_kiosk.sh"
echo ""
echo "  3. Log in to claude.ai when it opens"
echo ""
echo "  4. The kiosk starts automatically!"
echo "=============================================="
echo ""
