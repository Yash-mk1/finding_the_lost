import io
import json
import math
import os
import re

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core import mail
from django.core.cache import cache
from django.utils import timezone
from PIL import Image
from rest_framework.test import APITestCase

from .models import Claim, Handover, Post

User = get_user_model()
BANGALORE = (12.9716, 77.5946)


def photo_with_gps(name="item.jpg", size=(1200, 900)):
    """A JPEG carrying EXIF GPS data, like a real phone photo."""
    img = Image.new("RGB", size, "#3366aa")
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"  # Make
    exif[0x8825] = {1: "N", 2: (12.0, 58.0, 17.0), 3: "E", 4: (77.0, 35.0, 40.0)}  # GPSInfo
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", exif=exif)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


def latest_code(email):
    """The 6-digit code from the newest email sent to this address."""
    for message in reversed(mail.outbox):
        if email in message.to:
            return re.search(r"\b(\d{6})\b", message.body).group(1)
    raise AssertionError(f"No email was sent to {email}")


def metres_between(a, b):
    lng1, lat1, lng2, lat2 = map(math.radians, (a[1], a[0], b[1], b[0]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


class ApiTestCase(APITestCase):
    def setUp(self):
        cache.clear()  # throttle counters live in the cache
        self.finder = self.register("finder")
        self.owner = self.register("owner")
        self.stranger = self.register("stranger")

    def register(self, username):
        """Sign up and confirm the email, the way the app does."""
        saved = self.client._credentials.copy()
        self.client.credentials()
        response = self.client.post("/api/auth/register/", {
            "username": username, "email": f"{username}@example.com", "password": "a-strong-pass-42",
        })
        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(response.data["verification_required"])
        code = latest_code(f"{username}@example.com")
        response = self.client.post("/api/auth/verify-email/", {"username": username, "code": code})
        self.assertEqual(response.status_code, 200, response.data)
        self.client.credentials(**saved)
        return {"token": response.data["token"], "id": response.data["user"]["id"]}

    def as_user(self, who):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {who['token']}")

    def anonymous(self):
        self.client.credentials()

    def create_found(self, who=None, handover=Handover.KEPT, lat=BANGALORE[0], lng=BANGALORE[1], **extra):
        self.as_user(who or self.finder)
        data = {
            "post_type": "found", "title": "Black phone", "category": "electronics",
            "latitude": lat, "longitude": lng, "accuracy_m": 8, "landmark": "Near Gate 2",
            "handover": handover, "images": [photo_with_gps()],
        }
        if handover == Handover.KEPT:
            data["verification_question"] = "What is the wallpaper?"
        if handover in (Handover.POLICE, Handover.DESK):
            data["handover_details"] = "Rajajinagar Police Station"
        data.update(extra)
        response = self.client.post("/api/posts/", data, format="multipart")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data


class AuthTests(ApiTestCase):
    def test_login_with_username_or_email(self):
        self.anonymous()
        for identifier in ("finder", "finder@example.com"):
            response = self.client.post("/api/auth/login/", {"username": identifier, "password": "a-strong-pass-42"})
            self.assertEqual(response.status_code, 200)
            self.assertIn("token", response.data)

    def test_wrong_password(self):
        response = self.client.post("/api/auth/login/", {"username": "finder", "password": "nope"})
        self.assertEqual(response.status_code, 400)

    def test_duplicate_username_rejected(self):
        response = self.client.post("/api/auth/register/", {
            "username": "Finder", "email": "x@example.com", "password": "a-strong-pass-42",
        })
        self.assertEqual(response.status_code, 400)


class PostCreationTests(ApiTestCase):
    def test_photo_metadata_is_stripped_and_resized(self):
        post = self.create_found(handover=Handover.POLICE)
        stored = Post.objects.get(pk=post["id"]).images.first()
        with stored.image.open("rb") as handle:
            img = Image.open(handle)
            self.assertEqual(len(img.getexif()), 0, "EXIF (including GPS) must be removed")
            self.assertLessEqual(max(img.size), 1600)

    def test_found_post_requires_photo_handover_and_landmark(self):
        self.as_user(self.finder)
        response = self.client.post("/api/posts/", {
            "post_type": "found", "title": "Keys", "category": "keys", "latitude": 12.9, "longitude": 77.5,
        }, format="multipart")
        self.assertEqual(response.status_code, 400)
        for field in ("images", "handover", "landmark"):
            self.assertIn(field, response.data)

    def test_kept_needs_verification_question(self):
        self.as_user(self.finder)
        response = self.client.post("/api/posts/", {
            "post_type": "found", "title": "Watch", "category": "jewellery", "latitude": 12.9, "longitude": 77.5,
            "landmark": "Library", "handover": "kept", "images": [photo_with_gps()],
        }, format="multipart")
        self.assertEqual(response.status_code, 400)
        self.assertIn("verification_question", response.data)

    def test_police_needs_station_name(self):
        self.as_user(self.finder)
        response = self.client.post("/api/posts/", {
            "post_type": "found", "title": "Wallet", "category": "wallet", "latitude": 12.9, "longitude": 77.5,
            "landmark": "Bus stop", "handover": "police", "images": [photo_with_gps()],
        }, format="multipart")
        self.assertEqual(response.status_code, 400)
        self.assertIn("handover_details", response.data)

    def test_documents_must_be_blurred(self):
        self.as_user(self.finder)
        base = {
            "post_type": "found", "title": "Aadhaar card", "category": "documents", "latitude": 12.9,
            "longitude": 77.5, "landmark": "Metro", "handover": "police", "handover_details": "Station",
        }
        response = self.client.post("/api/posts/", {**base, "images": [photo_with_gps()]}, format="multipart")
        self.assertEqual(response.status_code, 400)
        self.assertIn("blur_regions", response.data)

        regions = json.dumps([[{"x": 0.1, "y": 0.4, "w": 0.6, "h": 0.2}]])
        response = self.client.post(
            "/api/posts/", {**base, "images": [photo_with_gps()], "blur_regions": regions}, format="multipart"
        )
        self.assertEqual(response.status_code, 201, response.data)

    def test_lost_post_without_photo(self):
        self.as_user(self.owner)
        response = self.client.post("/api/posts/", {
            "post_type": "lost", "title": "Lost umbrella", "category": "other",
            "latitude": 12.9, "longitude": 77.5, "handover": "kept",
        }, format="multipart")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["handover"], "")

    def test_anonymous_cannot_post(self):
        self.anonymous()
        response = self.client.post("/api/posts/", {"post_type": "lost"}, format="multipart")
        self.assertEqual(response.status_code, 401)


class LocationPrivacyTests(ApiTestCase):
    def test_kept_item_location_is_approximate_for_public(self):
        post = self.create_found(handover=Handover.KEPT)
        self.anonymous()
        public = self.client.get(f"/api/posts/{post['id']}/").data
        self.assertTrue(public["location_is_approximate"])
        self.assertIsNone(public["accuracy_m"])
        moved = metres_between(BANGALORE, (public["latitude"], public["longitude"]))
        self.assertGreater(moved, 50)
        self.assertLess(moved, 260)

        # The finder still sees the exact point.
        self.as_user(self.finder)
        mine = self.client.get(f"/api/posts/{post['id']}/").data
        self.assertFalse(mine["location_is_approximate"])
        self.assertAlmostEqual(mine["latitude"], BANGALORE[0], places=5)

    def test_public_location_is_stable(self):
        post = self.create_found(handover=Handover.KEPT)
        self.anonymous()
        first = self.client.get(f"/api/posts/{post['id']}/").data
        second = self.client.get(f"/api/posts/{post['id']}/").data
        self.assertEqual((first["latitude"], first["longitude"]), (second["latitude"], second["longitude"]))

    def test_left_there_location_is_exact(self):
        post = self.create_found(handover=Handover.LEFT_THERE)
        self.anonymous()
        data = self.client.get(f"/api/posts/{post['id']}/").data
        self.assertFalse(data["location_is_approximate"])
        self.assertAlmostEqual(data["latitude"], BANGALORE[0], places=5)

    def test_approved_claimant_sees_exact_location(self):
        post = self.create_found(handover=Handover.KEPT)
        self.as_user(self.owner)
        claim = self.client.post(f"/api/posts/{post['id']}/claims/", {"answer": "A beach"}).data
        self.as_user(self.finder)
        self.client.post(f"/api/claims/{claim['id']}/decide/", {"decision": "approve", "response": "Gate 2, 5 pm"})
        self.as_user(self.owner)
        data = self.client.get(f"/api/posts/{post['id']}/").data
        self.assertFalse(data["location_is_approximate"])


class FeedTests(ApiTestCase):
    def test_near_me_filters_by_radius_and_sorts_by_distance(self):
        near = self.create_found(handover=Handover.LEFT_THERE, lat=12.9720, lng=77.5950, title="Near")
        mid = self.create_found(handover=Handover.LEFT_THERE, lat=12.9900, lng=77.5946, title="Mid")
        self.create_found(handover=Handover.LEFT_THERE, lat=13.3, lng=77.6, title="Far")  # ~36 km away
        self.anonymous()
        response = self.client.get("/api/posts/", {"lat": BANGALORE[0], "lng": BANGALORE[1], "radius_km": 5})
        ids = [p["id"] for p in response.data["results"]]
        self.assertEqual(ids, [near["id"], mid["id"]])
        self.assertIsNotNone(response.data["results"][0]["distance_m"])

    def test_type_and_category_filters(self):
        self.create_found(handover=Handover.LEFT_THERE)
        self.as_user(self.owner)
        self.client.post("/api/posts/", {
            "post_type": "lost", "title": "Lost keys", "category": "keys", "latitude": 12.97, "longitude": 77.59,
        }, format="multipart")
        self.anonymous()
        lost = self.client.get("/api/posts/", {"type": "lost"}).data["results"]
        self.assertEqual([p["title"] for p in lost], ["Lost keys"])
        keys = self.client.get("/api/posts/", {"category": "keys"}).data["results"]
        self.assertEqual(len(keys), 1)

    def test_map_bbox(self):
        self.create_found(handover=Handover.LEFT_THERE, lat=12.97, lng=77.59)
        self.create_found(handover=Handover.LEFT_THERE, lat=28.61, lng=77.21)  # Delhi
        self.anonymous()
        data = self.client.get("/api/posts/map/", {"bbox": "77.4,12.8,77.8,13.1"}).data
        self.assertEqual(len(data), 1)

    def test_returned_posts_leave_the_feed(self):
        post = self.create_found(handover=Handover.LEFT_THERE)
        self.as_user(self.finder)
        self.client.post(f"/api/posts/{post['id']}/resolve/")
        self.anonymous()
        self.assertEqual(self.client.get("/api/posts/").data["count"], 0)
        self.assertEqual(self.client.get("/api/posts/", {"include_returned": 1}).data["count"], 1)


class ClaimTests(ApiTestCase):
    def test_full_claim_flow(self):
        post = self.create_found(handover=Handover.KEPT)

        self.as_user(self.owner)
        response = self.client.post(f"/api/posts/{post['id']}/claims/", {"answer": "A beach", "message": "Mine!"})
        self.assertEqual(response.status_code, 201)
        claim_id = response.data["id"]
        # One claim per person.
        self.assertEqual(self.client.post(f"/api/posts/{post['id']}/claims/", {"answer": "x"}).status_code, 400)
        # The owner can't decide their own claim.
        self.assertEqual(self.client.post(f"/api/claims/{claim_id}/decide/", {"decision": "approve"}).status_code, 403)

        # A stranger's claim is visible only to them and the finder.
        self.as_user(self.stranger)
        self.client.post(f"/api/posts/{post['id']}/claims/", {"answer": "A dog"})
        self.assertEqual(len(self.client.get(f"/api/posts/{post['id']}/claims/").data), 1)

        self.as_user(self.finder)
        self.assertEqual(len(self.client.get(f"/api/posts/{post['id']}/claims/").data), 2)
        # Approving needs a meetup message.
        self.assertEqual(self.client.post(f"/api/claims/{claim_id}/decide/", {"decision": "approve"}).status_code, 400)
        response = self.client.post(
            f"/api/claims/{claim_id}/decide/", {"decision": "approve", "response": "Gate 2 at 5 pm"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Post.objects.get(pk=post["id"]).status, Post.Status.CLAIMED)

        self.as_user(self.owner)
        mine = self.client.get("/api/me/claims/").data["results"]
        self.assertEqual(mine[0]["status"], Claim.Status.APPROVED)
        self.assertEqual(mine[0]["finder_response"], "Gate 2 at 5 pm")

    def test_cannot_claim_items_not_kept(self):
        post = self.create_found(handover=Handover.POLICE)
        self.as_user(self.owner)
        response = self.client.post(f"/api/posts/{post['id']}/claims/", {"answer": "x"})
        self.assertEqual(response.status_code, 400)

    def test_finder_cannot_claim_own_post(self):
        post = self.create_found(handover=Handover.KEPT)
        self.as_user(self.finder)
        self.assertEqual(self.client.post(f"/api/posts/{post['id']}/claims/", {"answer": "x"}).status_code, 400)


class CommunityTests(ApiTestCase):
    def test_vote_toggles(self):
        post = self.create_found(handover=Handover.LEFT_THERE)
        self.as_user(self.owner)
        self.assertEqual(self.client.post(f"/api/posts/{post['id']}/vote/").data, {"has_voted": True, "score": 1})
        self.assertEqual(self.client.post(f"/api/posts/{post['id']}/vote/").data, {"has_voted": False, "score": 0})

    def test_threaded_comments(self):
        post = self.create_found(handover=Handover.LEFT_THERE)
        self.as_user(self.owner)
        parent = self.client.post(f"/api/posts/{post['id']}/comments/", {"body": "Is it still there?"}).data
        self.as_user(self.finder)
        reply = self.client.post(
            f"/api/posts/{post['id']}/comments/", {"body": "Yes, on the gate.", "parent": parent["id"]}
        ).data
        self.assertEqual(reply["parent"], parent["id"])
        self.assertTrue(reply["is_post_author"])
        self.anonymous()
        self.assertEqual(len(self.client.get(f"/api/posts/{post['id']}/comments/").data), 2)

    def test_three_reports_hide_a_post(self):
        post = self.create_found(handover=Handover.LEFT_THERE)
        for name in ("reporter1", "reporter2", "reporter3"):
            self.as_user(self.register(name))
            self.client.post(f"/api/posts/{post['id']}/report/", {"reason": "scam"})
        self.anonymous()
        self.assertEqual(self.client.get(f"/api/posts/{post['id']}/").status_code, 404)
        # The author still sees it.
        self.as_user(self.finder)
        self.assertEqual(self.client.get(f"/api/posts/{post['id']}/").data["status"], "hidden")

    def test_only_author_can_edit_or_delete(self):
        post = self.create_found(handover=Handover.LEFT_THERE)
        self.as_user(self.stranger)
        self.assertEqual(self.client.patch(f"/api/posts/{post['id']}/", {"title": "Mine now"}).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/posts/{post['id']}/").status_code, 403)
        self.as_user(self.finder)
        self.assertEqual(self.client.patch(f"/api/posts/{post['id']}/", {"title": "Black phone (Samsung)"}).status_code, 200)

    def test_meta(self):
        data = self.client.get("/api/meta/").data
        self.assertEqual(len(data["handover_options"]), 4)
        self.assertTrue(all(option["guidance"] for option in data["handover_options"]))


class HardeningTests(ApiTestCase):
    """Regression tests for problems found in the pre-release audit."""

    def test_map_works_when_zoomed_out(self):
        post = self.create_found(handover=Handover.LEFT_THERE)
        self.anonymous()
        for bbox in ("-100,-60,100,60", "-180,-90,180,90", "-400,-120,500,120", "60,0,100,40"):
            response = self.client.get("/api/posts/map/", {"bbox": bbox})
            self.assertEqual(response.status_code, 200, bbox)
            self.assertEqual([p["id"] for p in response.data], [post["id"]], bbox)

    def test_bad_numbers_are_rejected_not_crashes(self):
        self.anonymous()
        self.assertEqual(self.client.get("/api/posts/map/", {"bbox": "nan,nan,nan,nan"}).status_code, 400)
        self.assertEqual(self.client.get("/api/posts/map/", {"bbox": "1,2,3"}).status_code, 400)
        self.assertEqual(self.client.get("/api/posts/", {"lat": "nan", "lng": "77"}).status_code, 400)
        self.assertEqual(
            self.client.get("/api/posts/", {"lat": 12.9, "lng": 77.5, "radius_km": "nan"}).status_code, 400
        )
        self.assertEqual(
            self.client.get("/api/posts/", {"lat": 12.9, "lng": 77.5, "radius_km": "inf"}).status_code, 400
        )
        self.as_user(self.finder)
        response = self.client.post("/api/posts/", {
            "post_type": "lost", "title": "x item", "category": "other", "latitude": "nan", "longitude": "inf",
        }, format="multipart")
        self.assertEqual(response.status_code, 400)

    def test_stale_token_does_not_block_login_or_public_pages(self):
        self.client.credentials(HTTP_AUTHORIZATION="Token this-token-was-deleted")
        response = self.client.post("/api/auth/login/", {"username": "finder", "password": "a-strong-pass-42"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/api/meta/").status_code, 200)
        response = self.client.post("/api/auth/register/", {
            "username": "newperson", "email": "new@example.com", "password": "a-strong-pass-42",
        })
        self.assertEqual(response.status_code, 201)
        # Private pages still say "log in again", which the app handles.
        self.assertEqual(self.client.get("/api/me/posts/").status_code, 401)

    def test_malformed_login_body(self):
        self.anonymous()
        self.assertEqual(self.client.post("/api/auth/login/", [1, 2], format="json").status_code, 400)
        self.assertEqual(self.client.post("/api/auth/login/", {"username": 5}, format="json").status_code, 400)

    def test_email_cannot_be_changed_to_hijack_a_login(self):
        self.as_user(self.stranger)
        self.client.patch("/api/auth/me/", {"email": "finder@example.com", "display_name": "S"})
        self.assertEqual(User.objects.get(username="stranger").email, "stranger@example.com")
        self.assertEqual(User.objects.get(username="stranger").first_name, "S")

    def test_rejected_claim_cannot_be_withdrawn_and_resent(self):
        post = self.create_found(handover=Handover.KEPT)
        self.as_user(self.stranger)
        claim = self.client.post(f"/api/posts/{post['id']}/claims/", {"answer": "A dog"}).data
        self.as_user(self.finder)
        self.client.post(f"/api/claims/{claim['id']}/decide/", {"decision": "reject"})
        self.as_user(self.stranger)
        self.assertEqual(self.client.post(f"/api/claims/{claim['id']}/withdraw/").status_code, 400)
        self.assertEqual(self.client.post(f"/api/posts/{post['id']}/claims/", {"answer": "A cat"}).status_code, 400)

    def test_future_time_is_clamped(self):
        self.as_user(self.owner)
        response = self.client.post("/api/posts/", {
            "post_type": "lost", "title": "Lost cap", "category": "clothing", "latitude": 12.9,
            "longitude": 77.5, "occurred_at": "2099-01-01T00:00:00Z",
        }, format="multipart")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertLessEqual(Post.objects.get(pk=response.data["id"]).occurred_at, timezone.now())

    def test_photo_file_is_deleted_with_the_post(self):
        post = self.create_found(handover=Handover.LEFT_THERE)
        from django.core.files.storage import default_storage

        name = Post.objects.get(pk=post["id"]).images.first().image.name
        self.assertTrue(default_storage.exists(name))
        self.as_user(self.finder)
        self.assertEqual(self.client.delete(f"/api/posts/{post['id']}/").status_code, 204)
        self.assertFalse(default_storage.exists(name))

    def test_kept_item_exact_point_never_in_lists_or_map(self):
        post = self.create_found(handover=Handover.KEPT)
        self.as_user(self.stranger)
        feed = self.client.get("/api/posts/", {"lat": BANGALORE[0], "lng": BANGALORE[1]}).data["results"]
        on_map = self.client.get("/api/posts/map/", {"bbox": "77,12,78,14"}).data
        for item in (feed[0], on_map[0]):
            self.assertEqual(item["id"], post["id"])
            self.assertTrue(item["location_is_approximate"])
            self.assertGreater(metres_between(BANGALORE, (item["latitude"], item["longitude"])), 50)
            self.assertGreaterEqual(item["distance_m"] if item["distance_m"] is not None else 50, 50)

    def test_double_vote_is_safe(self):
        post = self.create_found(handover=Handover.LEFT_THERE)
        self.as_user(self.owner)
        for expected in (1, 0, 1):
            self.assertEqual(self.client.post(f"/api/posts/{post['id']}/vote/").data["score"], expected)


class EmailVerificationTests(ApiTestCase):
    def sign_up(self, username="newbie"):
        self.anonymous()
        return self.client.post("/api/auth/register/", {
            "username": username, "email": f"{username}@example.com", "password": "a-strong-pass-42",
        })

    def test_sign_up_gives_no_token_until_email_confirmed(self):
        response = self.sign_up()
        self.assertEqual(response.status_code, 201)
        self.assertNotIn("token", response.data)
        self.assertEqual(response.data["email_hint"], "n***@example.com")
        # The code is not in the response, only in the email.
        code = latest_code("newbie@example.com")
        self.assertNotIn(code, json.dumps(response.data))

        login = self.client.post("/api/auth/login/", {"username": "newbie", "password": "a-strong-pass-42"})
        self.assertEqual(login.status_code, 403)
        self.assertEqual(login.data["code"], "email_unverified")

        ok = self.client.post("/api/auth/verify-email/", {"username": "newbie", "code": code})
        self.assertEqual(ok.status_code, 200)
        self.assertIn("token", ok.data)
        login = self.client.post("/api/auth/login/", {"username": "newbie", "password": "a-strong-pass-42"})
        self.assertEqual(login.status_code, 200)

    def test_wrong_codes_run_out(self):
        self.sign_up()
        code = latest_code("newbie@example.com")
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            response = self.client.post("/api/auth/verify-email/", {"username": "newbie", "code": wrong})
            self.assertEqual(response.status_code, 400)
        # Even the right code no longer works; a new one is needed.
        response = self.client.post("/api/auth/verify-email/", {"username": "newbie", "code": code})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Too many", response.data["detail"])

    def test_expired_code(self):
        from accounts.models import EmailVerification
        self.sign_up()
        code = latest_code("newbie@example.com")
        EmailVerification.objects.filter(user__username="newbie").update(
            code_expires_at=timezone.now() - timezone.timedelta(seconds=1)
        )
        response = self.client.post("/api/auth/verify-email/", {"username": "newbie", "code": code})
        self.assertEqual(response.status_code, 400)
        self.assertIn("expired", response.data["detail"])

    def test_resend_has_a_cooldown_and_replaces_the_code(self):
        from accounts.models import EmailVerification
        self.sign_up()
        first = latest_code("newbie@example.com")
        self.assertEqual(self.client.post("/api/auth/resend-code/", {"username": "newbie"}).status_code, 429)
        EmailVerification.objects.filter(user__username="newbie").update(
            last_sent_at=timezone.now() - timezone.timedelta(minutes=2)
        )
        self.assertEqual(self.client.post("/api/auth/resend-code/", {"username": "newbie"}).status_code, 200)
        second = latest_code("newbie@example.com")
        if first != second:
            bad = self.client.post("/api/auth/verify-email/", {"username": "newbie", "code": first})
            self.assertEqual(bad.status_code, 400)
        good = self.client.post("/api/auth/verify-email/", {"username": "newbie", "code": second})
        self.assertEqual(good.status_code, 200)

    def test_resend_does_not_reveal_who_has_an_account(self):
        before = len(mail.outbox)
        response = self.client.post("/api/auth/resend-code/", {"username": "nobody-here"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), before)
        # Already-verified accounts get the same answer and no email.
        response = self.client.post("/api/auth/resend-code/", {"username": "finder"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), before)

    def test_wrong_password_never_sends_a_code(self):
        self.sign_up()
        before = len(mail.outbox)
        response = self.client.post("/api/auth/login/", {"username": "newbie", "password": "wrong-password"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(mail.outbox), before)

    def test_abandoned_sign_up_frees_its_username_after_a_day(self):
        from accounts.models import EmailVerification
        self.sign_up()
        self.assertEqual(self.sign_up().status_code, 400)  # taken while fresh
        EmailVerification.objects.filter(user__username="newbie").update(
            created_at=timezone.now() - timezone.timedelta(hours=25)
        )
        self.assertEqual(self.sign_up().status_code, 201)

    def test_admin_made_accounts_need_no_code(self):
        User.objects.create_user("teacher", "teacher@example.com", "a-strong-pass-42")
        response = self.client.post("/api/auth/login/", {"username": "teacher", "password": "a-strong-pass-42"})
        self.assertEqual(response.status_code, 200)

    def test_email_failure_does_not_crash_sign_up(self):
        from unittest import mock
        with mock.patch("accounts.verification.send_mail", side_effect=OSError("SMTP down")):
            response = self.sign_up()
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data["email_failed"])
        # Once email works again, a new code can be requested.
        response = self.client.post("/api/auth/resend-code/", {"username": "newbie"})
        self.assertEqual(response.status_code, 200)


class RevokeClaimTests(ApiTestCase):
    def approved_claim(self):
        post = self.create_found(handover=Handover.KEPT)
        self.as_user(self.owner)
        claim = self.client.post(f"/api/posts/{post['id']}/claims/", {"answer": "A beach"}).data
        self.as_user(self.stranger)
        other = self.client.post(f"/api/posts/{post['id']}/claims/", {"answer": "A sunset"}).data
        self.as_user(self.finder)
        self.client.post(f"/api/claims/{claim['id']}/decide/", {"decision": "approve", "response": "Gate 2"})
        return post, claim, other

    def test_finder_can_cancel_an_approval_and_approve_someone_else(self):
        post, claim, other = self.approved_claim()
        self.as_user(self.finder)
        response = self.client.post(f"/api/claims/{claim['id']}/revoke/", {"response": "Wrong person, sorry"})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], "revoked")
        self.assertEqual(Post.objects.get(pk=post["id"]).status, Post.Status.OPEN)

        # The first claimant loses the exact location and sees why.
        self.as_user(self.owner)
        detail = self.client.get(f"/api/posts/{post['id']}/").data
        self.assertTrue(detail["location_is_approximate"])
        self.assertEqual(detail["my_claim"]["status"], "revoked")
        self.assertEqual(detail["my_claim"]["finder_response"], "Wrong person, sorry")
        # ...and can't simply claim again.
        self.assertEqual(self.client.post(f"/api/posts/{post['id']}/claims/", {"answer": "x"}).status_code, 400)

        self.as_user(self.finder)
        response = self.client.post(f"/api/claims/{other['id']}/decide/", {"decision": "approve", "response": "Gate 3"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Post.objects.get(pk=post["id"]).status, Post.Status.CLAIMED)

    def test_only_the_finder_and_only_approved_claims(self):
        post, claim, other = self.approved_claim()
        self.as_user(self.owner)
        self.assertEqual(self.client.post(f"/api/claims/{claim['id']}/revoke/").status_code, 403)
        self.as_user(self.finder)
        self.assertEqual(self.client.post(f"/api/claims/{other['id']}/revoke/").status_code, 400)  # pending

    def test_cannot_cancel_after_the_item_is_returned(self):
        post, claim, other = self.approved_claim()
        self.as_user(self.finder)
        self.client.post(f"/api/posts/{post['id']}/resolve/")
        self.assertEqual(self.client.post(f"/api/claims/{claim['id']}/revoke/").status_code, 400)


class HttpsProxyTests(ApiTestCase):
    def test_photo_links_use_https_behind_a_tunnel(self):
        from django.conf import settings

        if settings.S3_BUCKET:
            self.skipTest("photos are served by the storage service, not this server")
        post = self.create_found(handover=Handover.LEFT_THERE)
        self.anonymous()
        data = self.client.get(
            f"/api/posts/{post['id']}/", HTTP_X_FORWARDED_PROTO="https", HTTP_HOST="demo.trycloudflare.com"
        ).data
        self.assertTrue(data["images"][0]["url"].startswith("https://demo.trycloudflare.com/media/"))


class HostingTests(ApiTestCase):
    """Pieces used by the hosted setup (Render + Supabase)."""

    def test_health_check_answers_without_auth(self):
        res = self.client.get("/api/health/", HTTP_AUTHORIZATION="Token stale-token")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"status": "ok"})

    def test_health_check_reports_database_failure(self):
        from unittest import mock

        with mock.patch("django.db.backends.utils.CursorWrapper.execute", side_effect=Exception("down")):
            res = self.client.get("/api/health/")
        self.assertEqual(res.status_code, 503)

    def test_prepare_server_creates_and_updates_admin(self):
        from unittest import mock

        from django.core.management import call_command

        env = {
            "DJANGO_SUPERUSER_USERNAME": "boss",
            "DJANGO_SUPERUSER_PASSWORD": "first-pass-123",
            "DJANGO_SUPERUSER_EMAIL": "boss@example.com",
        }
        with mock.patch.dict(os.environ, env):
            call_command("prepare_server", stdout=io.StringIO())
            call_command("prepare_server", stdout=io.StringIO())  # safe to repeat
        User = get_user_model()
        boss = User.objects.get(username="boss")
        self.assertTrue(boss.is_superuser and boss.is_staff)
        self.assertTrue(boss.check_password("first-pass-123"))
        old_hash = boss.password

        with mock.patch.dict(os.environ, {**env, "DJANGO_SUPERUSER_PASSWORD": "second-pass-456"}):
            call_command("prepare_server", stdout=io.StringIO())
        boss.refresh_from_db()
        self.assertTrue(boss.check_password("second-pass-456"))
        self.assertNotEqual(boss.password, old_hash)
        # The admin can log in to the app without an email code.
        res = self.client.post("/api/auth/login/", {"username": "boss", "password": "second-pass-456"})
        self.assertEqual(res.status_code, 200)

    def test_prepare_server_does_nothing_without_settings(self):
        from unittest import mock

        from django.core.management import call_command

        clean = {k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_SUPERUSER_", "SEED_DEMO"))}
        before = get_user_model().objects.count()
        with mock.patch.dict(os.environ, clean, clear=True):
            call_command("prepare_server", stdout=io.StringIO())
        self.assertEqual(get_user_model().objects.count(), before)

    def test_prepare_server_seeds_demo_once(self):
        from unittest import mock

        from django.core.management import call_command

        with mock.patch.dict(os.environ, {"SEED_DEMO": "true"}):
            call_command("prepare_server", stdout=io.StringIO())
            count = Post.objects.count()
            call_command("prepare_server", stdout=io.StringIO())
        self.assertGreater(count, 0)
        self.assertEqual(Post.objects.count(), count)

    def test_brevo_backend_sends_code_over_https(self):
        from unittest import mock

        from django.test import override_settings

        captured = {}

        class FakeResponse:
            status = 201

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["body"] = json.loads(request.data)
            return FakeResponse()

        with override_settings(
            EMAIL_BACKEND="accounts.email_backends.BrevoEmailBackend",
            BREVO_API_KEY="xkeysib-test",
            DEFAULT_FROM_EMAIL="Findit <sender@example.com>",
        ), mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = self.client.post(
                "/api/auth/register/",
                {"username": "newbie", "email": "newbie@example.com", "password": "a-good-pass-987"},
            )
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(captured["url"], "https://api.brevo.com/v3/smtp/email")
        self.assertEqual(captured["headers"].get("Api-key"), "xkeysib-test")
        body = captured["body"]
        self.assertEqual(body["sender"], {"email": "sender@example.com", "name": "Findit"})
        self.assertEqual(body["to"], [{"email": "newbie@example.com"}])
        self.assertRegex(body["subject"], r"\d{6}")

    def test_brevo_failure_is_reported_not_crashed(self):
        import urllib.error
        from unittest import mock

        from django.test import override_settings

        error = urllib.error.HTTPError(
            "https://api.brevo.com/v3/smtp/email", 401, "Unauthorized", {}, io.BytesIO(b'{"message":"bad key"}')
        )
        with override_settings(
            EMAIL_BACKEND="accounts.email_backends.BrevoEmailBackend", BREVO_API_KEY="wrong"
        ), mock.patch("urllib.request.urlopen", side_effect=error):
            res = self.client.post(
                "/api/auth/register/",
                {"username": "unlucky", "email": "unlucky@example.com", "password": "a-good-pass-987"},
            )
        # The account is kept and the app is told to offer "Send a new code".
        self.assertEqual(res.status_code, 201, res.content)
        self.assertTrue(res.json().get("email_failed"), res.content)


def solid_photo(colour, background="#9a9a9a", name="item.jpg"):
    """A photo of a plain coloured 'item' in the middle of a plain background."""
    img = Image.new("RGB", (800, 600), background)
    img.paste(Image.new("RGB", (320, 300), colour), (240, 150))
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


def scene_photo(item="#c81e1e", floor="#8c7a64", crop=None, brightness=1.0, tint=(1.0, 1.0, 1.0), name="scene.jpg"):
    """A rough 'real' photo: a shaded item with a strap on a speckled floor,
    optionally re-shot (cropped, darker or brighter, under tinted light)."""
    from PIL import ImageDraw, ImageEnhance
    import random as _random

    rnd = _random.Random(7)
    img = Image.new("RGB", (900, 700), floor)
    draw = ImageDraw.Draw(img)
    for _ in range(1500):  # floor texture
        x, y = rnd.randrange(900), rnd.randrange(700)
        shade = rnd.randrange(-25, 25)
        base = Image.new("RGB", (1, 1), floor).getpixel((0, 0))
        draw.point((x, y), fill=tuple(max(0, min(255, c + shade)) for c in base))
    draw.rounded_rectangle((280, 180, 620, 560), radius=40, fill=item)
    draw.rounded_rectangle((300, 200, 600, 300), radius=20, fill=tuple(max(0, c - 40) for c in Image.new("RGB", (1, 1), item).getpixel((0, 0))))
    draw.arc((330, 60, 570, 300), 180, 360, fill="#222222", width=18)
    if crop:
        img = img.crop(crop)
    img = ImageEnhance.Brightness(img).enhance(brightness)
    img = Image.merge("RGB", [band.point(lambda v, k=k: min(255, int(v * k))) for band, k in zip(img.split(), tint)])
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=80)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


def offset(lat, lng, north_m=0.0, east_m=0.0):
    return lat + north_m / 111_320, lng + east_m / (111_320 * math.cos(math.radians(lat)))


class MatchingHelpers(ApiTestCase):
    """Shared set-up for the matching tests (no tests of its own)."""

    def create_lost(self, who=None, title="Black leather wallet", lat=BANGALORE[0], lng=BANGALORE[1], **extra):
        self.as_user(who or self.owner)
        data = {"post_type": "lost", "title": title, "category": "wallet",
                "description": "Has my college ID inside", "latitude": lat, "longitude": lng}
        data.update(extra)
        response = self.client.post("/api/posts/", data, format="multipart")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def found_wallet(self, title="Black wallet with college ID", north_m=300, **extra):
        lat, lng = offset(*BANGALORE, north_m=north_m)
        extra.setdefault("category", "wallet")
        return self.create_found(handover=Handover.DESK, lat=lat, lng=lng, title=title, **extra)

    def notifications(self, who):
        self.as_user(who)
        response = self.client.get("/api/me/notifications/")
        self.assertEqual(response.status_code, 200)
        return response.data["results"]


class MatchingTests(MatchingHelpers):
    def test_found_near_a_lost_item_notifies_both_people(self):
        lost = self.create_lost()
        found = self.found_wallet()
        notes = self.notifications(self.owner)
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["post"]["id"], found["id"])
        self.assertEqual(notes[0]["about_post_id"], lost["id"])
        self.assertIn("looks similar to your lost item", notes[0]["title"])
        self.assertEqual(notes[0]["distance_m"], 300)
        self.assertFalse(notes[0]["read"])
        finder_notes = self.notifications(self.finder)
        self.assertEqual([n["post"]["id"] for n in finder_notes], [lost["id"]])

    def test_lost_posted_after_the_found_item_is_matched_too(self):
        found = self.found_wallet()
        self.create_lost()
        self.assertEqual([n["post"]["id"] for n in self.notifications(self.owner)], [found["id"]])

    def test_far_away_found_item_is_not_suggested(self):
        self.create_lost()
        self.found_wallet(north_m=5000)  # same wallet, 5 km away
        self.assertEqual(self.notifications(self.owner), [])

    def test_different_category_is_not_suggested(self):
        self.create_lost()
        self.found_wallet(title="Black phone", category="electronics")
        self.assertEqual(self.notifications(self.owner), [])

    def test_nothing_in_common_but_the_category_is_not_suggested(self):
        self.create_lost(title="Brown purse", description="")
        self.found_wallet(title="Card holder", description="")
        self.assertEqual(self.notifications(self.owner), [])

    def test_found_before_it_was_lost_is_not_suggested(self):
        week_ago = (timezone.now() - timezone.timedelta(days=7)).isoformat()
        self.found_wallet(occurred_at=week_ago)
        self.create_lost()
        self.assertEqual(self.notifications(self.owner), [])

    def test_different_colours_are_not_suggested(self):
        self.create_lost(title="Black wallet", description="")
        self.found_wallet(title="Brown wallet", description="")
        self.assertEqual(self.notifications(self.owner), [])

    def test_synonyms_count_as_the_same_word(self):
        self.create_lost(title="Lost my purse", description="")
        self.found_wallet(title="Wallet near the canteen", description="")
        self.assertEqual(len(self.notifications(self.owner)), 1)

    def test_lookalike_photos_match_without_shared_words(self):
        # The owner's photo at home and the finder's on a light floor outside.
        self.create_lost(title="My bag", description="", category="bag", images=[scene_photo()])
        self.found_wallet(title="Something left on a bench", description="", category="bag",
                          images=[scene_photo(floor="#c8c8c8", crop=(60, 40, 860, 680))])
        notes = self.notifications(self.owner)
        self.assertEqual(len(notes), 1)
        self.assertIn("The photos look alike", notes[0]["reasons"])

    def test_different_photos_and_no_words_do_not_match(self):
        self.create_lost(title="My bag", description="", category="bag", images=[scene_photo()])
        self.found_wallet(title="Something left on a bench", description="", category="bag",
                          images=[scene_photo(item="#1e3cc8", floor="#c8c8c8")])
        self.assertEqual(self.notifications(self.owner), [])

    def test_kept_item_is_matched_on_its_approximate_spot_only(self):
        lost = self.create_lost()
        lat, lng = offset(*BANGALORE, north_m=100)
        found = self.create_found(lat=lat, lng=lng, title="Black wallet", category="wallet")
        note = self.notifications(self.owner)[0]
        self.assertEqual(note["post"]["id"], found["id"])
        self.assertTrue(note["post"]["location_is_approximate"])
        post = Post.objects.get(pk=found["id"])
        self.assertNotEqual((note["post"]["latitude"], note["post"]["longitude"]),
                            (round(post.location.y, 6), round(post.location.x, 6)))
        self.assertEqual(note["about_post_id"], lost["id"])

    def test_each_pair_is_notified_once(self):
        lost = self.create_lost()
        self.found_wallet()
        self.as_user(self.owner)
        self.client.patch(f"/api/posts/{lost['id']}/", {"description": "Black leather, college ID"}, format="json")
        self.assertEqual(len(self.notifications(self.owner)), 1)

    def test_unread_count_and_mark_read(self):
        self.create_lost()
        self.found_wallet()
        self.as_user(self.owner)
        self.assertEqual(self.client.get("/api/me/unread/").data["notifications"], 1)
        note = self.notifications(self.owner)[0]
        response = self.client.post("/api/me/notifications/read/", {"ids": [note["id"]]}, format="json")
        self.assertEqual(response.data["marked"], 1)
        self.assertEqual(self.client.get("/api/me/unread/").data["notifications"], 0)
        self.assertTrue(self.notifications(self.owner)[0]["read"])
        # Someone else's id does nothing.
        self.as_user(self.stranger)
        self.assertEqual(self.client.post("/api/me/notifications/read/", {"ids": [note["id"]]}, format="json").data["marked"], 0)

    def test_hidden_posts_drop_out_of_notifications(self):
        self.create_lost()
        found = self.found_wallet()
        Post.objects.filter(pk=found["id"]).update(status=Post.Status.HIDDEN)
        self.assertEqual(self.notifications(self.owner), [])
        self.assertEqual(self.client.get("/api/me/unread/").data["notifications"], 0)

    def test_possible_matches_list_is_for_the_author_only(self):
        lost = self.create_lost()
        found = self.found_wallet()
        self.as_user(self.owner)
        response = self.client.get(f"/api/posts/{lost['id']}/matches/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([r["post"]["id"] for r in response.data["results"]], [found["id"]])
        self.assertGreaterEqual(response.data["results"][0]["score"], 0.5)
        self.as_user(self.stranger)
        self.assertEqual(self.client.get(f"/api/posts/{lost['id']}/matches/").status_code, 403)

    def test_returned_items_are_not_suggested(self):
        found = self.found_wallet()
        self.as_user(self.finder)
        self.client.post(f"/api/posts/{found['id']}/resolve/")
        self.create_lost()
        self.assertEqual(self.notifications(self.owner), [])

    def test_match_email_goes_to_the_owner_of_the_lost_item(self):
        from .matching import send_match_emails
        from .models import Notification

        self.create_lost()
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=False):
            self.found_wallet()
        ids = list(Notification.objects.values_list("pk", flat=True))
        send_match_emails(ids)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["owner@example.com"])
        self.assertIn("looks like your lost item", mail.outbox[0].subject)
        send_match_emails(ids)  # never twice
        self.assertEqual(len(mail.outbox), 1)


