"""
Lost <-> found matching.

When someone posts, their post is compared with open posts of the other kind
(lost against found, found against lost) that were pinned NEARBY. A pair only
counts as a match if all of these hold:

  1. Place: the two pins are within FTL["MATCH_RADIUS_M"] (1.5 km by default).
     "Lost at Majestic, found in Whitefield" is never suggested.
  2. Time: the item was found after it was lost (with a day's slack for
     guessed times), and not months later.
  3. Kind of item: same category, or one of them chose "Other".
  4. Something specific in common: shared words in the title/description
     (with synonyms: phone = mobile, purse = wallet...) or photos that look
     alike. Two "electronics" posts with nothing else in common don't match.

Then a score from 0 to 1 combines category, words, distance and photos. At or
above FTL["MATCH_MIN_SCORE"] the owner of the lost item gets a notification
(and an email), and the finder is told too, so neither has to scroll the feed
hoping to spot it.
"""
import logging
import re
import threading
from datetime import timedelta

from django.conf import settings
from django.contrib.gis.measure import D
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from web import locks

from .images import ALIKE_SIMILARITY, similarity
from .models import Category, Notification, Post

log = logging.getLogger("findit")

STOPWORDS = {
    "a", "an", "and", "the", "of", "in", "on", "at", "to", "for", "with", "near", "my", "i", "it", "is", "was",
    "lost", "found", "lose", "missing", "someone", "please", "help", "item", "thing", "this", "that", "has",
    "have", "had", "from", "by", "or", "its", "it's", "some", "one", "very", "new", "old", "inside", "around",
    "left", "kept", "got", "today", "yesterday", "morning", "evening", "night", "afternoon", "contact", "me",
    "if", "any", "anyone", "seen", "reward", "pls", "plz", "colour", "color", "small", "big", "large",
}

# Different words people use for the same thing.
SYNONYMS = {
    "mobile": "phone", "smartphone": "phone", "iphone": "phone", "cellphone": "phone", "cell": "phone",
    "purse": "wallet", "billfold": "wallet",
    "backpack": "bag", "rucksack": "bag", "handbag": "bag", "sling": "bag", "tote": "bag", "satchel": "bag",
    "spectacles": "glasses", "specs": "glasses", "sunglasses": "glasses", "shades": "glasses",
    "earphones": "earbuds", "airpods": "earbuds", "headphones": "earbuds", "earpods": "earbuds", "buds": "earbuds",
    "keychain": "keys", "key": "keys",
    "aadhaar": "aadhar", "aadhar": "aadhar", "licence": "license", "dl": "license",
    "watch": "watch", "smartwatch": "watch",
    "laptop": "laptop", "notebook": "laptop", "macbook": "laptop",
    "umbrella": "umbrella", "brolly": "umbrella",
    "bottle": "bottle", "flask": "bottle",
    "jacket": "jacket", "hoodie": "jacket", "sweater": "jacket", "sweatshirt": "jacket",
    "puppy": "dog", "doggy": "dog", "kitten": "cat", "kitty": "cat",
    "grey": "gray", "golden": "gold", "silvery": "silver",
}

COLOURS = {
    "black", "white", "gray", "silver", "gold", "red", "maroon", "pink", "orange", "yellow", "green",
    "blue", "navy", "purple", "violet", "brown", "beige", "tan", "cream", "transparent",
}


def tokens(*texts):
    words = set()
    for text in texts:
        for word in re.findall(r"[a-z0-9]+", (text or "").lower()):
            if word.endswith("s") and len(word) > 4 and word[:-1] in SYNONYMS.values():
                word = word[:-1]  # "bags" -> "bag"
            word = SYNONYMS.get(word, word)
            if word in STOPWORDS or (len(word) < 3 and not word.isdigit()):
                continue
            words.add(word)
    return words


def _post_words(post):
    # Worked out once per post object: one post is compared with many others.
    if not hasattr(post, "_match_words"):
        post._match_words = tokens(post.title, post.description, post.landmark)
    return post._match_words


def _fingerprints(post):
    if not hasattr(post, "_match_prints"):
        post._match_prints = [image.fingerprint for image in post.images.all() if image.fingerprint]
    return post._match_prints


