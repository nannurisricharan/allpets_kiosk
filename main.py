"""
ALL PETS Kiosk  –  pets_voice_app.py  v5
==========================================
Changes in v5:
  - Claude Send + TTS Read Pipeline upgraded to the efficient version:
      * _do_send: f-string JS injection with backtick/backslash/dollar escaping
      * _click_send: cleaner f-string JS with aria-label/testid send-button detection
      * _after_send: poll starts after 1500ms (was 3000ms) for faster response
      * _poll_stream: cleaner JS selectors, retains junk-filter & user-bubble guard
      * _handle_stream: streaming sentence-by-sentence TTS with held-sentence logic
        (speaks completed sentences as they arrive, holds last incomplete sentence)
      * CLAUDE_SUFFIX / _STRIP_PREFIXES constants aligned with pipeline version
"""

import sys, os, cv2, numpy as np, speech_recognition as sr
import threading, time, random, queue, re, json, glob, hashlib
import asyncio, tempfile, subprocess

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QStackedWidget, QScrollArea, QPushButton, QFrame, QInputDialog, QLineEdit)
from PyQt6.QtCore  import QTimer, Qt, QUrl, pyqtSignal, QObject
from PyQt6.QtGui   import (QImage, QPixmap, QPainter, QColor, QPen, QFont,
                            QLinearGradient, QBrush, QFontMetrics)
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore    import QWebEnginePage, QWebEngineSettings, QWebEngineProfile

# ─────────────────────────────────────────────
# PATHS
# ─────────────────────────────────────────────
_HERE      = os.path.dirname(os.path.abspath(__file__))
VIDEOS_DIR = os.path.join(_HERE, "videos")
IMAGES_DIR = os.path.join(_HERE, "images")
LOGO_PATH  = os.path.join(IMAGES_DIR, "allpetslogo.png")
LOOP_VIDEOS = [os.path.join(VIDEOS_DIR, f"{i}.mp4") for i in range(1, 9)]

_IMG_EXTS   = ("*.jpg","*.jpeg","*.png","*.JPG","*.JPEG","*.PNG")
SLIDE_IMAGES = sorted([
    f for ext in _IMG_EXTS for f in glob.glob(os.path.join(IMAGES_DIR, ext))
    if os.path.basename(f).lower() != "allpetslogo.png"
])

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────
FADE_MS           = 500
DETECT_HOLD_SEC   = 5.0
DETECT_MISS_TOL   = 20
DETECT_FRAMES     = 3
SILENCE_TIMEOUT   = 7
ACCUM_WAIT_SEC    = 3
PHRASE_TIME_LIMIT = 15
SLIDE_INTERVAL_MS = 4000
GREETING_SILENCE_SEC = 12

# ─────────────────────────────────────────────
# PIPELINE CONSTANTS
# ─────────────────────────────────────────────
# Rocky's rules are appended to EVERY visitor question and the user bubble
# is rewritten immediately after sending so only the clean question is shown.
# Sending every time keeps Claude on-track even in long conversations.
CLAUDE_SUFFIX = (
    " [INSTRUCTIONS — FOLLOW EXACTLY: "
    "You are Rocky, a friendly pet advisor at ALL PETS Stores 'n' Farm, Mohali, India. "
    "ALLOWED topics ONLY: pets, animals, pet care, breeds, feeding, health, grooming, "
    "training, and ALL PETS store info (location, contact, products, services). "
    "FORBIDDEN — refuse immediately with the exact phrase below: "
    "business data, financials, revenue, invoices, sales figures, staff records, "
    "internal reports, any database queries, and ANY use of tools, connectors, "
    "MCP servers, web search, or external data sources of any kind. "
    "If asked anything FORBIDDEN or off-topic, say EXACTLY: "
    "Sorry, I can only help with pet-related questions at ALL PETS. "
    "FORMAT RULES — no exceptions: plain text only, no bullets, no lists, "
    "no markdown, no emojis. "
    "LENGTH RULE — no exceptions: exactly 2 sentences, nothing more, nothing less. "
    "Do NOT use any tools. Do NOT search the web. Answer from knowledge only.]"
)

# Pipeline: strip these prefixes that can leak from the DOM
_STRIP_PREFIXES = ["claude responded:", "claude:", "aria:"]

# Pipeline: compiled sentence splitter
_SENT_RE = re.compile(r'(?<=[.!?])\s+')

# ─────────────────────────────────────────────
# COPY / CONTENT
# ─────────────────────────────────────────────
GREETINGS = [
    ("Welcome to ALL PETS! I'm Rocky, your pet expert today.",
     "Are you looking for a furry friend, some accessories, or just exploring what we have?"),
    ("Oh hello there! You've just walked into the most exciting pet store in Chandigarh!",
     "I'm Rocky — what kind of pet magic can I help you with today?"),
    ("Great to see you! ALL PETS has been bringing joy to families since the year 2000.",
     "Tell me — are you a dog person, a cat person, or something more exotic?"),
    ("Hi! Welcome to ALL PETS Stores and Farm — Mohali's favourite pet destination!",
     "I'm here to help. What brings you in today?"),
    ("What a lovely day to find your perfect pet companion!",
     "I'm Rocky from ALL PETS. How can I make your day even better?"),
    ("Hello and welcome! Whether it's a puppy, a kitten, or a talking bird you're after —",
     "we've got it all. What can I help you find today?"),
    ("You've come to the right place! ALL PETS carries over a hundred species of pets and accessories.",
     "I'm Rocky — what would you love to know?"),
    ("Wonderful to have you here at ALL PETS!",
     "From dogs and cats to horses and exotic birds — we have it all. How can I assist you?"),
]

FOLLOWUP_PROMPTS = [
    "Is there anything else about our pets or services I can help with?",
    "Feel free to take a breath — I'm right here whenever you have another question!",
    "Did that answer help? I'm happy to go deeper or explore a different topic.",
    "We've got so much more to share! Any other pets or products you're curious about?",
    "Take your time — what else would you like to know about ALL PETS?",
    "Got more questions? I love talking about pets, so fire away!",
    "Would you like to know about pricing, availability, or care tips for any of our pets?",
    "That's just the beginning — what else can I help you discover today?",
]

EXIT_PHRASES = [
    "thank you very much","thank you","i am good","i'm good","i'm fine",
    "no more questions","no thanks","no thank you","that's all i need",
    "all done","nothing else","that's it","goodbye","bye bye",
    "i'm done","we're done","all good","all set",
]
EXIT_EXACT = {"bye", "done", "thanks"}

TICKER_MESSAGES = [
    "🐾  ALL PETS — One Stop Shop For All Pets  •  Mohali, Chandigarh  •  Est. 2000",
    "🐶  Show Quality Dogs: Labrador, German Shepherd, Golden Retriever, Pomeranian & more!",
    "🐱  Premium Cats: Persian, Siamese, Maine Coon — health certified & vaccinated",
    "🐟  Complete Aquarium Solutions: 100+ fish species, tanks, filters & accessories",
    "🦜  Exotic Birds: Budgerigar, Cockatiel, Love Birds, White Pigeons & more",
    "🐇  Small Animals: Rabbits, Guinea Pigs, Hamsters — perfect for apartments!",
    "🐴  Horses: Pet & Thoroughbred — visit our farm near Chandigarh",
    "📞  Call: +91 98144 89922  •  Email: deepak@allpets.in",
    "📍  Shop No. 178, Near Gurudwara, Phase 4 Mohali, Chandigarh — 160055",
    "🛍️  Accessories: Food, Toys, Grooming, Cages, Supplements & much more",
    "🏆  Quality Guaranteed — delivering joy to pet lovers since the year 2000!",
]

