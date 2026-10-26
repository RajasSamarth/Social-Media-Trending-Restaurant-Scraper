"""
scrapers/llm_extractor.py

Optional LLM-based restaurant/venue name extractor for messy social media text.

Why this exists:
    Hardcoded keyword filters work for clean text ("Spice Villa Restaurant"),
    but fail on Whisper Hinglish transcripts ("vegge mountain panch"),
    captions without venue words ("lets take you to banjos"), and OCR garbage.

    An LLM understands semantics: it can identify "Banjo's" as a venue being
    discussed, recognize "27BCFPV6682M1ZN" as a GST number (not a name), and
    drop generic phrases ("perfect spot", "best cafe") without an endless
    keyword whitelist.

Design:
    * OPT-IN: disabled by default (`llm.enabled = false`). No API key needed
      for normal operation.
    * CANDIDATE-ONLY: only ambiguous/short texts are sent to the LLM, keeping
      cost and latency low. Clean candidates pass through the hardcoded filter
      untouched.
    * PROVIDERS: OpenAI, Anthropic, Ollama (local), or any OpenAI-compatible
      endpoint (base_url).

Config (config.json):
    "llm": {
        "enabled": false,
        "provider": "openai",          # openai | anthropic | ollama | openai_compatible
        "model": "gpt-4o-mini",        # or "llama-3.1-8b", "claude-3-haiku", etc.
        "api_key": null,               # or set env var LLM_API_KEY
        "base_url": null,              # for ollama: http://localhost:11434/v1
        "max_candidates": 10,          # max texts to send per run
        "temperature": 0.1,
        "timeout_sec": 30
    }

Usage:
    extractor = LLMExtractor(config)
    names = extractor.extract_restaurant_names(texts, location="Nagpur")
"""

from __future__ import annotations

import json
import os
import re
from typing import List, Optional

from rich.console import Console

console = Console()


