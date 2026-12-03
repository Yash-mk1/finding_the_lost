"""
Photo handling: every upload is re-encoded so nothing from the original file
survives except the pixels. That strips EXIF (which holds the exact GPS
position and phone model), fixes rotation, shrinks large photos and blurs any
areas the finder marked as private (ID numbers, card numbers, addresses).
"""
import io
import math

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
# posts can be compared by picture ("this found bag looks like your lost bag")
# and searched with a photo. It is taken mostly from the middle of the photo
# (where the item usually is), after evening out exposure and a slight colour
# cast, so a photo taken in shade or under yellow light still matches:
#   - "col": colour histogram of the whole photo, and "lay": a 3 x 3 colour
#     layout, for the same scene photographed again;
#   - "item": colour histogram with the border colours (floor, table, hand)
#     counted less, for the same item on a different background;
#   - "ori"/"edge": edge directions and strength (texture and shape).
# Measured on re-shot photos (cropped, darker, brighter, tinted, rotated,
# blurred, compressed) and the same item on other backgrounds: the right photo
# comes first 95% of the time (the misses were near-identical white pages).
# It is good at "same colour and look", not at recognising the exact object,
# so it is one signal among category, words and distance. Plain Python on the
# free server; no GPU or extra library.

FINGERPRINT_VERSION = 4
SEARCH_MIN_SIMILARITY = 0.6  # search by photo: "looks alike" from here
SEARCH_CLOSEST_SIMILARITY = 0.45  # if none do, show the closest few from here
ALIKE_SIMILARITY = 0.7  # matching: "the photos look alike" (with category, place and time also required)
_HUE, _GREY, _ORI, _SIZE, _GRID = 12, 3, 8, 48, 3


def _centre_weights(n):
    c, spread = (n - 1) / 2, n * 0.4
    return [math.exp(-(((x - c) ** 2 + (y - c) ** 2) / (spread * spread)) / 2) for y in range(n) for x in range(n)]


_WEIGHTS = _centre_weights(_SIZE)


def _smoothstep(x, low, high):
    t = min(1.0, max(0.0, (x - low) / (high - low)))
    return t * t * (3 - 2 * t)


