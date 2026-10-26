"""
scrapers/media_processor.py

OCR + Speech-to-Text processor for Instagram/Facebook Reels and posts.

Many restaurant names appear as:
- Burned-in text on images/video frames (needs OCR)
- Spoken in voice-over audio (needs speech-to-text)
- Not present in post captions at all

Optional dependencies:
    pip install easyocr          # OCR (torch-based, heavy)
    pip install yt-dlp           # Download Reels/Posts
    pip install openai-whisper   # Speech-to-Text (torch-based, heavy)

Performance notes:
    * The EasyOCR reader costs ~25-30 s to construct (model load). It is
      cached module-wide; without the cache every video frame paid that
      cost again (6 frames ~= 3 minutes per Reel).
    * The Whisper model is cached per size for the same reason.

Lighter cloud alternatives (no local install):
    - AWS Textract, Google Vision, Azure Computer Vision (OCR)
    - AssemblyAI, Google Speech-to-Text (transcription)
"""

import os
import re
import shutil
from typing import Any, Dict, List, Optional, Tuple

from rich.console import Console

console = Console(legacy_windows=False)

# ---------------------------------------------------------------------------
# Cached heavy models (module-level singletons)
# ---------------------------------------------------------------------------
_EASYOCR_READER = None
_EASYOCR_FAILED = False
_WHISPER_MODELS: Dict[str, object] = {}
_WHISPER_FAILED = False

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def media_tmp_dir() -> str:
    """Project-local scratch dir for downloaded media.

    The system temp dir is avoided on purpose: subprocesses (ffmpeg,
    yt-dlp) writing there have been observed to produce files that the
    parent process cannot see on this machine.
    """
    path = os.path.join(_PROJECT_ROOT, "data", "tmp", "media")
    os.makedirs(path, exist_ok=True)
    return path


def _get_easyocr_reader():
    global _EASYOCR_READER, _EASYOCR_FAILED
    if _EASYOCR_READER is not None or _EASYOCR_FAILED:
        return _EASYOCR_READER
    try:
        import easyocr  # type: ignore

        _EASYOCR_READER = easyocr.Reader(["en"], gpu=False, verbose=False)
    except ImportError:
        console.print("[yellow]  ! easyocr not installed. Install: pip install easyocr[/yellow]")
        _EASYOCR_FAILED = True
    except Exception as e:
        console.print(f"[yellow]  ! EasyOCR init error: {e}[/yellow]")
        _EASYOCR_FAILED = True
    return _EASYOCR_READER


def _get_whisper_model(model_size: str = "base"):
    global _WHISPER_FAILED
    if model_size in _WHISPER_MODELS:
        return _WHISPER_MODELS[model_size]
    if _WHISPER_FAILED:
        return None
    try:
        import whisper  # type: ignore

        _WHISPER_MODELS[model_size] = whisper.load_model(model_size)
    except ImportError:
        console.print("[yellow]  ! whisper not installed. Install: pip install openai-whisper[/yellow]")
        console.print("[yellow]  ! Also needs ffmpeg: https://ffmpeg.org/download.html[/yellow]")
        _WHISPER_FAILED = True
    except Exception as e:
        console.print(f"[yellow]  ! Whisper load error: {e}[/yellow]")
        _WHISPER_FAILED = True
    return _WHISPER_MODELS.get(model_size)