class LLMExtractor:
    """
    Extract restaurant/venue names from social media text using an LLM.

    Intended as an optional enhancement on top of the hardcoded filters in
    media_processor.py. Only ambiguous candidates (short text, no venue word,
    lowercase Whisper output) are sent to the model.
    """

    def __init__(self, config: dict):
        cfg = config.get("llm", {}) or {}
        self.enabled = bool(cfg.get("enabled", False))
        self.provider = (cfg.get("provider") or "openai").lower()
        self.model = cfg.get("model") or "gpt-4o-mini"
        self.api_key = cfg.get("api_key") or os.environ.get("LLM_API_KEY") or ""
        self.base_url = cfg.get("base_url") or os.environ.get("LLM_BASE_URL") or ""
        self.max_candidates = int(cfg.get("max_candidates") or 10)
        self.temperature = float(cfg.get("temperature") or 0.1)
        self.timeout_sec = int(cfg.get("timeout_sec") or 30)

        self._client = None
        self._client_error: Optional[str] = None

    # ------------------------------------------------------------------
    # Client setup (lazy, provider-specific)
    # ------------------------------------------------------------------
    def _get_client(self):
        if self._client is not None or self._client_error:
            return self._client

        if not self.enabled:
            self._client_error = "LLM extractor is disabled"
            return None

        if not self.api_key:
            self._client_error = "LLM API key not set (config llm.api_key or env LLM_API_KEY)"
            return None

        try:
            if self.provider == "ollama":
                # Ollama exposes an OpenAI-compatible /v1/chat/completions endpoint
                import httpx  # type: ignore

                self._client = {
                    "type": "ollama",
                    "http": httpx.Client(
                        base_url=self.base_url or "http://localhost:11434",
                        timeout=self.timeout_sec,
                    ),
                }
            elif self.provider in ("openai", "openai_compatible"):
                import httpx  # type: ignore

                base = self.base_url or "https://api.openai.com/v1"
                self._client = {
                    "type": "openai",
                    "http": httpx.Client(base_url=base, timeout=self.timeout_sec),
                }
            elif self.provider == "anthropic":
                import httpx  # type: ignore

                self._client = {
                    "type": "anthropic",
                    "http": httpx.Client(
                        base_url="https://api.anthropic.com/v1",
                        timeout=self.timeout_sec,
                    ),
                }
            else:
                self._client_error = f"Unknown LLM provider: {self.provider}"
        except ImportError:
            self._client_error = "httpx not installed. Run: pip install httpx"
        except Exception as exc:  # noqa: BLE001
            self._client_error = f"LLM client init failed: {exc}"

        return self._client

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def extract_restaurant_names(
        self, texts: List[str], location: str = ""
    ) -> List[str]:
        """
        Extract restaurant/venue names from a list of raw text strings.

        Only ambiguous candidates are sent to the LLM. Clean candidates that
        already pass the hardcoded filter should be handled upstream (see
        media_processor.extract_restaurant_names_from_texts).

        Returns a list of cleaned venue-name candidates (may be empty).
        """
        if not self.enabled:
            return []

        client = self._get_client()
        if client is None:
            if self._client_error and not getattr(self, "_llm_warned", False):
                console.print(f"[yellow]  ! LLM extractor: {self._client_error}[/yellow]")
                self._llm_warned = True
            return []

        # Pick ambiguous candidates: short, lowercase (Whisper-like), or no
        # obvious venue word. Cap count to control cost/latency.
        candidates = self._select_candidates(texts)
        if not candidates:
            return []

        try:
            raw = self._chat(candidates, location)
            return self._parse_names(raw)
        except Exception as exc:  # noqa: BLE001
            console.print(f"[yellow]  ! LLM extraction error: {exc}[/yellow]")
            return []

    # ------------------------------------------------------------------
    # Candidate selection
    # ------------------------------------------------------------------
    @staticmethod
    def _select_candidates(texts: List[str]) -> List[str]:
        """Pick texts worth sending to the LLM."""
        venue_words = (
            "restaurant", "cafe", "café", "hotel", "dhaba", "diner", "eatery",
            "kitchen", "mess", "bar", "pub", "bistro", "lounge", "grill",
            "bakery", "foods", "food", "corner", "house", "hub", "spot",
            "joint", "point", "club", "resort", "canteen", "biryani",
            "pizzeria", "brewery", "coffee", "chai", "snacks", "dairy",
        )

        scored: List[tuple[int, str]] = []
        seen = set()
        for t in texts:
            if not t or len(t) > 200:
                continue
            key = re.sub(r"[^a-z0-9]", "", t.lower())
            if not key or key in seen:
                continue
            seen.add(key)

            score = 0
            low = t.lower()
            has_venue = any(v in low for v in venue_words)
            has_upper = any(c.isupper() for c in t)
            is_short = len(t) < 120

            # Ambiguous = short, lowercase, or no venue word
            if is_short:
                score += 2
            if not has_upper:
                score += 2
            if not has_venue:
                score += 2

            if score >= 2:  # ambiguous enough
                scored.append((score, t))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [t for _, t in scored[: max(1, 10)]]

    # ------------------------------------------------------------------
    # Provider chat calls
    # ------------------------------------------------------------------
    def _chat(self, candidates: List[str], location: str) -> str:
        client = self._get_client()
        if not client:
            return ""

        ctype = client["type"]
        http = client["http"]

        system = (
            "You extract restaurant and venue names from social media text "
            "(Instagram/Facebook captions, Whisper transcripts, OCR output). "
            "Return ONLY a JSON array of strings. Each string must be a clean "
            "venue name. Skip generic phrases (\"perfect spot\", \"best cafe\"), "
            "food items (\"paneer momo\", \"walnut brownie\"), GST numbers, "
            "hashtags, and anything that is not an actual place name. "
            "Preserve apostrophes and spacing (e.g. \"Haldiram's Dhaba\"). "
            "If no names are found, return []."
        )
        user = (
            f"Location context: {location or 'India'}\n\n"
            "Texts:\n" + "\n".join(f"- {t}" for t in candidates) +
            "\n\nJSON array of venue names:"
        )

        if ctype == "openai":
            payload = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": self.temperature,
            }
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            resp = http.post("/chat/completions", json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"]

        if ctype == "ollama":
            payload = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "stream": False,
                "options": {"temperature": self.temperature},
            }
            resp = http.post("/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
            return data.get("message", {}).get("content", "")

        if ctype == "anthropic":
            resp = http.post(
                "/messages",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model,
                    "system": system,
                    "messages": [{"role": "user", "content": user}],
                    "temperature": self.temperature,
                    "max_tokens": 500,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return "".join(
                b.get("text", "") for b in data.get("content", [])
            )

        return ""

    # ------------------------------------------------------------------
    # Response parsing
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_names(raw: str) -> List[str]:
        """Parse a JSON array from the LLM response, tolerating markdown fences."""
        text = raw.strip()

        # Strip ```json ... ``` fences if present
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
            text = text.strip()

        # Find the first [...] block
        start = text.find("[")
        end = text.rfind("]")
        if start == -1 or end == -1 or end < start:
            return []
        block = text[start : end + 1]

        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            # Fallback: extract quoted strings
            data = re.findall(r'"([^"]+)"', block)

        names: List[str] = []
        seen = set()
        for item in data:
            if not isinstance(item, str):
                continue
            name = item.strip(" -–—.,:;|•*\"'").strip()
            if not (3 < len(name) < 80):
                continue
            if not re.search(r"[A-Za-z]{3,}", name):
                continue
            key = re.sub(r"[^a-z0-9]", "", name.lower())
            if not key or key in seen:
                continue
            seen.add(key)
            names.append(name)

        return names
