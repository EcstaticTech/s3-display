"""Read local card metadata and notify the tray when decks change."""

import json
import os
import threading
import time
from pathlib import Path
from typing import Callable

SETTLE_DEBOUNCE_SECONDS = 0.2
FILE_READ_RETRIES = 3
FILE_READ_RETRY_SECONDS = 0.05


def load_deck(path: os.PathLike | str) -> list[dict]:
    with open(path, encoding="utf-8") as deck_file:
        document = json.load(deck_file)

    if isinstance(document, dict):
        cards = document.get("cards")
    elif isinstance(document, list):
        cards = document
    else:
        cards = None

    if (
        not isinstance(cards, list)
        or not cards
        or not all(isinstance(card, dict) for card in cards)
    ):
        raise ValueError("deck must contain a list of card objects")
    if any(not isinstance(card.get("id"), str) or not card["id"] for card in cards):
        raise ValueError("each deck card must have a non-empty string id")
    return cards


class DeckWatcher(threading.Thread):
    """Poll JSON card sources and report metadata without sending serial frames."""

    def __init__(
        self,
        path: os.PathLike | str,
        *,
        additional_paths: tuple[os.PathLike | str, ...] = (),
        poll_interval: float = 0.5,
        on_deck_loaded: Callable[[list[dict]], None] | None = None,
    ) -> None:
        super().__init__(name="DeckWatcher", daemon=True)
        self.paths = tuple(Path(source) for source in (path, *additional_paths))
        self.poll_interval = poll_interval
        self.on_deck_loaded = on_deck_loaded
        self._stop_event = threading.Event()
        self._last_signature: tuple[tuple[str, int], ...] | None = None
        self._status_lock = threading.Lock()
        self._last_error = ""

    def stop(self) -> None:
        self._stop_event.set()

    def get_last_error(self) -> str:
        with self._status_lock:
            return self._last_error

    def _source_files(self) -> list[Path]:
        files = set()
        for path in self.paths:
            if path.is_dir():
                files.update(
                    candidate
                    for candidate in path.glob("*.json")
                    if candidate.is_file()
                )
            else:
                files.add(path)
        return sorted(files, key=lambda source: str(source).casefold())

    def _signature(self) -> tuple[tuple[str, int], ...]:
        return tuple(
            (str(path.resolve()), path.stat().st_mtime_ns)
            for path in self._source_files()
        )

    def check_once(self) -> bool:
        """Check sources once; return true when card metadata was refreshed."""
        try:
            detected_signature = self._signature()
            if (
                self._last_signature is not None
                and detected_signature == self._last_signature
            ):
                return False
            if self._last_signature is not None and self._stop_event.wait(
                SETTLE_DEBOUNCE_SECONDS
            ):
                return False

            signature = self._signature()
            cards_by_id = {}
            for path, _ in signature:
                for card in self._load_deck_with_retries(path):
                    cards_by_id.setdefault(card["id"], card)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            with self._status_lock:
                self._last_error = str(exc)
            return False

        self._last_signature = signature
        cards = list(cards_by_id.values())
        with self._status_lock:
            self._last_error = ""
        if self.on_deck_loaded is not None:
            self.on_deck_loaded(cards)
        return True

    def _load_deck_with_retries(self, path: str) -> list[dict]:
        for attempt in range(FILE_READ_RETRIES):
            try:
                return load_deck(path)
            except (OSError, json.JSONDecodeError):
                if attempt + 1 == FILE_READ_RETRIES:
                    raise
                if self._stop_event.wait(FILE_READ_RETRY_SECONDS):
                    raise OSError("deck watcher stopped during file read")
        raise RuntimeError("unreachable deck read retry state")

    def run(self) -> None:
        while not self._stop_event.is_set():
            self.check_once()
            self._stop_event.wait(self.poll_interval)
