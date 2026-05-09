<<<<<<< HEAD
# 🐾 ALL PETS Kiosk — Rocky Pet Advisor

## Run in GitHub Codespaces (no install needed)

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/YOUR_GITHUB_USERNAME/allpets-kiosk)

> Replace `YOUR_GITHUB_USERNAME` with your actual GitHub username in the link above after pushing.

---

### Steps

1. Open this repo on GitHub
2. Click the green **Code** button → **Codespaces** tab → **Create codespace on main**
3. Wait about **3 minutes** — setup runs automatically
4. When done, a browser tab opens labelled **🐾 ALL PETS Kiosk** — click it
5. Password: **allpets**
6. Back in the VS Code terminal, type:
   ```
   bash ~/run_kiosk.sh
   ```
7. The kiosk window opens — log in to **claude.ai** when prompted
8. Done! The kiosk goes to idle and waits for a visitor

---

## Run locally (Windows / Mac / Linux)

```bash
git clone https://github.com/YOUR_GITHUB_USERNAME/allpets-kiosk.git
cd allpets-kiosk
pip install -r requirements.txt
python main.py
```

---

## Folder structure

```
allpets-kiosk/
├── .devcontainer/
│   ├── devcontainer.json   ← Codespaces config
│   └── setup.sh            ← auto-install script
├── images/
│   ├── allpetslogo.png     ← required
│   └── *.jpg / *.png       ← slideshow images
├── main.py                 ← the kiosk app
├── requirements.txt
└── README.md
```
=======
# allpets_kiosk
This repo contains the allpets kiosk demo code
>>>>>>> 501b61208ec83cff7e8b3738cc12a717987dc5f8