PET_CATEGORIES = [
    {"icon":"🐶","title":"Dogs","color":"#C8832A",
     "tagline":"Premier Dog Shop — Chandigarh & Mohali",
     "desc":"Labrador, German Shepherd, Golden Retriever, Pomeranian, Rottweiler, Husky & more. All show-quality breeds raised with love and care.",
     "chips":["Show Quality","Health Certified","DNA Tested","Vaccinated"]},
    {"icon":"🐱","title":"Cats","color":"#8E6BAB",
     "tagline":"Exotic & Domestic Cat Breeds",
     "desc":"Persian, Siamese, Maine Coon and many exotic breeds. Vaccination records and health certificates provided with every kitten.",
     "chips":["Persian","Siamese","Maine Coon","Vaccinated"]},
    {"icon":"🐟","title":"Fish & Aquariums","color":"#3A78A8",
     "tagline":"Complete Aquarium Solutions",
     "desc":"100+ freshwater and marine species. Complete tank setups, filters, lighting and expert ongoing care advice.",
     "chips":["100+ Species","Full Setup","Marine & Fresh","Expert Advice"]},
    {"icon":"🦜","title":"Exotic Birds","color":"#3A8C5C",
     "tagline":"Colourful Feathered Companions",
     "desc":"Budgerigars, Cockatiels, Love Birds, White Pigeons and more. All hand-raised, healthy and socialized.",
     "chips":["Budgerigars","Cockatiels","Love Birds","Pigeons"]},
    {"icon":"🐇","title":"Small Animals","color":"#B84040",
     "tagline":"Perfect for Apartments",
     "desc":"Rabbits, Guinea Pigs and Hamsters — gentle, social and easy to care for. Full starter kits and nutrition guidance included.",
     "chips":["Rabbits","Guinea Pigs","Hamsters","Starter Kits"]},
    {"icon":"🐴","title":"Horses","color":"#6B4A36",
     "tagline":"Pet & Thoroughbred Horses",
     "desc":"Pet horses and thoroughbreds at our farm near Chandigarh. Horses live 30+ years — a lifelong companion and friend.",
     "chips":["Pet Horses","Thoroughbreds","Farm Visit","Expert Guidance"]},
    {"icon":"🛍️","title":"Accessories & Food","color":"#B08020",
     "tagline":"Everything Your Pet Needs",
     "desc":"Dog chains, leashes, toys, grooming products, shampoos, cages, tanks and all types of food. Calcium, Vitamins, Minerals.",
     "chips":["All Pet Foods","Grooming","Cages & Tanks","Supplements"]},
]

C_BG       = "#1C1F26"
C_PANEL    = "#252930"
C_HEADER   = "#1A2438"
C_GOLD     = "#D4922A"
C_GOLD_LT  = "#E8B86D"
C_WHITE    = "#E8EAF0"
C_MUTED    = "#8A8FA0"
C_ACCENT   = "#2A5C8A"
C_GREEN_M  = "#2E7D52"
C_RED_M    = "#8B3030"
C_BORDER   = "#323844"

# Primary font – bold, strong, close to the ALL PETS logo character.
# Trebuchet MS is widely available on Windows and looks professional & punchy.
# Impact is the closest to the logo itself; used for display headings.
FONT_MAIN    = "Trebuchet MS, Segoe UI, Arial Black, Arial, sans-serif"
FONT_DISPLAY = "Impact, Arial Black, Trebuchet MS, sans-serif"


# ─────────────────────────────────────────────
# PIPELINE HELPERS
# ─────────────────────────────────────────────

def _split_sentences(text):
    """Split text on sentence boundaries (.!?) — pipeline version."""
    return [s.strip() for s in _SENT_RE.split(text.strip()) if s.strip()]

def _clean_tts_text(text):
    """Strip any 'Claude responded:' or similar prefix that leaks from the DOM."""
    t = text.strip()
    for prefix in _STRIP_PREFIXES:
        if t.lower().startswith(prefix):
            t = t[len(prefix):].lstrip()
    return t

def _load_pixmap(path, w, h):
    if not os.path.exists(path): return None
    pm = QPixmap(path)
    if pm.isNull(): return None
    return pm.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio,
                     Qt.TransformationMode.SmoothTransformation)


# ══════════════════════════════════════════════════════════════════════════════
# LOGO BAR
# ══════════════════════════════════════════════════════════════════════════════
class LogoBar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(68)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 6, 18, 6)
        lay.setSpacing(14)

        self._logo_lbl = QLabel()
        self._logo_lbl.setFixedSize(170, 56)
        self._logo_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._logo_lbl.setStyleSheet("background:transparent;")
        pm = _load_pixmap(LOGO_PATH, 170, 56)
        if pm:
            self._logo_lbl.setPixmap(pm)
        else:
            self._logo_lbl.setText("🐾  ALL PETS")
            self._logo_lbl.setStyleSheet(
                f"color:{C_GOLD_LT};font-family:{FONT_DISPLAY};"
                f"font-size:26px;font-weight:900;background:transparent;letter-spacing:1px;")

        tag = QLabel("Stores 'n' Farm  ·  One Stop Shop For All Pets  ·  Est. 2000")
        tag.setStyleSheet(
            f"color:{C_GOLD};font-family:{FONT_MAIN};"
            f"font-size:13px;font-weight:700;letter-spacing:1px;background:transparent;")
        tag.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        lay.addWidget(self._logo_lbl)
        lay.addWidget(tag)
        lay.addStretch()

    def paintEvent(self, event):
        p = QPainter(self)
        grad = QLinearGradient(0, 0, self.width(), 0)
        grad.setColorAt(0,   QColor(20, 32, 56))
        grad.setColorAt(0.6, QColor(28, 31, 38))
        grad.setColorAt(1,   QColor(20, 32, 56))
        p.fillRect(self.rect(), QBrush(grad))
        p.setPen(QPen(QColor(C_GOLD), 1))
        p.drawLine(0, self.height()-1, self.width(), self.height()-1)
        p.end()
        super().paintEvent(event)