def _metres(a, b):
    from .serializers import haversine_m

    return haversine_m(a, b)


def evaluate(a, b):
    """
    Compare two posts of opposite kinds. Returns None if they can't be the
    same item, else {"score", "distance_m", "reasons"}.
    """
    if a.post_type == b.post_type or a.author_id == b.author_id:
        return None
    lost, found = (a, b) if a.post_type == Post.Type.LOST else (b, a)

    # 1. Place. Public points only: a "kept it with me" item's real spot is
    # never used, and its fuzz (up to the approximate radius) is allowed for.
    radius = settings.FTL["MATCH_RADIUS_M"]
    if found.is_approximate:
        radius += settings.FTL["APPROX_RADIUS_M"]
    distance = _metres(lost.public_location or lost.location, found.public_location or found.location)
    if distance > radius:
        return None

    # 2. Time: found after it was lost (a day of slack for guessed times).
    if found.occurred_at < lost.occurred_at - timedelta(days=1):
        return None
    if found.occurred_at > lost.occurred_at + timedelta(days=settings.FTL["POST_LIFETIME_DAYS"] * 2):
        return None

    # 3. Category.
    if lost.category == found.category:
        category = 1.0
    elif Category.OTHER in (lost.category, found.category):
        category = 0.5
    else:
        return None

    # 4. Words and photos.
    lost_words, found_words = _post_words(lost), _post_words(found)
    shared = lost_words & found_words
    words = len(shared) / max(1, min(len(lost_words), len(found_words)))
    lost_colours, found_colours = lost_words & COLOURS, found_words & COLOURS
    colour_clash = bool(lost_colours and found_colours and not (lost_colours & found_colours))

    photo = None
    lost_prints, found_prints = _fingerprints(lost), _fingerprints(found)
    if lost_prints and found_prints:
        photo = max(similarity(x, y) for x in lost_prints for y in found_prints)

    if words < 0.2 and (photo is None or photo < ALIKE_SIMILARITY):
        return None  # nothing specific in common

    closeness = 1 - distance / radius
    parts = [(0.30, category), (0.35, min(1.0, words)), (0.20, closeness)]
    if photo is not None:
        parts.append((0.15, photo))
    score = sum(w * v for w, v in parts) / sum(w for w, _ in parts)
    if colour_clash:
        score *= 0.6  # "black wallet" vs "brown wallet"

    reasons = []
    if category == 1.0:
        reasons.append(f"Same kind of item ({lost.get_category_display().lower()})")
    if shared:
        reasons.append("Both mention " + ", ".join(sorted(shared)[:4]))
    if photo is not None and photo >= ALIKE_SIMILARITY:
        reasons.append("The photos look alike")
    rounded = int(round(distance / 50.0) * 50)
    reasons.append(
        f"Found about {rounded} m from where it was lost" if rounded >= 50 else "Found right where it was lost"
    )
    if colour_clash:
        reasons.append("But the colours mentioned are different")
    return {"score": round(score, 3), "distance_m": rounded, "reasons": reasons}


def candidates(post, limit=200):
    """Open posts of the other kind pinned near this one, nearest first."""
    from django.contrib.gis.db.models.functions import Distance

    point = post.public_location or post.location
    reach = settings.FTL["MATCH_RADIUS_M"] + settings.FTL["APPROX_RADIUS_M"]
    other = Post.Type.FOUND if post.post_type == Post.Type.LOST else Post.Type.LOST
    return (
        Post.objects.filter(post_type=other, status=Post.Status.OPEN, expires_at__gt=timezone.now())
        .exclude(author_id=post.author_id)
        .filter(public_location__dwithin=(point, D(m=reach)))
        .annotate(distance=Distance("public_location", point))
        .order_by("distance")
        .select_related("author")
        .prefetch_related("images")[:limit]
    )


def matches_for(post, limit=10):
    """[(other_post, result)] best first, for the "Possible matches" list."""
    if post.status != Post.Status.OPEN:
        return []
    found = []
    for other in candidates(post):
        result = evaluate(post, other)
        if result and result["score"] >= settings.FTL["MATCH_MIN_SCORE"]:
            found.append((other, result))
    found.sort(key=lambda pair: pair[1]["score"], reverse=True)
    return found[:limit]


