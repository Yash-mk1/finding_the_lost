"""
Photo handling: every upload is re-encoded so nothing from the original file
survives except the pixels. That strips EXIF (which holds the exact GPS
position and phone model), fixes rotation, shrinks large photos and blurs any
areas the finder marked as private (ID numbers, card numbers, addresses).
"""
import io

from django.conf import settings
from django.core.files.base import ContentFile
from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError


class ImageError(ValueError):
    pass


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, float(value)))


def blur_regions(img, regions):
    """
    Blur rectangles given as fractions of the image size:
    [{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.1}, ...]. Fractions keep the
    phone and server in agreement whatever size the photo ends up.
    """
    width, height = img.size
    for region in regions or []:
        try:
            x = _clamp(region["x"])
            y = _clamp(region["y"])
            w = _clamp(region["w"])
            h = _clamp(region["h"])
        except (KeyError, TypeError, ValueError):
            raise ImageError("Each blur region needs numeric x, y, w and h between 0 and 1.")
        left, top = int(x * width), int(y * height)
        right, bottom = int(min(1.0, x + w) * width), int(min(1.0, y + h) * height)
        if right - left < 2 or bottom - top < 2:
            continue
        box = (left, top, right, bottom)
        patch = img.crop(box)
        # Pixelate, then blur: a plain blur on large text can stay readable.
        small = patch.resize(
            (max(1, patch.width // 16), max(1, patch.height // 16)), Image.Resampling.BILINEAR
        )
        patch = small.resize(patch.size, Image.Resampling.NEAREST).filter(
            ImageFilter.GaussianBlur(radius=max(4, min(patch.size) // 10))
        )
        img.paste(patch, box)
    return img


def clean_image(uploaded_file, regions=None):
    """Return (ContentFile, width, height) of a metadata-free JPEG."""
    limit_mb = settings.FTL["MAX_IMAGE_MB"]
    if uploaded_file.size > limit_mb * 1024 * 1024:
        raise ImageError(f"Each photo must be under {limit_mb} MB.")
    try:
        img = Image.open(uploaded_file)
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        # DecompressionBombError: a small file that unpacks to billions of pixels.
        raise ImageError("That file isn't a photo we can read.")

    img = ImageOps.exif_transpose(img)  # apply the phone's rotation before dropping EXIF
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")

    max_side = settings.FTL["IMAGE_MAX_SIDE_PX"]
    img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    img = blur_regions(img, regions)

    # Copy pixels into a fresh image so no metadata (EXIF, XMP, ICC, GPS) is carried over.
    clean = Image.new(img.mode, img.size)
    clean.paste(img)

    buffer = io.BytesIO()
    clean.save(buffer, format="JPEG", quality=82, optimize=True)
    content = ContentFile(buffer.getvalue(), name="photo.jpg")
    content.fingerprint = fingerprint(clean)  # for matching and search by photo
    return content, clean.width, clean.height


# ------------------------------------------------------- photo fingerprints ---
# A small description of what a photo looks like, kept with each photo so
# posts can be compared by picture ("this found bag looks like your lost
# bag") and searched with a photo. Two parts:
#   - a colour histogram of the middle of the photo (where the item usually
#     is): survives a different background, angle and lighting reasonably well;
#   - a difference hash (dHash) of the shape: near-identical for the same photo
#     or a re-shot from the same angle.
# It is deliberately simple and runs on the free server without a GPU. It is
# good at "same colour and look", not at recognising the exact object, so it is
# only ever one signal among category, words and distance.

HUE_BINS = 12
GREY_BINS = 4


def _bin(h, s, v):
    if s > 60 and v > 50:  # a real colour: bin by hue
        # Shifted half a bin so pure red (hue 0, where the wheel wraps) sits in
        # the middle of a bin instead of on the edge of two.
        return (((h + 256 // (2 * HUE_BINS)) % 256) * HUE_BINS) // 256
    return HUE_BINS + min(GREY_BINS - 1, (v * GREY_BINS) // 256)  # grey/white/black by brightness


def _histogram(pixels):
    hist = [0.0] * (HUE_BINS + GREY_BINS)
    for h, s, v in pixels:
        hist[_bin(h, s, v)] += 1
    total = sum(hist) or 1.0
    return [x / total for x in hist]


def fingerprint(img):
    """{'dhash': '16 hex chars', 'hist': [16 floats summing to 1]} for a PIL image."""
    rgb = img.convert("RGB")
    width, height = rgb.size
    dx, dy = int(width * 0.15), int(height * 0.15)
    centre = rgb.crop((dx, dy, width - dx, height - dy))

    gray = centre.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = list(gray.getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (pixels[row * 9 + col] > pixels[row * 9 + col + 1])

    # The border of the photo is mostly background (table, floor, road). Leave
    # its colours out of the middle's histogram so two red bags on different
    # floors look alike, and a red and a blue bag on the same floor don't.
    small = rgb.resize((64, 64), Image.Resampling.BILINEAR).convert("HSV")
    data = list(small.getdata())
    border, middle = [], []
    for index, pixel in enumerate(data):
        x, y = index % 64, index // 64
        (border if x < 6 or x >= 58 or y < 6 or y >= 58 else middle).append(pixel)
    background = _histogram(border)
    item = [p for p in middle if background[_bin(*p)] < 0.25]
    # If the item is the same colour as its background, keep everything.
    hist = _histogram(item if len(item) >= len(middle) * 0.1 else middle)
    return {"dhash": f"{bits:016x}", "hist": [round(x, 4) for x in hist]}


def fingerprint_file(file_obj):
    """Fingerprint of a stored photo, or None if it can't be read."""
    try:
        file_obj.open("rb")
        with Image.open(file_obj) as img:
            img.load()
            return fingerprint(img)
    except Exception:  # missing file, storage offline, unreadable photo
        return None
    finally:
        try:
            file_obj.close()
        except Exception:
            pass


def _soften(hist):
    """Let each hue share a little with its neighbours, so dark red and red,
    or orange and yellow under different light, still count as close."""
    if len(hist) != HUE_BINS + GREY_BINS:
        return hist
    hues = hist[:HUE_BINS]
    soft = [0.6 * hues[i] + 0.2 * hues[i - 1] + 0.2 * hues[(i + 1) % HUE_BINS] for i in range(HUE_BINS)]
    return soft + list(hist[HUE_BINS:])


def similarity(a, b):
    """0..1: how alike two fingerprints look. 0.55+ is 'worth a look'."""
    if not a or not b or not a.get("hist") or not b.get("hist"):
        return 0.0
    colour = sum(min(x, y) for x, y in zip(_soften(a["hist"]), _soften(b["hist"])))  # histogram intersection
    try:
        distance = bin(int(a["dhash"], 16) ^ int(b["dhash"], 16)).count("1")
    except (KeyError, TypeError, ValueError):
        distance = 32
    if distance <= 6 and colour >= 0.5:  # the same photo, or a re-shot from the same angle
        return round(max(colour, 1 - distance / 64), 3)
    return round(colour, 3)