class ImageSearchTests(ApiTestCase):
    def test_search_by_photo_finds_lookalike_items(self):
        red = self.create_found(handover=Handover.DESK, title="Red bag", category="bag", images=[solid_photo("#c81e1e")])
        blue = self.create_found(handover=Handover.DESK, title="Blue bag", category="bag", images=[solid_photo("#1e3cc8")])
        self.as_user(self.owner)
        response = self.client.post("/api/posts/image-search/", {
            "image": solid_photo("#b4232a", background="#8c643c"),
            "lat": BANGALORE[0], "lng": BANGALORE[1], "radius_km": 5,
        }, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        ids = [r["id"] for r in response.data["results"]]
        self.assertIn(red["id"], ids)
        self.assertNotIn(blue["id"], ids)
        self.assertGreaterEqual(response.data["results"][0]["similarity"], 0.5)

    def test_search_respects_the_area(self):
        self.create_found(handover=Handover.DESK, title="Red bag", category="bag", images=[solid_photo("#c81e1e")])
        self.as_user(self.owner)
        response = self.client.post("/api/posts/image-search/", {
            "image": solid_photo("#c81e1e"), "lat": 28.6, "lng": 77.2, "radius_km": 5,  # Delhi
        }, format="multipart")
        self.assertEqual(response.data["results"], [])

    def test_search_needs_a_readable_photo(self):
        self.as_user(self.owner)
        self.assertEqual(self.client.post("/api/posts/image-search/", {}, format="multipart").status_code, 400)
        bad = SimpleUploadedFile("x.jpg", b"not a photo", content_type="image/jpeg")
        self.assertEqual(self.client.post("/api/posts/image-search/", {"image": bad}, format="multipart").status_code, 400)

    def test_backfill_fingerprints_old_photos(self):
        from django.core.management import call_command
        from .models import PostImage

        self.create_found(handover=Handover.DESK)
        PostImage.objects.update(fingerprint=None)
        call_command("backfill_matches", stdout=io.StringIO())
        self.assertFalse(PostImage.objects.filter(fingerprint__isnull=True).exists())

    def test_a_reshot_photo_still_finds_the_item(self):
        """Same bag photographed again: closer, in shade, under yellow light."""
        bag = self.create_found(handover=Handover.DESK, title="Red bag", category="bag", images=[scene_photo()])
        other = self.create_found(handover=Handover.DESK, title="Green bottle", category="other",
                                  images=[scene_photo(item="#1e9a3c", floor="#d8d8d8")])
        self.as_user(self.owner)
        for reshot in (scene_photo(crop=(120, 80, 820, 660)), scene_photo(brightness=0.65),
                       scene_photo(tint=(1.12, 1.0, 0.85)), scene_photo(crop=(60, 40, 780, 640), brightness=0.8)):
            response = self.client.post("/api/posts/image-search/", {"image": reshot}, format="multipart")
            self.assertEqual(response.status_code, 200, response.data)
            ids = [r["id"] for r in response.data["results"]]
            self.assertEqual(ids[:1], [bag["id"]])
            self.assertNotIn(other["id"], ids)

    def test_your_own_posts_are_included(self):
        mine = self.create_found(handover=Handover.DESK, title="Red bag", category="bag", images=[scene_photo()])
        self.as_user(self.finder)  # the person who posted it
        response = self.client.post("/api/posts/image-search/", {"image": scene_photo(brightness=0.8)}, format="multipart")
        self.assertIn(mine["id"], [r["id"] for r in response.data["results"]])

    def test_backfill_redoes_old_fingerprints(self):
        from django.core.management import call_command
        from .images import FINGERPRINT_VERSION
        from .models import PostImage

        self.create_found(handover=Handover.DESK)
        PostImage.objects.update(fingerprint={"dhash": "0000000000000000", "hist": [1.0] + [0.0] * 15})
        call_command("backfill_matches", stdout=io.StringIO())
        self.assertTrue(all(p.fingerprint.get("v") == FINGERPRINT_VERSION for p in PostImage.objects.all()))


class MatchingEdgeCaseTests(MatchingHelpers):
    """Edge cases found in the second review."""

    def test_expired_posts_are_not_suggested(self):
        found = self.found_wallet()
        Post.objects.filter(pk=found["id"]).update(expires_at=timezone.now() - timezone.timedelta(days=1))
        self.create_lost()
        self.assertEqual(self.notifications(self.owner), [])

    def test_hidden_lost_post_gets_no_matches(self):
        lost = self.create_lost()
        Post.objects.filter(pk=lost["id"]).update(status=Post.Status.HIDDEN)
        self.found_wallet()
        self.assertEqual(self.notifications(self.owner), [])

    def test_your_own_posts_never_match_each_other(self):
        self.create_lost(who=self.finder)
        self.found_wallet()  # also by self.finder
        self.assertEqual(self.notifications(self.finder), [])

    def test_deleting_a_post_removes_its_notifications(self):
        self.create_lost()
        found = self.found_wallet()
        self.as_user(self.finder)
        self.assertEqual(self.client.delete(f"/api/posts/{found['id']}/").status_code, 204)
        self.assertEqual(self.notifications(self.owner), [])
        self.assertEqual(self.client.get("/api/me/unread/").data["notifications"], 0)

    def test_a_title_with_line_breaks_still_emails(self):
        from .matching import send_match_emails
        from .models import Notification

        self.create_lost()
        with self.captureOnCommitCallbacks(execute=False):
            self.found_wallet(title="Black wallet\nwith college ID")
        mail.outbox.clear()
        send_match_emails(list(Notification.objects.values_list("pk", flat=True)))
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("\n", mail.outbox[0].subject)

    def test_matching_a_post_twice_adds_nothing(self):
        from .matching import notify_matches

        lost = self.create_lost()
        self.found_wallet()
        self.assertEqual(notify_matches(Post.objects.get(pk=lost["id"])), 0)

    def test_matches_list_uses_few_queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        lost = self.create_lost()
        for north in (100, 200, 300, 400, 500):
            self.found_wallet(north_m=north)
        self.as_user(self.owner)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(f"/api/posts/{lost['id']}/matches/")
        self.assertEqual(len(response.data["results"]), 5)
        self.assertLess(len(queries), 20)

    def test_tiny_photos_can_be_fingerprinted(self):
        from .images import fingerprint, similarity

        for size in ((1, 1), (2, 3), (5000, 4)):
            print_ = fingerprint(Image.new("RGB", size, "red"))
            self.assertEqual(len(print_["col"]), 15)
            self.assertEqual(len(print_["item"]), 15)
            self.assertGreater(similarity(print_, print_), 0.9)


class RaceConditionTests(ApiTestCase):
    """The checks found by firing simultaneous requests at the server."""

    def test_duplicate_username_at_the_database_is_a_clear_error(self):
        # Simulates the second of two simultaneous sign-ups reaching the database.
        from unittest import mock

        from django.db import IntegrityError

        self.anonymous()
        with mock.patch("accounts.views.RegisterSerializer.save", side_effect=IntegrityError("duplicate")):
            response = self.client.post("/api/auth/register/", {
                "username": "newperson", "email": "newperson@example.com", "password": "a-strong-pass-42"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("username", response.data)

    def test_sign_up_takes_the_lock(self):
        from unittest import mock

        self.anonymous()
        with mock.patch("web.locks.lock") as lock:
            self.client.post("/api/auth/register/", {
                "username": "lockcheck", "email": "lockcheck@example.com", "password": "a-strong-pass-42"})
        lock.assert_called()

    def test_vote_locks_the_post_and_score_matches_votes(self):
        post = self.create_found()
        for who in (self.owner, self.stranger):
            self.as_user(who)
            self.client.post(f"/api/posts/{post['id']}/vote/")
        self.as_user(self.owner)
        self.client.post(f"/api/posts/{post['id']}/vote/")  # take it back
        self.assertEqual(Post.objects.get(pk=post["id"]).score, 1)
