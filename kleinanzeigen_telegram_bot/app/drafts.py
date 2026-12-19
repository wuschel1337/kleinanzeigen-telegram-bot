"""Drafts are stored on disk so they survive add-on restarts."""
from __future__ import annotations

import json
import logging
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from settings import DRAFTS_DIR, KAB_DIR

log = logging.getLogger(__name__)

# collecting -> processing -> review <-> editing/awaiting_price -> publishing -> published | review
STATES = ("collecting", "processing", "review", "editing", "awaiting_price", "publishing", "published", "discarded")


@dataclass
class Draft:
    id: str
    chat_id: int
    created: float = field(default_factory=time.time)
    state: str = "collecting"
    hints: list[str] = field(default_factory=list)
    originals: list[str] = field(default_factory=list)   # file names inside the draft dir
    images: list[str] = field(default_factory=list)      # prepared images (file names)
    cutout_done: bool = False   # a cut-out version of photo 1 exists (img_01_cut.jpg)
    cutout_used: bool = False   # the cut-out is the first ad image (else the plain photo img_01.jpg)
    ai: dict = field(default_factory=dict)
    category_path: str = ""     # e.g. "161/227/nintendo/nintendo_switch_1" when Kleinanzeigen needs a sub-selection
    price: int = 0
    price_type: str = "NEGOTIABLE"
    price_info: dict = field(default_factory=dict)
    shipping_type: str = "PICKUP"
    shipping_options: list[str] = field(default_factory=list)
    ad_id: str = ""
    ad_url: str = ""
    review_message_id: int = 0
    reserved: bool = False      # marked as reserved on Kleinanzeigen via /anzeigen
    hidden: bool = False        # hidden from /anzeigen (e.g. deleted on Kleinanzeigen by the user)

    @property
    def dir(self) -> Path:
        return DRAFTS_DIR / self.id

    def path(self, name: str) -> Path:
        return self.dir / name

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path("draft.json.tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path("draft.json"))


def new(chat_id: int) -> Draft:
    d = Draft(id=time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4], chat_id=chat_id)
    d.save()
    return d


def load(draft_id: str) -> Draft | None:
    p = DRAFTS_DIR / draft_id / "draft.json"
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    known = Draft.__dataclass_fields__
    return Draft(**{k: v for k, v in data.items() if k in known})


def all_drafts() -> list[Draft]:
    out = []
    if DRAFTS_DIR.exists():
        for p in sorted(DRAFTS_DIR.iterdir()):
            d = load(p.name) if p.is_dir() else None
            if d:
                out.append(d)
    return out


def active_for_chat(chat_id: int, states: tuple[str, ...]) -> Draft | None:
    """Newest draft of this chat in one of the given states."""
    for d in reversed(all_drafts()):
        if d.chat_id == chat_id and d.state in states:
            return d
    return None


DONE_DAYS = 30        # discarded / never published drafts
PUBLISHED_DAYS = 120  # published ads stay longer so /anzeigen can still extend/reserve them


def cleanup(now: float | None = None) -> int:
    """Remove old drafts (photos + kleinanzeigen-bot ad files) and old logs. Returns number of drafts removed."""
    now = now or time.time()
    removed = 0
    for d in all_drafts():
        if d.state in ("collecting", "processing", "publishing"):
            continue  # possibly still in use
        limit = PUBLISHED_DAYS if d.state == "published" else DONE_DAYS
        if now - d.created < limit * 86400:
            continue
        shutil.rmtree(d.dir, ignore_errors=True)
        shutil.rmtree(KAB_DIR / "ads" / d.id, ignore_errors=True)
        removed += 1
    logs = KAB_DIR / "logs"
    if logs.exists():
        for f in logs.glob("*.log"):
            try:
                if now - f.stat().st_mtime > DONE_DAYS * 86400:
                    f.unlink()
            except OSError:
                pass
    big = KAB_DIR / "kleinanzeigen-bot.log"   # grows forever otherwise
    try:
        if big.stat().st_size > 5_000_000:
            data = big.read_bytes()[-1_000_000:]
            big.write_bytes(data[data.find(b"\n") + 1:])
    except OSError:
        pass
    if removed:
        log.info("Aufgeräumt: %d alte Entwürfe entfernt", removed)
    return removed