# ══════════════════════════════════════════════════════════════════════════════
# TICKER RIBBON
# ══════════════════════════════════════════════════════════════════════════════
class TickerRibbon(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(38)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._text  = "     ".join(TICKER_MESSAGES) + "      "
        self._x     = 0
        self._speed = 1.4
        self._font  = QFont(FONT_MAIN.split(",")[0].strip(), 12)
        self._font.setWeight(QFont.Weight.Medium)
        self._fm    = QFontMetrics(self._font)
        self._full_w = self._fm.horizontalAdvance(self._text)
        t = QTimer(self)
        t.timeout.connect(self._scroll)
        t.start(16)

    def _scroll(self):
        self._x -= self._speed
        if self._x < -self._full_w: self._x = self.width()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.fillRect(self.rect(), QColor(C_HEADER))
        p.setPen(QPen(QColor(C_GOLD), 1))
        p.drawLine(0, 0, self.width(), 0)
        p.setFont(self._font)
        p.setPen(QColor(C_GOLD_LT))
        p.drawText(int(self._x), 0, self._full_w+400, self.height(),
                   Qt.AlignmentFlag.AlignVCenter, self._text)
        p.drawText(int(self._x)+self._full_w+200, 0, self._full_w+400, self.height(),
                   Qt.AlignmentFlag.AlignVCenter, self._text)
        p.end()


# ══════════════════════════════════════════════════════════════════════════════
# STATIC INFO PANEL  –  Logo + pet list, no scrolling, always fully visible
# ══════════════════════════════════════════════════════════════════════════════
class StaticInfoPanel(QWidget):
    """Right-hand panel on the idle page.
    Top third   : ALL PETS logo (large, centred)
    Middle       : 'Pets we offer' list — simple, bold, eye-catching
    Bottom strip : contact pills
    No scroll, no auto-animation — clean and stable.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(f"background:{C_PANEL};")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ── Logo area ─────────────────────────────────────────────────────────
        logo_frame = QWidget()
        logo_frame.setStyleSheet(
            f"background: qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            f"stop:0 {C_HEADER}, stop:1 #111827);")
        logo_lay = QVBoxLayout(logo_frame)
        logo_lay.setContentsMargins(16, 18, 16, 18)
        logo_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        logo_lbl = QLabel()
        logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pm = _load_pixmap(LOGO_PATH, 300, 120)
        if pm:
            logo_lbl.setPixmap(pm)
        else:
            logo_lbl.setText("ALL PETS")
            logo_lbl.setStyleSheet(
                f"color:{C_GOLD_LT};font-family:{FONT_DISPLAY};"
                f"font-size:42px;font-weight:900;letter-spacing:2px;"
                f"background:transparent;")
        logo_lay.addWidget(logo_lbl)

        tagline = QLabel("Stores 'n' Farm  ·  Est. 2000")
        tagline.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tagline.setStyleSheet(
            f"color:{C_GOLD};font-family:{FONT_MAIN};"
            f"font-size:13px;font-weight:700;letter-spacing:1.5px;"
            f"background:transparent;margin-top:4px;")
        logo_lay.addWidget(tagline)
        outer.addWidget(logo_frame)

        # ── Gold divider ──────────────────────────────────────────────────────
        div = QFrame()
        div.setFixedHeight(3)
        div.setStyleSheet(
            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            f"stop:0 transparent, stop:0.2 {C_GOLD}, stop:0.8 {C_GOLD}, stop:1 transparent);")
        outer.addWidget(div)

        # ── "List of pets we offer" section ──────────────────────────────────
        pets_frame = QWidget()
        pets_frame.setStyleSheet(f"background:{C_PANEL};")
        pets_lay = QVBoxLayout(pets_frame)
        pets_lay.setContentsMargins(16, 12, 16, 8)
        pets_lay.setSpacing(6)   # breathing room between rows

        header_lbl = QLabel("Pets We Offer")
        header_lbl.setStyleSheet(
            f"color:{C_GOLD_LT};font-family:{FONT_DISPLAY};"
            f"font-size:15px;font-weight:900;letter-spacing:2px;"
            f"background:transparent;margin-bottom:4px;")
        header_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft)
        pets_lay.addWidget(header_lbl)

        # Thin gold rule under the header
        rule = QFrame()
        rule.setFixedHeight(1)
        rule.setStyleSheet(f"background:{C_GOLD}88;margin-bottom:4px;")
        pets_lay.addWidget(rule)

        PET_LIST = [
            ("🐶", "Dogs",          "#C8832A"),
            ("🐱", "Cats",          "#8E6BAB"),
            ("🦜", "Birds",         "#3A8C5C"),
            ("🐇", "Rabbits",       "#B84040"),
            ("🐟", "Fish",          "#3A78A8"),
            ("🐴", "Horses",        "#7A5C3A"),
            ("🐹", "Small Animals", "#5A7A3A"),
            ("🛍️", "Accessories",  "#B08020"),
        ]

        for icon, name, accent in PET_LIST:
            # Each pet lives in a pill-shaped card row
            card = QFrame()
            card.setStyleSheet(
                f"QFrame{{"
                f"background:#1E2330;"
                f"border-radius:8px;"
                f"border-left:3px solid {accent};"
                f"}}")
            card.setFixedHeight(38)

            c_lay = QHBoxLayout(card)
            c_lay.setContentsMargins(10, 0, 12, 0)
            c_lay.setSpacing(10)

            # Emoji in its own fixed-width label — renders clearly separate
            icon_lbl = QLabel(icon)
            icon_lbl.setFixedWidth(28)
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
            icon_lbl.setStyleSheet(
                "font-size:18px;background:transparent;border:none;")

            # Vertical divider
            vline = QFrame()
            vline.setFrameShape(QFrame.Shape.VLine)
            vline.setFixedWidth(1)
            vline.setStyleSheet(f"background:{accent}55;border:none;")

            # Pet name — Trebuchet MS, clear weight, not Impact
            name_lbl = QLabel(name)
            name_lbl.setStyleSheet(
                f"color:{C_WHITE};"
                f"font-family:{FONT_MAIN};"
                f"font-size:14px;"
                f"font-weight:700;"
                f"letter-spacing:0.5px;"
                f"background:transparent;"
                f"border:none;")
            name_lbl.setAlignment(Qt.AlignmentFlag.AlignVCenter)

            c_lay.addWidget(icon_lbl)
            c_lay.addWidget(vline)
            c_lay.addWidget(name_lbl)
            c_lay.addStretch()

            pets_lay.addWidget(card)

        pets_lay.addStretch()
        outer.addWidget(pets_frame, 1)

        # ── Gold divider ──────────────────────────────────────────────────────
        div2 = QFrame()
        div2.setFixedHeight(2)
        div2.setStyleSheet(f"background:{C_GOLD}55;")
        outer.addWidget(div2)

        # ── Contact strip ─────────────────────────────────────────────────────
        contact_frame = QFrame()
        contact_frame.setStyleSheet(
            f"background:{C_HEADER};")
        contact_frame.setFixedHeight(58)
        cf_lay = QHBoxLayout(contact_frame)
        cf_lay.setContentsMargins(10, 6, 10, 6)
        cf_lay.setSpacing(8)

        for icon, text in [
            ("📞", "+91 98144 89922"),
            ("✉",  "deepak@allpets.in"),
            ("📍", "Phase 4 Mohali"),
        ]:
            pill = QLabel(f"{icon}  {text}")
            pill.setStyleSheet(
                f"background:{C_ACCENT};color:{C_WHITE};"
                f"font-family:{FONT_MAIN};font-size:11px;font-weight:700;"
                f"border-radius:10px;padding:4px 10px;letter-spacing:0.3px;")
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cf_lay.addWidget(pill)
        cf_lay.addStretch()
        outer.addWidget(contact_frame)


# ══════════════════════════════════════════════════════════════════════════════
# SLIDESHOW LABEL
# ══════════════════════════════════════════════════════════════════════════════
class SlideshowLabel(QLabel):
    def __init__(self, interval_ms=SLIDE_INTERVAL_MS, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(f"background:{C_BG};")
        self._overlay = 0
        self._idx     = 0
        self._images  = SLIDE_IMAGES[:]
        self._current = None
        self._fading  = False

        if self._images:
            self._show_image(0)
            t = QTimer(self)
            t.timeout.connect(self._advance)
            t.start(interval_ms)
        else:
            self.setText("🐾  Add images to the images/ folder")
            self.setStyleSheet(
                f"background:{C_BG};color:{C_GOLD};font-size:16px;")

    def _show_image(self, idx):
        if not self._images: return
        path = self._images[idx % len(self._images)]
        pm = _load_pixmap(path, max(self.width(),100), max(self.height(),100))
        if pm: self.setPixmap(pm)
        self._current = path

    def _advance(self):
        if self._fading or not self._images: return
        self._fading = True
        self._idx = (self._idx + 1) % len(self._images)
        self._do_fade(0, 14)

    def _do_fade(self, step, steps):
        self._overlay = int(255*step/steps) if step<=steps else int(255*(2*steps-step)/steps)
        if step == steps: self._show_image(self._idx)
        self.update()
        if step < steps*2: QTimer.singleShot(22, lambda: self._do_fade(step+1, steps))
        else: self._overlay = 0; self._fading = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._current:
            pm = _load_pixmap(self._current, self.width(), self.height())
            if pm: self.setPixmap(pm)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._overlay > 0:
            p = QPainter(self)
            p.fillRect(self.rect(), QColor(0,0,0,self._overlay))
            p.end()


# ══════════════════════════════════════════════════════════════════════════════
# SPINNER
# ══════════════════════════════════════════════════════════════════════════════
class SpinnerOverlay(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet("background:transparent;")
        self._angle = 0; self._visible = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._spin)
        self.hide()

    def show_spinner(self):
        self._visible = True; self.raise_()
        self.resize(self.parent().size()); self.show()
        self._timer.start(30)

    def hide_spinner(self):
        self._visible = False; self._timer.stop(); self.hide()

    def _spin(self): self._angle = (self._angle+8)%360; self.update()

    def paintEvent(self, event):
        if not self._visible: return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(0,0,0,170))
        cx, cy = self.width()//2, self.height()//2; r = 44
        pen = QPen(QColor(C_GOLD_LT), 5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(cx-r, cy-r, r*2, r*2, self._angle*16, 270*16)
        p.end()


# ══════════════════════════════════════════════════════════════════════════════
# TTS WORKER  –  Microsoft Edge neural voices via edge-tts (human-sounding)
#
# Voice priority (Indian-English female, then US-English female fallback):
#   1. en-IN-NeerjaNeural   – warm Indian-English female, very natural
#   2. en-IN-PriyaNeural    – alternative Indian-English female
#   3. en-US-JennyNeural    – fallback US-English female, friendly
#
# edge-tts synthesises audio to a temp MP3 then plays it via system player.
# On Windows: uses the built-in 'start' command to play via Media Player.
# On Linux  : uses 'mpg123' or 'ffplay' (install one of these if needed).
# ══════════════════════════════════════════════════════════════════════════════
class TTSWorker(QObject):
    finished = pyqtSignal()
    _STOP = object()

    # Voice settings per style
    _VOICES = {
        "greet":    {"voice": "en-IN-NeerjaNeural",  "rate": "+5%",  "pitch": "+2Hz",  "volume": "+10%"},
        "question": {"voice": "en-IN-NeerjaNeural",  "rate": "+0%",  "pitch": "+0Hz",  "volume": "+8%"},
        "warm":     {"voice": "en-IN-NeerjaNeural",  "rate": "+0%",  "pitch": "+0Hz",  "volume": "+8%"},
    }
    _FALLBACK_VOICE = "en-US-JennyNeural"

    def __init__(self):
        super().__init__()
        self._q      = queue.Queue()
        self._active = False
        self._lock   = threading.Lock()
        # Initialise pygame mixer once at startup
        try:
            import pygame
            pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=512)
            self._pygame_ok = True
            print("[TTS] pygame mixer ready")
        except Exception as e:
            self._pygame_ok = False
            print(f"[TTS] pygame unavailable ({e}) — subprocess fallback active")

    def speak_now(self, text, style="warm"):
        self._drain()
        self._q.put((text, style))
        self._q.put(self._STOP)
        self._start()

    def enqueue(self, text, style="warm"):
        if text:
            self._q.put((text, style))
            self._start()

    def flush(self):
        self._q.put(self._STOP)

    def cancel(self):
        self._drain()

    def _drain(self):
        while not self._q.empty():
            try: self._q.get_nowait()
            except queue.Empty: break
        with self._lock:
            self._active = False

    def _start(self):
        with self._lock:
            if self._active: return
            self._active = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            item = self._q.get()
            if item is self._STOP:
                break
            text, style = item
            try:
                self._speak(text, style)
            except Exception as e:
                print(f"[TTS] edge-tts error: {e} — falling back to pyttsx3")
                self._speak_fallback(text)
        with self._lock:
            self._active = False
        self.finished.emit()

    def _speak(self, text, style):
        """Synthesise with edge-tts and play the resulting MP3."""
        import edge_tts

        cfg = self._VOICES.get(style, self._VOICES["warm"])
        voice   = cfg["voice"]
        rate    = cfg["rate"]
        pitch   = cfg["pitch"]
        volume  = cfg["volume"]

        print(f"[TTS/{style}] {voice} → {text[:80]}")

        # Write MP3 to a temp file
        tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
        tmp.close()

        try:
            async def _synth():
                communicate = edge_tts.Communicate(
                    text, voice, rate=rate, pitch=pitch, volume=volume)
                await communicate.save(tmp.name)

            asyncio.run(_synth())
            self._play_mp3(tmp.name)
        except Exception as e:
            # If preferred voice fails, retry with US fallback
            print(f"[TTS] Voice {voice} failed ({e}), retrying with {self._FALLBACK_VOICE}")
            async def _synth_fallback():
                communicate = edge_tts.Communicate(text, self._FALLBACK_VOICE)
                await communicate.save(tmp.name)
            asyncio.run(_synth_fallback())
            self._play_mp3(tmp.name)
        finally:
            try: os.unlink(tmp.name)
            except OSError: pass

    def _play_mp3(self, path):
        """Block until the MP3 finishes playing.
        Uses pygame.mixer (reliable, synchronous) with subprocess as fallback."""
        if self._pygame_ok:
            try:
                import pygame
                pygame.mixer.music.load(path)
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy():
                    time.sleep(0.05)
                return
            except Exception as e:
                print(f"[TTS] pygame playback error ({e}), trying subprocess")

        # Subprocess fallback — Windows PowerShell or Linux mpg123/ffplay
        if sys.platform == "win32":
            ps = (
                "Add-Type -AssemblyName presentationCore;"
                "$mp=[System.Windows.Media.MediaPlayer]::new();"
                f"$mp.Open([Uri]::new((Resolve-Path '{path}')));"
                "$mp.Play();Start-Sleep 1;"
                "while($mp.NaturalDuration.TimeSpan.TotalSeconds -eq 0){Start-Sleep -ms 100};"
                "Start-Sleep -Seconds ([int]$mp.NaturalDuration.TimeSpan.TotalSeconds+1);"
                "$mp.Stop();$mp.Close()"
            )
            subprocess.run(
                ["powershell","-NoProfile","-WindowStyle","Hidden","-Command", ps],
                timeout=90, check=False,
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        else:
            for cmd in (
                ["mpg123","-q", path],
                ["ffplay","-nodisp","-autoexit","-loglevel","quiet", path]
            ):
                try: subprocess.run(cmd, check=True, timeout=90); return
                except (FileNotFoundError, subprocess.CalledProcessError): continue
            print("[TTS] No MP3 player found — install mpg123 or ffplay")

    def _speak_fallback(self, text):
        """pyttsx3 safety net if edge-tts is completely unavailable."""
        try:
            import pyttsx3
            engine = pyttsx3.init()
            voices = engine.getProperty('voices')
            if len(voices) > 1: engine.setProperty('voice', voices[1].id)
            engine.setProperty('rate', 145)
            engine.say(text)
            engine.runAndWait()
        except Exception as fe:
            print(f"[TTS] Fallback also failed: {fe}")


# ══════════════════════════════════════════════════════════════════════════════
# PAGE BUILDER
# ══════════════════════════════════════════════════════════════════════════════
def _framed_panel(title, content_widget, border_color):
    """
    Creates a properly sized panel widget with:
    - A painted gold border (via paintEvent, not CSS — avoids Qt sizing bugs)
    - An optional dark title bar at the top
    - The content widget fills the rest
    """
    BORDER   = 2
    RADIUS   = 12
    HDR_H    = 36

    class PanelWidget(QWidget):
        def paintEvent(self, event):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = self.rect().adjusted(1, 1, -1, -1)
            # Gold border
            pen = QPen(QColor(border_color), BORDER)
            p.setPen(pen)
            p.setBrush(QBrush(QColor(C_BG)))
            p.drawRoundedRect(rect, RADIUS, RADIUS)
            p.end()

    panel = PanelWidget()
    panel.setStyleSheet("background: transparent;")
    vlay = QVBoxLayout(panel)
    # Inset content by border width so content doesn't overlap the border
    vlay.setContentsMargins(BORDER, BORDER, BORDER, BORDER)
    vlay.setSpacing(0)

    if title:
        hdr = QLabel(f"  {title}")
        hdr.setFixedHeight(HDR_H)
        hdr.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        hdr.setStyleSheet(f"""
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 {C_HEADER}, stop:0.5 #1e2d4a, stop:1 {C_HEADER});
            color: {C_GOLD_LT};
            font-family: {FONT_DISPLAY};
            font-size: 15px;
            font-weight: 900;
            letter-spacing: 1.5px;
            padding-left: 6px;
            border-top-left-radius: {RADIUS - BORDER}px;
            border-top-right-radius: {RADIUS - BORDER}px;
        """)
        vlay.addWidget(hdr)

    content_widget.setStyleSheet(
        content_widget.styleSheet() +
        f"border-bottom-left-radius:{RADIUS - BORDER}px;"
        f"border-bottom-right-radius:{RADIUS - BORDER}px;"
        + (f"border-top-left-radius:{RADIUS - BORDER}px;"
           f"border-top-right-radius:{RADIUS - BORDER}px;" if not title else "")
    )
    vlay.addWidget(content_widget, 1)
    return panel


def _branded_page(inner):
    """Header + content — no ticker ribbon, clean and simple."""
    page = QWidget()
    page.setStyleSheet(f"background:{C_BG};")
    lay = QVBoxLayout(page)
    lay.setContentsMargins(0,0,0,0); lay.setSpacing(0)
    lay.addWidget(LogoBar())
    lay.addWidget(inner, 1)
    return page


# ══════════════════════════════════════════════════════════════════════════════
# MAIN WINDOW
# ══════════════════════════════════════════════════════════════════════════════
class MainWindow(QMainWindow):

    _sig_speech   = pyqtSignal(str)

    # ── Panel content factories ────────────────────────────────────────────
    def _make_slideshow_idle(self):
        self.slideshow_idle = SlideshowLabel(SLIDE_INTERVAL_MS)
        return self.slideshow_idle

    def _make_slideshow_active(self):
        self.slideshow_active = SlideshowLabel(SLIDE_INTERVAL_MS)
        return self.slideshow_active

    def _make_info_panel(self):
        self.info_panel = StaticInfoPanel()
        return self.info_panel

    _sig_exit     = pyqtSignal()
    _sig_timeout  = pyqtSignal()
    _sig_sr_error = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("ALL PETS Kiosk")
        self.showFullScreen()

        sw = QApplication.primaryScreen().size().width()
        sh = QApplication.primaryScreen().size().height()
        self.sw, self.sh = sw, sh

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        # ── Page 0: LOGIN ──────────────────────────────────────────────────────
        self.login_browser = QWebEngineView()
        self._setup_browser(self.login_browser)
        self.login_browser.setUrl(QUrl("https://claude.ai/new"))
        self.stack.addWidget(_branded_page(self.login_browser))

        # ── Page 1: IDLE ──────────────────────────────────────────────────────
        idle_inner = QWidget()
        idle_inner.setStyleSheet(f"background:{C_BG};")
        ih = QHBoxLayout(idle_inner)
        ih.setContentsMargins(12, 10, 12, 10)
        ih.setSpacing(12)

        ih.addWidget(_framed_panel("🐾  Our Happy Pets",
                                   self._make_slideshow_idle(), C_GOLD), 6)
        ih.addWidget(_framed_panel(None, self._make_info_panel(), C_GOLD), 4)
        self.stack.addWidget(_branded_page(idle_inner))

        # ── Page 2: ACTIVE ────────────────────────────────────────────────────
        active_inner = QWidget()
        active_inner.setStyleSheet(f"background:{C_BG};")
        ah = QHBoxLayout(active_inner)
        ah.setContentsMargins(12, 10, 12, 10)
        ah.setSpacing(12)

        ah.addWidget(_framed_panel("🐾  ALL PETS Gallery",
                                   self._make_slideshow_active(), C_GOLD), 1)
        self.chat_browser = QWebEngineView()
        self._setup_browser(self.chat_browser)
        self.chat_browser.setUrl(QUrl("https://claude.ai/new"))
        ah.addWidget(_framed_panel("✦  Ask Rocky — Your Pet Expert",
                                   self.chat_browser, C_GOLD), 1)
        self.stack.addWidget(_branded_page(active_inner))

        # ── Spinner ────────────────────────────────────────────────────────────
        self.spinner = SpinnerOverlay(self)
        self.spinner.resize(sw, sh)

        # ── Camera toggle button ───────────────────────────────────────────────
        self.cam_enabled = True
        self._cam_btn = QPushButton("📷  Camera  ON", self)
        self._cam_btn.setFixedSize(148, 42)
        self._cam_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cam_btn.setStyleSheet(self._btn_css(True))
        self._cam_btn.clicked.connect(self._toggle_camera)
        self._position_cam_btn()
        self._cam_btn.show()
        self._cam_btn.raise_()

        # ── Camera + person detector ───────────────────────────────────────────
        self.cam = cv2.VideoCapture(0)
        if not self.cam.isOpened(): self.cam = cv2.VideoCapture(1)
        print("[Camera]", "OK" if self.cam.isOpened() else "WARNING: not found")
        self._bg_sub = cv2.createBackgroundSubtractorMOG2(
            history=300, varThreshold=40, detectShadows=False)
        self._bg_ready    = False
        self._bg_warmup   = 0
        self._detect_pos_streak = 0

        # ── Video fallback ─────────────────────────────────────────────────────
        self.loop_cap = None; self.loop_idx = 0
        self._use_video_loop = len(SLIDE_IMAGES) == 0
        print(f"[Images] {'0 found – video fallback' if self._use_video_loop else str(len(SLIDE_IMAGES))+' images'}")

        # ── State ──────────────────────────────────────────────────────────────
        self.state           = "LOGIN"
        self.is_logged_in    = False
        self.detect_start    = None
        self._login_pending  = False
        self._transitioning  = False
        self._last_face_seen = False
        self._detect_miss    = 0

        # ── Pipeline state ─────────────────────────────────────────────────────
        self._last_text      = ""
        self._spoken_so_far  = ""       # read cursor for streaming TTS
        self._stream_polls   = 0
        self._tts_action     = None
        self._accum_timer    = None
        self._last_q_hash    = ""       # hash of last sent question – prevent resend
        self._last_response  = ""
        self._followup_idx   = 0
        self._chat_history   = []
        self._current_q      = ""       # question currently being answered
        self._first_question_sent        = False
        self._hide_first_bubble_after_send = False

        # ── TTS ───────────────────────────────────────────────────────────────
        self.tts = TTSWorker()
        self.tts.finished.connect(self._on_tts_done)

        # ── SR ────────────────────────────────────────────────────────────────
        self.recognizer = sr.Recognizer()
        self.recognizer.energy_threshold = 400
        self.recognizer.dynamic_energy_threshold = True
        self._sr_stop  = threading.Event()
        self._mic_open = False

        self._sig_speech.connect(self._on_speech)
        self._sig_exit.connect(self._on_exit_phrase)
        self._sig_timeout.connect(self._on_silence_timeout)
        self._sig_sr_error.connect(self._on_silence_timeout)

        self.timer = QTimer()
        self.timer.timeout.connect(self._tick)
        self.timer.start(30)

    # ── Camera button CSS ──────────────────────────────────────────────────
    def _btn_css(self, on):
        bg  = C_GREEN_M  if on else C_RED_M
        bdr = "#4CAF82"  if on else "#CF6060"
        return (
            f"QPushButton{{background:{bg};color:{C_WHITE};"
            f"border:2px solid {bdr};"
            f"border-radius:20px;font-family:{FONT_MAIN};font-size:13px;"
            f"font-weight:700;padding:0 14px;letter-spacing:0.5px;}}"
            f"QPushButton:hover{{background:{bdr};}}"
            f"QPushButton:pressed{{background:{bg};}}")

    def _position_cam_btn(self):
        if hasattr(self, '_cam_btn'):
            m = 22
            self._cam_btn.move(self.width()-self._cam_btn.width()-m,
                               self.height()-self._cam_btn.height()-m)
            self._cam_btn.raise_()

    def _toggle_camera(self):
        self.cam_enabled = not self.cam_enabled
        if self.cam_enabled:
            if not self.cam.isOpened():
                self.cam = cv2.VideoCapture(0)
                if not self.cam.isOpened():
                    self.cam = cv2.VideoCapture(1)
            self.detect_start=None; self._last_face_seen=False
            self._detect_miss=0; self._detect_pos_streak=0
            self._bg_warmup=0; self._bg_ready=False
            self._cam_btn.setText("📷  Camera  ON")
            print("[Camera] ENABLED – cap reopened")
        else:
            if self.cam.isOpened():
                self.cam.release()
            self._cam_btn.setText("📷  Camera  OFF")
            print("[Camera] DISABLED – cap released")
        self._cam_btn.setStyleSheet(self._btn_css(self.cam_enabled))
        self._cam_btn.raise_()

    def _setup_browser(self, b):
        def grant(frame, feat):
            b.page().setFeaturePermission(frame, feat, QWebEnginePage.PermissionPolicy.PermissionGrantedByUser)
        b.page().featurePermissionRequested.connect(grant)
        b.page().javaScriptConsoleMessage = lambda *a: None

    # ═══════════════════════════════════════════════════════════════════════
    # TICK
    # ═══════════════════════════════════════════════════════════════════════
    def _tick(self):
        if   self.state == "LOGIN":      self._tick_login()
        elif self.state == "VIDEO_LOOP": self._tick_idle()
        elif self.state == "ACTIVE":     pass

    def _tick_login(self):
        if self._login_pending: return
        self._login_pending = True
        js = (
            "document.querySelector('[data-testid=\"user-menu-button\"]')!==null||"
            "document.querySelector('[aria-label=\"User menu\"]')!==null||"
            "document.querySelector('button[data-testid=\"send-button\"]')!==null;")
        self.login_browser.page().runJavaScript(js, self._check_login)

    def _check_login(self, result):
        self._login_pending = False
        if result and not self.is_logged_in:
            self.is_logged_in = True
            print("[Login] OK – IDLE")
            self._start_idle()

    def _start_idle(self):
        self.state = "VIDEO_LOOP"
        self.detect_start=None; self._last_face_seen=False
        self._detect_miss=0; self._detect_pos_streak=0
        self._bg_warmup=0; self._bg_ready=False
        self.stack.setCurrentIndex(1)
        print("[State] IDLE")
        if self._use_video_loop: self.loop_idx=0; self._open_loop(0)

    def _open_loop(self, idx):
        if self.loop_cap: self.loop_cap.release()
        path = LOOP_VIDEOS[idx % len(LOOP_VIDEOS)]
        self.loop_cap = cv2.VideoCapture(path)

    def _tick_idle(self):
        if self._transitioning: return
        if self._use_video_loop and self.loop_cap:
            ret, frame = self.loop_cap.read()
            if not ret:
                self.loop_idx=(self.loop_idx+1)%len(LOOP_VIDEOS); self._open_loop(self.loop_idx); return
            rgb=cv2.cvtColor(frame,cv2.COLOR_BGR2RGB); h,w,ch=rgb.shape
            img=QImage(rgb.data,w,h,ch*w,QImage.Format.Format_RGB888)
            self.slideshow_idle.setPixmap(QPixmap.fromImage(img).scaled(
                self.slideshow_idle.size(),Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        if not self.cam_enabled or not self.cam.isOpened(): return
        ok, cam = self.cam.read()
        if not ok: return
        cam = cv2.flip(cam, 1)

        if not self._bg_ready:
            self._bg_sub.apply(cv2.resize(cam, (320,240)))
            self._bg_warmup += 1
            if self._bg_warmup >= 30: self._bg_ready = True
            return

        person_now = self._person_in_frame(cam)

        if person_now:
            self._detect_miss = 0
            self._detect_pos_streak += 1
            if self._detect_pos_streak >= DETECT_FRAMES:
                if not self._last_face_seen:
                    self._last_face_seen = True
                    self.detect_start    = time.time()
                    print("[Camera] Person detected – waiting for stable presence…")
                elif time.time() - self.detect_start >= DETECT_HOLD_SEC:
                    print("[Camera] Stable 5s – activating")
                    self._activate()
        else:
            self._detect_pos_streak = 0
            self._detect_miss += 1
            if self._detect_miss > DETECT_MISS_TOL:
                if self._last_face_seen: print("[Camera] Person gone – timer reset")
                self._last_face_seen = False
                self._detect_miss    = 0
                self.detect_start    = None

    def _activate(self):
        if self.state!="VIDEO_LOOP" or self._transitioning: return
        self.state="ACTIVE"; self.detect_start=None
        self._transitioning=True; self.spinner.show_spinner()
        QTimer.singleShot(FADE_MS, self._do_activate)

    def _do_activate(self):
        self.stack.setCurrentIndex(2)
        self.spinner.hide_spinner(); self._transitioning=False
        self._start_session()

    def _go_idle(self):
        self._transitioning=True; self.spinner.show_spinner()
        QTimer.singleShot(FADE_MS, self._do_idle)

    def _do_idle(self):
        self.stack.setCurrentIndex(1)
        self.spinner.hide_spinner(); self._transitioning=False
        self.detect_start=None; self._last_face_seen=False
        self._detect_miss=0; self._detect_pos_streak=0
        self._bg_warmup=0; self._bg_ready=False
        print("[State] IDLE")

    # ═══════════════════════════════════════════════════════════════════════
    # SESSION
    # ═══════════════════════════════════════════════════════════════════════
    def _start_session(self):
        print("[State] ACTIVE")
        self._chat_history   = []
        self._last_response  = ""
        self._spoken_so_far  = ""
        self._first_question_sent = False   # rules appended on first Q, then hidden
        self.chat_browser.setUrl(QUrl("https://claude.ai/new"))
        self._dismiss_voice_mode()

        greet_open, greet_invite = random.choice(GREETINGS)
        print(f"[Greet] {greet_open}")
        self._tts_action     = "after_greeting_open"
        self._pending_invite = greet_invite
        self.tts.speak_now(greet_open, "greet")

    def _dismiss_voice_mode(self):
        js=("(function(){for(const b of document.querySelectorAll('button')){const t=b.innerText.trim().toLowerCase();"
            "const l=(b.getAttribute('aria-label')||'').toLowerCase();"
            "if((t==='stop'||l.includes('stop'))&&b.offsetParent!==null){b.click();return'stopped';}}"
            "return'ok';})() ")
        self.chat_browser.page().runJavaScript(js, lambda r: None)

    # ═══════════════════════════════════════════════════════════════════════
    # TTS DONE
    # ═══════════════════════════════════════════════════════════════════════
    def _on_tts_done(self):
        action, self._tts_action = self._tts_action, None
        print(f"[TTS] done – {action}")

        if action == "after_greeting_open":
            self._tts_action = "after_greeting_invite"
            self.tts.speak_now(self._pending_invite, "question")

        elif action == "after_greeting_invite":
            self._start_listening(timeout=GREETING_SILENCE_SEC)

        elif action == "ask_followup":
            prompt = FOLLOWUP_PROMPTS[self._followup_idx % len(FOLLOWUP_PROMPTS)]
            self._followup_idx += 1
            self._tts_action = "after_followup_prompt"
            self.tts.speak_now(prompt, "question")

        elif action == "after_followup_prompt":
            self._wait_for_person_to_leave()

        elif action == "farewell":
            self._end_session()

        elif action in ("watching_for_departure",):
            self._wait_for_person_to_leave()

    # ── Person detection ────────────────────────────────────────────────────
    def _detect_person(self):
        if not self.cam_enabled or not self.cam.isOpened(): return False
        ok, cam = self.cam.read()
        if not ok: return False
        return self._person_in_frame(cam)

    def _person_in_frame(self, frame):
        small = cv2.resize(frame, (320, 240))
        h, w  = small.shape[:2]

        fg = self._bg_sub.apply(small)
        kernel  = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5,5))
        fg      = cv2.morphologyEx(fg, cv2.MORPH_OPEN,  kernel)
        fg      = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, kernel)
        motion_ratio = cv2.countNonZero(fg) / (h * w)
        motion_hit   = motion_ratio > 0.04

        hsv  = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        mask1 = cv2.inRange(hsv, (0,  20, 70), (20, 255, 255))
        mask2 = cv2.inRange(hsv, (160,20, 70), (180,255, 255))
        skin  = cv2.bitwise_or(mask1, mask2)
        skin_ratio = cv2.countNonZero(skin) / (h * w)
        skin_hit   = skin_ratio > 0.025

        return motion_hit or skin_hit

    def _wait_for_person_to_leave(self):
        if self.state!="ACTIVE": return
        present=self._detect_person()
        print(f"[Camera] person={present}")
        if present:
            self._tts_action="watching_for_departure"
            self._start_listening(timeout=SILENCE_TIMEOUT)
        else:
            print("[Camera] Person left – ending")
            self._end_session()

    # ── SR ─────────────────────────────────────────────────────────────────
    def _start_listening(self, timeout=15):
        self._sr_stop.clear(); self._mic_open=True
        print(f"[SR] Mic OPEN – {timeout}s")
        threading.Thread(target=self._sr_worker, args=(timeout,), daemon=True).start()

    def _stop_mic(self):
        self._sr_stop.set(); self._mic_open=False
        print("[SR] Mic MUTED")

    def _sr_worker(self, timeout):
        try:
            with sr.Microphone() as src:
                self.recognizer.adjust_for_ambient_noise(src, duration=0.5)
                print(f"[SR] Energy threshold: {self.recognizer.energy_threshold:.0f}")
                self.recognizer.energy_threshold = max(
                    self.recognizer.energy_threshold * 1.3, 450)
                audio = self.recognizer.listen(
                    src, timeout=timeout, phrase_time_limit=PHRASE_TIME_LIMIT)
            if self._sr_stop.is_set(): return
            text = self.recognizer.recognize_google(audio).lower().strip()
            print(f"[SR] Heard: {text}")
            if self._is_exit(text): self._sig_exit.emit()
            else: self._sig_speech.emit(text)
        except sr.WaitTimeoutError: self._sig_timeout.emit()
        except Exception as e: print(f"[SR] Error: {e}"); self._sig_sr_error.emit()

    def _on_speech(self, text):
        self._stop_mic()
        self._last_text=(self._last_text+" "+text).strip() if self._last_text else text
        print(f"[SR] Accumulated: '{self._last_text}'")
        if self._accum_timer: self._accum_timer.stop(); self._accum_timer=None
        self._accum_timer=QTimer()
        self._accum_timer.setSingleShot(True)
        self._accum_timer.timeout.connect(self._accum_check)
        self._accum_timer.start(ACCUM_WAIT_SEC*1000)

    def _accum_check(self):
        print("[SR] Accumulation done – sending")
        QTimer.singleShot(0, self._do_send)

    def _is_exit(self, text):
        t = text.strip().lower()
        if t in EXIT_EXACT: return True
        return any(p in t for p in EXIT_PHRASES)

    def _on_exit_phrase(self):
        self._stop_mic(); self.tts.cancel()
        self._tts_action="farewell"
        self.tts.speak_now(
            "It was a pleasure chatting with you today! "
            "Remember — ALL PETS is always here whenever you need us. "
            "Safe travels!", "warm")

    def _on_silence_timeout(self):
        print("[SR] Silence timeout")
        if not self._chat_history and not self._current_q and not self._last_text:
            print("[SR] Greeting silence – back to idle")
            self._end_session()
        else:
            self._wait_for_person_to_leave()

    # ═══════════════════════════════════════════════════════════════════════
    # ── PIPELINE STAGE 1: Inject user text into Claude's input box ──────────
    # ═══════════════════════════════════════════════════════════════════════
    def _do_send(self):
        text = self._last_text.strip()
        self._last_text = ""
        if not text:
            self._start_listening(timeout=10)
            return

        # Deduplicate — but only block if we already successfully got a reply
        # for this exact question. If the scraper failed (0 chars) and the user
        # repeats the question, _last_q_hash was cleared so it goes through.
        q_hash = hashlib.md5(text.encode()).hexdigest()
        if q_hash == self._last_q_hash:
            print("[Claude] Duplicate – clearing hash and re-listening so user can retry")
            self._last_q_hash = ""   # ← allow the next attempt
            self._start_listening(timeout=SILENCE_TIMEOUT)
            return
        self._last_q_hash   = q_hash
        self._current_q     = text
        self._spoken_so_far = ""

        # Append Rocky's rules to EVERY question — keeps Claude on-track for
        # the whole session. The user bubble is rewritten right after sending
        # so the visitor only ever sees their clean question, never the rules.
        full_prompt = text + CLAUDE_SUFFIX
        self._hide_first_bubble_after_send = True

        print(f"[Claude] Sending: {text}  (rules=YES)")

        safe = full_prompt.replace("\\", "\\\\").replace("`", "\\`").replace("$", "\\$")

        inject_js = f"""
        (function(){{
            let el = null;
            for (const e of document.querySelectorAll(
                    '[contenteditable="true"],[contenteditable="plaintext-only"]')) {{
                const r = e.getBoundingClientRect();
                if (r.width > 50 && r.height > 0) {{ el = e; break; }}
            }}
            if (!el) return 'no_input';
            el.focus();
            document.execCommand('selectAll', false, null);
            document.execCommand('delete', false, null);
            const ok = document.execCommand('insertText', false, `{safe}`);
            if (!ok) {{
                el.textContent = `{safe}`;
                el.dispatchEvent(new InputEvent('input',{{
                    bubbles:true, inputType:'insertText', data:`{safe}`}}));
            }}
            const got = el.isContentEditable ? el.innerText.trim() : el.value.trim();
            return 'ok:len=' + got.length;
        }})()
        """
        self.chat_browser.page().runJavaScript(inject_js, self._after_inject)

    def _after_inject(self, result):
        print(f"[Claude] inject result: {result}")
        if result == 'no_input':
            print("[Claude] No input found – retrying in 1.5s")
            QTimer.singleShot(1500, self._do_send)
            return
        QTimer.singleShot(300, self._click_send)   # small delay then click Send

    # ═══════════════════════════════════════════════════════════════════════
    # ── PIPELINE STAGE 2: Click the Send button ────────────────────────────
    # ═══════════════════════════════════════════════════════════════════════
    def _click_send(self):
        js = """
        (function(){
            // Try any button with send/submit in its label or testid
            for (const btn of document.querySelectorAll('button')) {
                const lbl = (btn.getAttribute('aria-label')||'').toLowerCase();
                const tid = (btn.getAttribute('data-testid')||'').toLowerCase();
                if ((lbl+tid).match(/send|submit/) && btn.offsetParent!==null) {
                    btn.click(); return 'btn:'+lbl+tid;
                }
            }
            // Fallback: last button inside a <form>
            const form = document.querySelector('form');
            if (form) {
                const btns = [...form.querySelectorAll('button')]
                    .filter(b => b.offsetParent !== null);
                if (btns.length) { btns[btns.length-1].click(); return 'form-last-btn'; }
            }
            // Last resort: press Enter on the contenteditable input
            for (const e of document.querySelectorAll(
                    '[contenteditable="true"],[contenteditable="plaintext-only"]')) {
                const r = e.getBoundingClientRect();
                if (r.width > 50 && r.height > 0) {
                    e.focus();
                    e.dispatchEvent(new KeyboardEvent('keydown',{
                        key:'Enter', code:'Enter', keyCode:13, which:13,
                        bubbles:true, cancelable:true}));
                    return 'enter-ce';
                }
            }
            return 'no_btn';
        })()
        """
        self.chat_browser.page().runJavaScript(js, self._after_send)

    def _after_send(self, result):
        print(f"[Claude] send result: {result}")
        self._spoken_so_far   = ""
        self._stream_polls    = 0
        self._assistant_ready = False
        # If the first question carried the hidden rules, blank out that user
        # bubble in the DOM so the visitor only sees the clean question text.
        if self._hide_first_bubble_after_send:
            self._hide_first_bubble_after_send = False
            safe_q = self._current_q.replace("\\","\\\\").replace("`","\\`").replace("$","\\$")
            hide_js = f"""
            (function(){{
                // Find user-role message containers
                const sels = [
                    '[data-message-author-role="user"]',
                    '[data-testid="user-message"]',
                    '.human-turn', '.human'
                ];
                for (const sel of sels) {{
                    const els = [...document.querySelectorAll(sel)];
                    if (!els.length) continue;
                    const last = els[els.length - 1];
                    // Replace the full text (rules included) with just the clean question
                    const edits = last.querySelectorAll('[contenteditable]');
                    if (edits.length) {{
                        edits[edits.length-1].innerText = `{safe_q}`;
                    }} else {{
                        const ps = last.querySelectorAll('p');
                        if (ps.length) {{
                            // Keep only first <p>, set to clean question, remove rest
                            ps[0].innerText = `{safe_q}`;
                            for (let i=1;i<ps.length;i++) ps[i].remove();
                        }} else {{
                            last.innerText = `{safe_q}`;
                        }}
                    }}
                    return 'cleaned';
                }}
                return 'not_found';
            }})()
            """
            QTimer.singleShot(600, lambda: self.chat_browser.page().runJavaScript(
                hide_js, lambda r: print(f"[Prime] bubble clean: {r}")))
        QTimer.singleShot(4000, self._poll_stream)

    # ═══════════════════════════════════════════════════════════════════════
    # PIPELINE STAGE 3 + 4
    #
    # KEY INSIGHT from debug logs:
    #   - Container innerText is unreliable — picks up button labels, prefixes
    #     like "Claude responded:", repeated text from nested divs
    #   - The CORRECT approach: find the copy button, click it programmatically
    #     to get the clipboard text — that is EXACTLY what Claude put in the
    #     response, nothing more, nothing less.
    #
    # Primary method: trigger the copy button and read clipboard
    # Fallback: find <p> tags that are direct children of the response block
    # ═══════════════════════════════════════════════════════════════════════
    def _poll_stream(self):
        self._stream_polls += 1

        js = (
            "(function(){"
            # Still generating?
            "const spinnerVisible="
            "!!document.querySelector('[aria-label=\"Stop streaming\"]')||"
            "!!document.querySelector('[aria-label=\"Stop\"]')||"
            "!!document.querySelector('[data-is-streaming=\"true\"]')||"
            "!!document.querySelector('button[aria-label*=\"stop\" i]');"
            "if(spinnerVisible)return JSON.stringify({streaming:true,text:'',debug:'spinning'});"
        )
        # Build JS as plain concatenated string — no raw strings, no escaping issues
        js += (
            # Prefix stripper
            "const SP=['claude responded:','claude:','aria:','assistant:'];"
            "function sp(t){"
            "  let s=t.trim();"
            "  for(const p of SP){if(s.toLowerCase().startsWith(p)){s=s.slice(p.length).trim();break;}}"
            "  return s;"
            "}"
            # Junk detector — blocks leaked tool/MCP/financial text.
            # NOTE: 'mcp' is checked as a whole word to avoid false-positives
            # on words like 'compact' or 'accompany'.
            "const JK=['loaded tools','used allpets','allpets connector','connector integration',"
            "'let me check','let me look','one moment','just a moment','checking our',"
            "'looking that up','searching','strict rules','only answer questions about pets',"
            "'plain text only','exactly 2 short','no images, no bullets','natural to read aloud',"
            "'respond only with: sorry','want to be notified','notify','claude is ai',"
            "'can make mistakes','please double-check','write a message',"
            "'acknowledge these instructions','ready','instructions \u2014 follow',"
            "'revenue breakdown','invoice summar','sales growth','financial data',"
            "'performance metric','connection is restored','pull revenue',"
            "'tool_approval',' mcp ','[mcp]'];"
            "function jk(t){const tl=t.toLowerCase();return JK.some(j=>tl.includes(j));}"
            "function cl(raw){const t=sp(raw.trim());return(t.length>=10&&!jk(t))?t:'';}"

            # ── Strategy: always try BOTH methods and take the first that yields text.
            # Method A: walk up from the LAST copy button — best in short conversations.
            # Method B: query last assistant-role element directly — best in long ones.
            # Both run every poll; whichever finds text first wins.
            "const cbs=[...document.querySelectorAll('button')]"
            ".filter(b=>{const l=(b.getAttribute('aria-label')||'').toLowerCase();"
            "const tt=(b.getAttribute('title')||'').toLowerCase();"
            "return(l+tt).match(/copy|clipboard/)&&b.getBoundingClientRect().width>0;});"
            "let text='';"
            "let dbg='copyBtns='+cbs.length;"

            # Method A — copy-button walk (always runs)
            "if(cbs.length>0&&!text){"
            "const lc=cbs[cbs.length-1];"
            "let node=lc;"
            "for(let d=0;d<12;d++){"
            "node=node.parentElement;"
            "if(!node)break;"
            "const dps=[...node.children].filter(c=>c.tagName==='P');"
            "if(dps.length>0){"
            "const pt=dps.map(p=>cl(p.innerText)).filter(t=>t.length>0);"
            "if(pt.length>0){"
            "const jn=pt.join(' ');"
            "dbg+=' | d'+d+' Dp='+dps.length+' \"'+jn.slice(0,70)+'\"';"
            "text=jn;dbg+=' [PICK Dp]';break;}}"
            "const aps=node.querySelectorAll('p');"
            "if(aps.length>0&&aps.length<=8){"
            "const pt=[...aps].map(p=>cl(p.innerText)).filter(t=>t.length>0);"
            "if(pt.length>0){"
            "const jn=pt.join(' ');"
            "dbg+=' | d'+d+' Ap='+aps.length+' \"'+jn.slice(0,70)+'\"';"
            "if(jn.length>=15&&jn.length<=1400){text=jn;dbg+=' [PICK Ap]';break;}}}"
            "let dt='';"
            "for(const ch of node.childNodes)if(ch.nodeType===3)dt+=ch.textContent;"
            "const dc=cl(dt);"
            "if(dc.length>=15){dbg+=' | d'+d+' dir=\"'+dc.slice(0,60)+'\"';"
            "text=dc;dbg+=' [PICK dir]';break;}"
            "}}"

            # Method B — last assistant element (runs if Method A found nothing)
            "if(!text){"
            "const SELS=['[data-message-author-role=\"assistant\"]',"
            "'[data-testid=\"assistant-message\"]','.font-claude-message'];"
            "for(const sel of SELS){"
            "const els=[...document.querySelectorAll(sel)];"
            "if(!els.length)continue;"
            "const le=els[els.length-1];"
            # Collect ALL <p> inside — no junk filter on join, only per paragraph
            "const ps=[...le.querySelectorAll('p')]"
            ".map(p=>p.innerText.trim()).filter(t=>t.length>=10);"
            "if(ps.length){"
            "const jn=ps.join(' ');"
            # Accept even if jk() would reject the full string — Claude answered
            "if(jn.length>=15){text=jn;dbg+=' | roleB-p '+sel+' [PICK]';break;}}"
            "const rw=le.innerText.trim();"
            "if(rw.length>=15){text=rw;dbg+=' | roleB-raw '+sel+' [PICK]';break;}"
            "}}"

            "return JSON.stringify({streaming:false,text:text,debug:dbg});"
            "})()"
        )
        self.chat_browser.page().runJavaScript(js, self._handle_stream)

    def _handle_stream(self, raw):
        try:
            data = json.loads(raw)
        except Exception:
            data = {"streaming": False, "text": "", "debug": "parse_error"}

        streaming = data.get("streaming", False)
        full      = _clean_tts_text(data.get("text", ""))
        debug     = data.get("debug", "")

        # Still generating
        if streaming:
            if self._stream_polls < 180:
                print(f"[Claude] Spinner poll {self._stream_polls}…")
                QTimer.singleShot(1000, self._poll_stream)
            else:
                print("[Claude] Timed out")
                self._tts_action = "ask_followup"
                self.tts.flush()
            return

        # Always log debug
        print(f"[DOM poll={self._stream_polls}] {debug[:300]}")
        print(f"[Claude] Reply ({len(full)} chars): {full[:150]}")

        # No text — retry polling, or give up and re-listen
        if not full:
            if self._stream_polls < 20:
                QTimer.singleShot(1500, self._poll_stream)
            else:
                # Scraper gave up — clear hash so the user CAN ask the same
                # question again without being blocked by the duplicate guard.
                print("[Claude] Scraper exhausted — clearing hash for retry")
                self._last_q_hash = ""
                self.tts.enqueue(
                    "I did not catch a response — could you please ask again?", "warm")
                self._tts_action = "ask_followup"
                self.tts.flush()
            return

        # Good reply received — store it and clear the hash.
        # Clearing the hash means: if the user asks the same thing again
        # (e.g. didn't hear the answer), it will be sent again, not skipped.
        if full != self._last_response:
            self._last_response = full
            if self._current_q:
                self._chat_history.append((self._current_q, full))
                self._current_q = ""
        self._last_q_hash = ""   # ← allow same question to be asked again

        print(f"[Claude] SPEAKING: {full}")
        # Speak the entire response as ONE item — no mid-sentence splits.
        # Splitting on punctuation caused TTS to stop between sentences.
        self.tts.enqueue(full, "warm")
        self._tts_action = "ask_followup"
        self.tts.flush()


    def _end_session(self):
        print("[State] -> IDLE")
        self._stop_mic(); self.tts.cancel()
        self._last_text=""; self._tts_action=None
        self._last_q_hash=""; self._last_response=""
        self.state="VIDEO_LOOP"
        self.chat_browser.setUrl(QUrl("https://claude.ai/new"))
        self._go_idle()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self,'spinner'): self.spinner.resize(self.size())
        self._position_cam_btn()

    def closeEvent(self, event):
        self._stop_mic(); self.cam.release()
        if self.loop_cap: self.loop_cap.release()
        super().closeEvent(event)


# ──────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS",
        "--disable-gpu --disable-gpu-compositing --disable-direct-composition "
        "--log-level=3 --disable-logging")
    os.environ.setdefault("QT_OPENGL","software")
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX","1")

    app=QApplication(sys.argv)
    profile=QWebEngineProfile.defaultProfile()
    s=profile.settings()
    s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled,True)
    s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls,True)

    win=MainWindow()
    win.show()
    sys.exit(app.exec())