# ---------------------------------------------------------------------------
# OCR
# ---------------------------------------------------------------------------
def extract_text_from_image_ocr(image_path: str) -> List[str]:
    """
    Extract text from an image using OCR.
    Returns list of text lines found in the image.
    """
    texts: List[str] = []

    # Try EasyOCR first (models are cached after the first call).
    reader = _get_easyocr_reader()
    if reader is not None:
        try:
            results = reader.readtext(image_path)
            for _bbox, text, confidence in results:
                if confidence > 0.4 and len(text.strip()) > 2:
                    texts.append(text.strip())
            if texts:
                return texts
        except Exception as e:
            console.print(f"[yellow]  ! EasyOCR error: {e}[/yellow]")

    # Try pytesseract as fallback
    try:
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore

        tesseract_cmd = os.environ.get("TESSERACT_CMD") or (
            r"C:\Program Files\Tesseract-OCR\tesseract.exe"
            if os.path.exists(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
            else None
        )
        if tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
        img = Image.open(image_path)
        text = pytesseract.image_to_string(img)
        for line in text.split("\n"):
            line = line.strip()
            if len(line) > 2:
                texts.append(line)
        return texts
    except ImportError:
        console.print("[yellow]  ! pytesseract not installed. Install: pip install pytesseract[/yellow]")
        console.print("[yellow]  ! Also install Tesseract OCR: https://github.com/tesseract-ocr/tesseract[/yellow]")
    except Exception as e:
        console.print(f"[yellow]  ! Tesseract error: {e}[/yellow]")

    return texts


def extract_text_from_video_ocr(
    video_path: str,
    sample_frames: int = 5,
    debug: bool = False,
) -> List[str]:
    """
    Extract text from video frames using OCR.
    Samples frames from the video and runs OCR on each.
    """
    texts: List[str] = []

    try:
        import cv2  # type: ignore
    except ImportError:
        console.print("[yellow]  ! opencv-python not installed. Install: pip install opencv-python[/yellow]")
        return texts

    frame_dir = os.path.dirname(video_path) or media_tmp_dir()

    try:
        cap = cv2.VideoCapture(video_path)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

        if total_frames == 0:
            cap.release()
            return texts

        sample_frames = max(1, int(sample_frames or 1))
        if sample_frames == 1:
            frame_indices = [total_frames // 2]
        else:
            frame_indices = [
                int(total_frames * (i + 0.5) / sample_frames)
                for i in range(sample_frames)
            ]

        for idx, frame_idx in enumerate(frame_indices):
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
            ret, frame = cap.read()
            if not ret:
                continue

            frame_path = os.path.join(frame_dir, f"_ocr_frame_{idx}.jpg")
            try:
                if not cv2.imwrite(frame_path, frame):
                    continue
                frame_texts = extract_text_from_image_ocr(frame_path)
                if debug:
                    console.print(f"[dim]  ocr frame {idx}: {frame_texts}[/dim]")
                texts.extend(frame_texts)
            finally:
                try:
                    os.unlink(frame_path)
                except Exception:
                    pass

        cap.release()
    except Exception as e:
        console.print(f"[yellow]  ! Video OCR error: {e}[/yellow]")

    return texts


# ---------------------------------------------------------------------------
# Speech-to-text
# ---------------------------------------------------------------------------
def extract_speech_from_video(
    video_path: str,
    model_size: Optional[str] = None,
    language: Optional[str] = None,
    debug: bool = False,
) -> List[str]:
    """
    Extract spoken text from video using Whisper speech-to-text.
    Returns list of transcribed text segments.

    Whisper's smaller models struggle with Hinglish/Marathi audio (common in
    Indian food Reels). Confidence filters are kept lenient so we don't
    throw away legitimate transcriptions; place_extractor validates names.
    Non-Latin output (Devanagari/Arabic) is dropped since we can't match it
    against Latin-script venue names.
    """
    texts: List[str] = []

    model_size = model_size or os.environ.get("WHISPER_MODEL", "base")
    model = _get_whisper_model(model_size)
    if model is None:
        return texts

    try:
        opts = {
            "fp16": False,
            "verbose": False,
            # Don't feed previous text back in — that causes the
            # "हुवा में हुवा में हुवा में" repetition loops.
            "condition_on_previous_text": False,
        }
        if language:
            opts["language"] = language
        result = model.transcribe(video_path, **opts)
        for seg in result.get("segments", []):
            text = (seg.get("text") or "").strip()
            if len(text) < 8:
                continue
            # Only drop segments that are almost certainly silence/noise.
            if seg.get("no_speech_prob", 0.0) > 0.9:
                if debug:
                    console.print(f"[dim]  whisper skip (no_speech): {text[:60]}[/dim]")
                continue
            letters = [c for c in text if c.isalpha()]
            if not letters:
                continue
            latin = sum(1 for c in letters if ord(c) < 128)
            if latin / len(letters) < 0.5:
                # Devanagari/Arabic-script output: no usable Latin venue names.
                if debug:
                    console.print(f"[dim]  whisper skip (non-latin): {text[:60]}[/dim]")
                continue
            texts.append(text)
            if debug:
                console.print(f"[dim]  whisper kept: {text[:80]}[/dim]")
    except Exception as e:
        console.print(f"[yellow]  ! Whisper error: {e}[/yellow]")

    return texts


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------
_INSTAGRAM_DOWNLOAD_RATE_LIMITED = False


class _SilentYTDLPLogger:
    """Suppress yt-dlp stderr noise (e.g. login required / rate limits)."""
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def is_whisper_available() -> bool:
    global _WHISPER_FAILED
    if _WHISPER_FAILED:
        return False
    try:
        import whisper  # type: ignore
        return True
    except ImportError:
        _WHISPER_FAILED = True
        return False


def is_ocr_available() -> bool:
    global _EASYOCR_FAILED
    try:
        import easyocr  # type: ignore
        return True
    except ImportError:
        pass
    try:
        import pytesseract  # type: ignore
        return True
    except ImportError:
        return False


def download_instagram_reel(url: str, cookies_file: Optional[str] = None) -> Optional[str]:
    """
    Download audio from an Instagram Reel/Post using yt-dlp.
    Returns path to downloaded audio file, or None on failure.

    Downloads audio-only (m4a/opus) so Whisper can read it directly
    without needing ffmpeg pipe decoding, which fails on Windows with
    VP9 video codecs ("Output file does not contain any stream").
    """
    global _INSTAGRAM_DOWNLOAD_RATE_LIMITED
    if _INSTAGRAM_DOWNLOAD_RATE_LIMITED:
        return None

    try:
        import yt_dlp  # type: ignore
    except ImportError:
        console.print("[yellow]  ! yt-dlp not installed. Install: pip install yt-dlp[/yellow]")
        return None

    tmp_dir = os.path.join(media_tmp_dir(), f"dl_{os.getpid()}_{abs(hash(url)) % 10**8}")
    os.makedirs(tmp_dir, exist_ok=True)
    output_path = os.path.join(tmp_dir, "%(id)s.%(ext)s")

    # Audio-only: best available audio, converted to m4a for Whisper compatibility.
    ydl_opts = {
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "outtmpl": output_path,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "retries": 1,
        "socket_timeout": 15,
        "logger": _SilentYTDLPLogger(),
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "m4a",
                "preferredquality": "5",
            }
        ],
    }
    if cookies_file and os.path.exists(cookies_file):
        ydl_opts["cookiefile"] = cookies_file

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.extract_info(url, download=True)
            for f in os.listdir(tmp_dir):
                if f.endswith((".m4a", ".mp3", ".wav", ".aac", ".ogg", ".opus")):
                    return os.path.join(tmp_dir, f)
            # Fallback: any media file in the dir
            for f in os.listdir(tmp_dir):
                if not f.endswith(".part"):
                    return os.path.join(tmp_dir, f)
    except Exception as e:
        err_msg = str(e).lower()
        if "login required" in err_msg or "rate-limit" in err_msg or "requested content is not available" in err_msg:
            if not _INSTAGRAM_DOWNLOAD_RATE_LIMITED:
                _INSTAGRAM_DOWNLOAD_RATE_LIMITED = True
                console.print("[dim]  ℹ Instagram reel download requires login cookies; skipping reel media downloads.[/dim]")
        else:
            console.print(f"[dim]  ! yt-dlp notice: {e}[/dim]")

    return None


