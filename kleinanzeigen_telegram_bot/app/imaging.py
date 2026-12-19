"""Image preparation: background removal and resizing."""
from __future__ import annotations

import base64
import io
import logging
import threading
from pathlib import Path

from PIL import Image, ImageOps

log = logging.getLogger(__name__)

MAX_SIDE = 1600
BACKGROUNDS = {"white": (255, 255, 255), "lightgrey": (242, 242, 242)}

_sessions: dict[str, object] = {}
_session_lock = threading.Lock()
_unavailable_reason = ""   # set once if rembg cannot run on this system
DEFAULT_MODEL = "isnet-general-use"  # BiRefNet needs >7 GB RAM on CPU, too much for an add-on


def _rembg(model: str = DEFAULT_MODEL):
    """Return (remove, session) or (None, None) if background removal cannot run here."""
    global _unavailable_reason
    with _session_lock:
        if _unavailable_reason:
            return None, None
        try:
            from rembg import new_session, remove  # imported lazily, takes a moment

            if model not in _sessions:
                _sessions[model] = new_session(model)
            return remove, _sessions[model]
        except Exception as e:  # noqa: BLE001 - e.g. numpy needs a CPU feature the VM does not expose
            _unavailable_reason = str(e).strip().splitlines()[-1] if str(e).strip() else type(e).__name__
            log.error("Freistellen auf diesem System nicht verfügbar: %s", e)
            return None, None


def unavailable_reason() -> str:
    return _unavailable_reason


def load_rgb(path: Path) -> Image.Image:
    img = Image.open(path)
    img = ImageOps.exif_transpose(img)
    return img.convert("RGB")


def _fit(img: Image.Image, max_side: int = MAX_SIDE) -> Image.Image:
    img = img.copy()
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    return img


def prepare_plain(src: Path, dst: Path) -> Path:
    """Rotate according to EXIF, shrink and save as JPEG."""
    _fit(load_rgb(src)).save(dst, "JPEG", quality=90)
    return dst


WORK_SIDE = 1200          # size used for background removal (matting cost grows with pixels)
MIN_ALPHA = 24            # alpha below this is treated as background (removes faint halos)
MIN_PART_RATIO = 0.04     # parts smaller than 4 % of the largest part are removed as leftovers


def clean_mask(cut: Image.Image) -> Image.Image:
    """Remove faint halos and small detached leftovers (fringes, background specks) from the mask."""
    import numpy as np
    from scipy import ndimage

    alpha = np.array(cut.getchannel("A"))
    alpha[alpha < MIN_ALPHA] = 0
    solid = alpha >= 128
    labels, count = ndimage.label(solid)
    if count > 1:
        sizes = ndimage.sum(solid, labels, index=np.arange(1, count + 1))
        keep_ids = np.nonzero(sizes >= sizes.max() * MIN_PART_RATIO)[0] + 1
        keep = np.isin(labels, keep_ids)
        # semi-transparent edge pixels stay only next to a kept part
        keep = ndimage.binary_dilation(keep, iterations=3)
        alpha[~keep] = 0
    # a 1-px blur of the alpha softens jagged steps without visibly shrinking the object
    alpha = ndimage.uniform_filter(alpha.astype(np.float32), size=3)
    out = cut.copy()
    out.putalpha(Image.fromarray(alpha.clip(0, 255).astype(np.uint8)))
    return out


def prepare_cutout(src: Path, dst: Path, background: str, model: str = DEFAULT_MODEL) -> tuple[Path, bool]:
    """Remove the background and place the object centred on a plain square.

    Returns (path, cutout_done). Falls back to the plain image if the cutout
    finds no clear object (e.g. very cluttered photo).
    """
    color = BACKGROUNDS.get(background)
    if color is None:
        return prepare_plain(src, dst), False

    remove, session = _rembg(model)
    if remove is None:
        return prepare_plain(src, dst), False

    original = load_rgb(src)
    work = _fit(original, WORK_SIDE)
    try:
        try:
            # alpha matting: refines the edge zone of the mask -> cleaner, softer edges
            cut = remove(work, session=session, alpha_matting=True,
                         alpha_matting_foreground_threshold=240,
                         alpha_matting_background_threshold=10,
                         alpha_matting_erode_size=10)
        except Exception:  # noqa: BLE001 - matting can fail on unusual images
            log.warning("Alpha-Matting fehlgeschlagen, freistellen ohne Matting", exc_info=True)
            cut = remove(work, session=session, post_process_mask=True)
        cut = clean_mask(cut)
    except Exception:  # noqa: BLE001 - never lose the photo because of the cutout
        log.exception("Freistellen fehlgeschlagen, nutze Originalbild")
        return prepare_plain(src, dst), False

    alpha = cut.getchannel("A").point(lambda v: 255 if v > 20 else 0)
    bbox = alpha.getbbox()
    if not bbox:
        return prepare_plain(src, dst), False
    obj_area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
    if obj_area < 0.03 * work.width * work.height:
        log.info("Freigestelltes Objekt zu klein (%s px), nutze Originalbild", obj_area)
        return prepare_plain(src, dst), False

    obj = cut.crop(bbox)
    side = int(max(obj.width, obj.height) * 1.16)  # ~8 % margin on each side
    canvas = Image.new("RGB", (side, side), color)
    canvas.paste(obj, ((side - obj.width) // 2, (side - obj.height) // 2), obj)
    _fit(canvas).save(dst, "JPEG", quality=90)
    return dst, True


def to_base64_jpeg(path: Path, max_side: int = 1024) -> str:
    buf = io.BytesIO()
    _fit(load_rgb(path), max_side).save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")