def notify_matches(post):
    """
    Find matches for a new (or edited) post and tell both people. Each pair is
    only ever notified once. Returns the number of new notifications.
    """
    # Matching runs one post at a time, until this post is saved. Without it,
    # a lost and a found post sent at the same moment can't see each other
    # (neither is saved yet) and the match is never made.
    locks.lock(locks.MATCHING)
    wanted = []
    for other, result in matches_for(post, limit=20):
        lost, found = (post, other) if post.post_type == Post.Type.LOST else (other, post)
        for recipient_id, shown, about in ((lost.author_id, found, lost), (found.author_id, lost, found)):
            wanted.append(Notification(
                recipient_id=recipient_id, post=shown, about_post=about, score=result["score"],
                distance_m=result["distance_m"], reasons=result["reasons"],
            ))
    if not wanted:
        return 0
    # Skip pairs already notified (one query), then add the rest in one go.
    # The lock above means nobody else is adding these pairs meanwhile.
    existing = set(
        Notification.objects.filter(post__in={n.post for n in wanted}, about_post__in={n.about_post for n in wanted})
        .values_list("recipient_id", "post_id", "about_post_id")
    )
    created = [n for n in wanted if (n.recipient_id, n.post.pk, n.about_post.pk) not in existing]
    Notification.objects.bulk_create(created)
    emails = [n for n in created if n.about_post.post_type == Post.Type.LOST]
    if emails and settings.FTL["MATCH_EMAILS"]:
        ids = [n.pk for n in emails]
        transaction.on_commit(lambda: _email_in_background(ids))
    return len(created)


def safe_notify_matches(post):
    """Matching must never stop a post from being published."""
    try:
        with transaction.atomic():  # a savepoint: a failure here can't spoil the post's transaction
            return notify_matches(post)
    except Exception:
        log.exception("Matching failed for post %s", post.pk)
        return 0


# ------------------------------------------------------------------ email ---

def _email_in_background(notification_ids):
    # Sending can take a second or two; don't make the poster wait for it.
    def run():
        from django.db import connection

        try:
            send_match_emails(notification_ids)
        except Exception:
            log.exception("Match emails failed")
        finally:
            connection.close()  # this thread's own database connection

    threading.Thread(target=run, daemon=True).start()


def _one_line(text, limit=80):
    """Email subjects can't contain line breaks; keep them short too."""
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def send_match_emails(notification_ids):
    """Email the owners of lost items about their new matches (best effort)."""
    if notification_ids:
        limit = settings.FTL["MATCH_EMAILS_PER_DAY"]
        since = timezone.now() - timedelta(days=1)
        notes = Notification.objects.filter(
            pk__in=notification_ids, emailed=False, about_post__post_type=Post.Type.LOST
        ).select_related(
            "recipient", "post", "about_post"
        )
        for note in notes:
            user = note.recipient
            if not user.email or not user.is_active:
                continue
            if Notification.objects.filter(recipient=user, emailed=True, created_at__gte=since).count() >= limit:
                continue
            distance = f"about {note.distance_m} m from" if note.distance_m else "right at"
            try:
                send_mail(
                    subject=f"Findit: \"{_one_line(note.post.title)}\" looks like your lost item",
                    message=(
                        f"Hi {user.first_name or user.username},\n\n"
                        f"Someone posted a found item that looks like what you lost:\n\n"
                        f"  Found: {note.post.title}\n"
                        f"  Your post: {note.about_post.title}\n"
                        f"  Where: {distance} the place you pinned\n\n"
                        "Open Findit and look under Notifications (the bell on the feed) to see it.\n\n"
                        "Stay safe: meet in a public place, and never pay anyone to get your item back.\n"
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[user.email],
                    fail_silently=False,
                )
            except Exception as exc:
                log.error("Match email for notification %s failed: %s", note.pk, exc)
                continue
            Notification.objects.filter(pk=note.pk).update(emailed=True)