def _cleanup_temp_dir(dir_path: Optional[str]) -> None:
    """Recursively delete a scratch directory, ignoring errors."""
    if dir_path and os.path.isdir(dir_path):
        try:
            shutil.rmtree(dir_path, ignore_errors=True)
        except Exception:
            pass


def fetch_instagram_embed_data(url: str) -> Dict[str, Any]:
    """
    Extract caption text and poster image from Instagram's captioned embed.
    This works reliably even when anonymous video downloads are blocked by login walls.
    """
    out = {"caption": "", "image_url": "", "username": ""}
    m = re.search(r"/(?:reel|p)/([A-Za-z0-9_-]+)", url)
    if not m:
        return out
    shortcode = m.group(1)
    embed_url = f"https://www.instagram.com/reel/{shortcode}/embed/captioned/"
    try:
        import httpx
        with httpx.Client(timeout=10, follow_redirects=True) as client:
            resp = client.get(
                embed_url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/126.0.0.0 Safari/537.36"
                    ),
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
            if resp.status_code == 200:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(resp.text, "html.parser")
                caption_div = soup.find("div", class_="Caption")
                if caption_div:
                    out["caption"] = caption_div.get_text(separator=" ", strip=True)
                username_a = soup.find("a", class_="CaptionUsername")
                if username_a:
                    out["username"] = username_a.get_text(strip=True)
                img = soup.find("img", class_="EmbeddedMediaImage")
                if img and img.get("src"):
                    out["image_url"] = img["src"]
    except Exception:
        pass
    return out