def fingerprint(img):
    """A dict describing how the photo looks (see above), for similarity()."""
    n = _SIZE
    pixels = list(img.convert("RGB").resize((n, n), Image.Resampling.BILINEAR).getdata())

    # Even out a colour cast (limited, so a red bag stays red) and exposure.
    means = [sum(p[i] for p in pixels) / len(pixels) or 1.0 for i in range(3)]
    grey = sum(means) / 3
    gains = [min(1.14, max(0.88, grey / m)) for m in means]
    pixels = [tuple(min(255, int(p[i] * gains[i])) for i in range(3)) for p in pixels]
    brightness = sorted(sum(p) / 3 for p in pixels)
    top = max(brightness[int(len(brightness) * 0.97)], 30)
    pixels = [tuple(min(255, int(c * 230 / top)) for c in p) for p in pixels]
    balanced = Image.new("RGB", (n, n))
    balanced.putdata(pixels)

    hsv = list(balanced.convert("HSV").getdata())
    shares = []  # per pixel: [(bin, share), ...]
    for h, s, v in hsv:
        # Each pixel is shared between its hue and its grey level by how
        # colourful it is, so a slightly greyer re-shot doesn't jump bins.
        chroma = _smoothstep(s, 25, 70) * _smoothstep(v, 25, 60)
        f = h * _HUE / 256.0 - 0.5
        i, t = math.floor(f), f - math.floor(f)
        g = v * (_GREY - 1) / 255.0
        j = min(int(g), _GREY - 2)
        u = g - j
        shares.append(((i % _HUE, chroma * (1 - t)), ((i + 1) % _HUE, chroma * t),
                       (_HUE + j, (1 - chroma) * (1 - u)), (_HUE + j + 1, (1 - chroma) * u)))
    # Colours of the photo's border: mostly floor, table or hand.
    ring = max(3, n // 8)
    border = [0.0] * (_HUE + _GREY)
    for index, share in enumerate(shares):
        y, x = divmod(index, n)
        if x < ring or y < ring or x >= n - ring or y >= n - ring:
            for b, w in share:
                border[b] += w
    border_total = sum(border) or 1.0
    border = [b / border_total for b in border]

    colours = [0.0] * (_HUE + _GREY)
    item = [0.0] * (_HUE + _GREY)
    cells = [[0.0, 0.0, 0.0, 0] for _ in range(_GRID * _GRID)]
    for index, (share, weight, rgb) in enumerate(zip(shares, _WEIGHTS, pixels)):
        for b, w in share:
            colours[b] += weight * w
            # Colours common in the border count less for "the item".
            item[b] += weight * w * (1 - 0.85 * min(1.0, border[b] / 0.3))
        y, x = divmod(index, n)
        cell = cells[(y * _GRID // n) * _GRID + (x * _GRID // n)]
        cell[0] += rgb[0]
        cell[1] += rgb[1]
        cell[2] += rgb[2]
        cell[3] += 1
    item_total = sum(item)
    if item_total < 0.12 * (sum(colours) or 1.0):  # the item is the same colour as its background
        item, item_total = colours[:], sum(colours)
    total = sum(colours) or 1.0
    layout = [round(cell[k] / cell[3]) for cell in cells for k in range(3)]

    grey_px = list(balanced.convert("L").filter(ImageFilter.GaussianBlur(1)).getdata())
    directions = [0.0] * _ORI
    strength = weights = 0.0
    for y in range(1, n - 1):
        for x in range(1, n - 1):
            i = y * n + x
            gx, gy = grey_px[i + 1] - grey_px[i - 1], grey_px[i + n] - grey_px[i - n]
            magnitude, weight = math.hypot(gx, gy), _WEIGHTS[i]
            weights += weight
            if magnitude < 8:
                continue
            a = (math.atan2(gy, gx) % math.pi) * _ORI / math.pi - 0.5
            k, t = math.floor(a), a - math.floor(a)
            directions[k % _ORI] += weight * magnitude * (1 - t)
            directions[(k + 1) % _ORI] += weight * magnitude * t
            strength += weight * magnitude
    edge_total = sum(directions) or 1.0
    return {
        "v": FINGERPRINT_VERSION,
        "col": [round(c / total, 4) for c in colours],
        "item": [round(c / (item_total or 1.0), 4) for c in item],
        "lay": layout,
        "ori": [round(d / edge_total, 4) for d in directions],
        "edge": round(strength / (weights or 1.0), 2),
    }


def is_current(print_):
    return isinstance(print_, dict) and print_.get("v") == FINGERPRINT_VERSION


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


def similarity(a, b):
    """0..1: how alike two photos look. SEARCH_MIN_SIMILARITY+ is worth showing."""
    if not (is_current(a) and is_current(b)):
        return 0.0  # an older fingerprint: re-made on the next server start
    try:
        colour = sum(min(x, y) for x, y in zip(a["col"], b["col"]))
        distance = math.sqrt(sum((x - y) ** 2 for x, y in zip(a["lay"], b["lay"])) / len(a["lay"]))
        layout = max(0.0, 1 - distance / 60)
        if max(a["edge"], b["edge"]) < 1:  # both plain, with no edges at all
            shape = edges = 1.0
        else:
            shape = max(0.0, (sum(min(x, y) for x, y in zip(a["ori"], b["ori"])) - 0.55) / 0.45)
            edges = min(a["edge"], b["edge"]) / max(a["edge"], b["edge"])
        item = sum(min(x, y) for x, y in zip(a["item"], b["item"]))
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return 0.0
    # Same scene re-shot, or the same item on a different background.
    scene = 0.45 * colour + 0.30 * layout + 0.15 * shape + 0.10 * edges
    alone = 0.70 * item + 0.15 * shape + 0.15 * edges
    return round(max(scene, alone), 3)