def extract_text_from_instagram_post(
    url: str,
    sample_frames: int = 5,
    use_ocr: bool = True,
    use_whisper: bool = True,
    whisper_model: Optional[str] = None,
    whisper_language: Optional[str] = None,
    debug: bool = False,
    cookies_file: Optional[str] = None,
) -> List[str]:
    """
    Extract text from an Instagram Reel/Post via:
    1. Direct captioned embed (fast, caption + author + poster image OCR, no login required)
    2. Video/Audio download via yt-dlp (with optional cookies) + Whisper / OCR if available.
    """
    texts: List[str] = []
    tmp_dir: Optional[str] = None

    # Step 1: Always extract embed metadata (captions, hashtags, author)
    embed_data = fetch_instagram_embed_data(url)
    if embed_data.get("caption"):
        texts.append(embed_data["caption"])
    if embed_data.get("username"):
        texts.append(embed_data["username"])

    # If poster image is present and OCR is requested, run OCR on the poster frame
    if use_ocr and embed_data.get("image_url") and is_ocr_available():
        try:
            import httpx
            tmp_img_dir = os.path.join(media_tmp_dir(), f"img_{os.getpid()}_{abs(hash(url)) % 10**8}")
            os.makedirs(tmp_img_dir, exist_ok=True)
            img_path = os.path.join(tmp_img_dir, "poster.jpg")
            with httpx.Client(timeout=10, follow_redirects=True) as client:
                r = client.get(embed_data["image_url"])
                if r.status_code == 200:
                    with open(img_path, "wb") as f:
                        f.write(r.content)
                    texts.extend(extract_text_from_image_ocr(img_path))
            _cleanup_temp_dir(tmp_img_dir)
        except Exception:
            pass

    # Step 2: Full audio/video download if Whisper or video OCR is requested
    if (use_whisper and is_whisper_available()) or (use_ocr and is_ocr_available()):
        if not _INSTAGRAM_DOWNLOAD_RATE_LIMITED:
            try:
                media_path = download_instagram_reel(url, cookies_file=cookies_file)
                if media_path:
                    tmp_dir = os.path.dirname(media_path)
                    if use_ocr and not media_path.endswith((".m4a", ".mp3", ".wav", ".aac", ".ogg", ".opus")):
                        texts.extend(
                            extract_text_from_video_ocr(
                                media_path, sample_frames=sample_frames, debug=debug
                            )
                        )
                    if use_whisper and is_whisper_available():
                        texts.extend(
                            extract_speech_from_video(
                                media_path, model_size=whisper_model, language=whisper_language, debug=debug
                            )
                        )
            except Exception as e:
                console.print(f"[yellow]  ! Media processing error: {e}[/yellow]")
            finally:
                _cleanup_temp_dir(tmp_dir)

    return texts


def cleanup_all_temp_files() -> None:
    """Remove leftover media scratch files created by this module."""
    import glob as _glob

    base = media_tmp_dir()
    for pattern in ("dl_*", "*.mp4", "*.mkv", "*.webm", "*.wav", "*.m4a", "*.mp3",
                    "_ocr_frame_*.jpg"):
        for f in _glob.glob(os.path.join(base, pattern)):
            try:
                if os.path.isdir(f):
                    shutil.rmtree(f, ignore_errors=True)
                else:
                    os.unlink(f)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Name extraction from OCR / transcript text
# ---------------------------------------------------------------------------
_VENUE_WORDS = {
    "cafe", "café", "restaurant", "restro", "hotel", "dhaba", "diner", "eatery",
    "kitchen", "mess", "bar", "pub", "bistro", "lounge", "grill", "bhojnalaya",
    "bakery", "sweets", "sweet", "foods", "food", "corner", "house", "hub",
    "spot", "joint", "point", "club", "resort", "canteen", "thali", "biryani",
    "pizzeria", "brewery", "coffee", "chai", "snacks", "dairy", "refreshments",
}

# "[Adjective] [Venue word]" phrases that are categories, not names.
_GENERIC_PREFIXES = {
    "best", "top", "famous", "popular", "trending", "must", "visit", "new",
    "good", "great", "amazing", "budget", "cheap", "luxury", "rooftop",
    "terrace", "sky", "garden", "pure", "veg", "non", "veg.", "multi",
    "cuisine", "family", "street", "local", "favourite", "favorite",
    "recommended", "hidden", "cozy", "cosy", "cute", "beautiful", "the",
    "unique", "aesthetic", "instagrammable", "viral", "iconic", "legendary",
    "authentic", "traditional", "unlimited", "dining", "musttry", "must-try",
    "delicious", "yummy", "tasty", "fresh", "hot", "newly", "opened",
    "try", "check", "out", "explore", "discover", "enjoy", "love",
    "subscribe", "like", "share", "comment", "follow", "watch",
    "video", "reel", "story", "post", "update", "special", "offer",
    "deal", "discount", "menu", "order", "delivery", "takeaway",
    "here", "because", "perfect", "definitely", "absolutely", "really",
    "quite", "very", "super", "so", "too", "just", "only", "even",
    "still", "already", "yet", "also", "and", "but", "or",
}

# Social-media boilerplate that OCR picks up from overlays/captions.
_BOILERPLATE = {
    "instagram", "facebook", "tiktok", "youtube", "reels", "shorts",
    "hashtag", "tagged", "mentioned", "location", "address", "phone",
    "call", "whatsapp", "dm", "direct", "message", "booking", "reserve",
    "timing", "hours", "open", "closed", "today", "tomorrow", "now",
    "here", "there", "this", "that", "these", "those", "my", "your",
    "our", "their", "his", "her", "its", "a", "an", "the", "and", "or",
    "in", "on", "at", "to", "for", "of", "with", "by", "from",
    "foodie", "foodlover", "foodblogger", "foodiegram", "instafood",
    "explorepage", "fyp", "viralpost", "trendingnow",
}

_NAME_TOKEN = r"[A-Z][a-z]+[\w'’&.\-]*"
_NAME_RE = re.compile(rf"(?<![\w'’&.\-])({_NAME_TOKEN}(?:\s+{_NAME_TOKEN}){{1,5}})")


def _is_proper_noun_sequence(name: str) -> bool:
    """A real venue name should look like a proper noun: 'Spice Villa',
    'Haldiram's', 'The Karam Appe'. Not 'Best Restaurant' or 'Delicious Food'."""
    words = [w for w in re.split(r"\s+", name.strip()) if w]
    if len(words) < 2:
        return False
    # Every word should start with a capital letter (proper noun).
    if not all(w[0].isupper() for w in words if w):
        return False
    # No word should be a generic prefix or boilerplate.
    lows = [w.lower() for w in words]
    if any(w in _GENERIC_PREFIXES for w in lows):
        return False
    if any(w in _BOILERPLATE for w in lows):
        return False
    # At least one word must be a "real" name token (not a venue word itself).
    meaningful = [w for w in lows if w not in _VENUE_WORDS and len(w) >= 3]
    return bool(meaningful)


def _looks_generic(name: str) -> bool:
    """Reject pure category phrases ('Rooftop Cafes', 'Best Restaurant')."""
    words = [w for w in re.split(r"\s+", name.lower()) if w]
    if not words:
        return True
    if words[0] == "the" and len(words) > 1:
        words = words[1:]
    meaningful = [
        w for w in words
        if len(w) >= 3 and w not in _GENERIC_PREFIXES and w not in _VENUE_WORDS
    ]
    return not meaningful


def _extract_from_whisper_text(text: str) -> List[str]:
    """
    Extract venue-name candidates from lowercase Whisper transcripts.

    Strategy: find a venue word in the text, then take up to 2 words
    immediately before it as the name modifier. E.g.
    "spice villa restaurant" -> "Spice Villa Restaurant"
    "haldiram's dhaba"       -> "Haldiram's Dhaba"
    "lets take you to banjos" -> rejected (no venue word)
    "perfect spot"            -> rejected ("perfect" is generic)
    """
    names: List[str] = []
    low = text.lower()
    tokens = low.split()

    # Strip leading verbs/prepositions that precede a venue mention.
    for strip_prefix in (
        "visit ", "go to ", "try ", "check out ", "explore ",
        "head to ", "drop by ", "stop by ", "at ", "in ", "from ",
    ):
        if low.startswith(strip_prefix):
            low = low[len(strip_prefix):]
            tokens = low.split()
            break

    for i, tok in enumerate(tokens):
        if tok not in _VENUE_WORDS:
            continue

        # Take up to 2 words before the venue word.
        start = max(0, i - 2)
        prefix = tokens[start:i]
        # Reject if every prefix word is generic.
        meaningful_prefix = [
            w for w in prefix
            if len(w) >= 3 and w not in _GENERIC_PREFIXES
            and w not in _BOILERPLATE
        ]
        if not meaningful_prefix and i == 0:
            # Venue word at start with no modifier: just the venue word itself
            # (e.g. "Cafe Coffee Day" - but we'd need more context, skip)
            continue

        phrase = " ".join(tokens[start:i + 1])
        # Require at least one meaningful modifier word before the venue word.
        if not meaningful_prefix:
            continue
        name = phrase.title()
        names.append(name)

    return names


def extract_restaurant_names_from_texts(texts: List[str]) -> List[str]:
    """
    Filter extracted texts to find potential restaurant/venue names.

    Two paths:
    - OCR text (capitalized): strict proper-noun sequence filter.
    - Whisper text (lowercase): venue-word + adjacent words pattern.
    Generic phrases ('Best Restaurant', 'Rooftop Cafes') are rejected.
    """
    names: List[str] = []
    seen = set()

    for text in texts:
        if not text:
            continue
        for line in re.split(r"[.!?\n]", text):
            line = " ".join(line.split())
            if len(line) < 5 or len(line) > 120:
                continue

            line_lower = line.lower()
            if not any(ind in line_lower for ind in _VENUE_WORDS):
                continue

            # Path A: capitalized text (OCR) — strict proper-noun filter.
            if any(c.isupper() for c in line):
                for match in _NAME_RE.findall(line):
                    name = match.strip(" -–—.,:;|•*\"'")
                    if not (5 < len(name) < 60):
                        continue
                    if not re.search(r"[A-Za-z]{3,}", name):
                        continue
                    if not _is_proper_noun_sequence(name):
                        continue
                    if _looks_generic(name):
                        continue
                    key = re.sub(r"[^a-z0-9]", "", name.lower())
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    names.append(name)
            # Path B: lowercase text (Whisper) — venue-word adjacency.
            else:
                for name in _extract_from_whisper_text(line):
                    if not (5 < len(name) < 60):
                        continue
                    if _looks_generic(name):
                        continue
                    key = re.sub(r"[^a-z0-9]", "", name.lower())
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    names.append(name)

    return names
