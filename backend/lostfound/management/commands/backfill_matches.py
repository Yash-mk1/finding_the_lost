"""
Fingerprint photos uploaded before search-by-photo existed (or re-do
fingerprints made by an older version), then look for
lost <-> found matches among the open posts. Safe to repeat: photos with a current
fingerprint are skipped and each match is only notified once. Runs on every
server start (see prepare_server); no emails are sent for these old matches.
"""
from django.core.management.base import BaseCommand
from django.test.utils import override_settings
from django.utils import timezone

from lostfound.images import fingerprint_file, is_current
from lostfound.matching import safe_notify_matches
from lostfound.models import Post, PostImage


class Command(BaseCommand):
    help = "Fingerprint old photos and notify matches between open posts."

    def handle(self, *args, **options):
        done = failed = 0
        # Photos with no fingerprint, or one made by an older version.
        for image in PostImage.objects.only("pk", "image", "fingerprint").iterator():
            if is_current(image.fingerprint):
                continue
            result = fingerprint_file(image.image)
            if result is None:
                failed += 1
                continue
            PostImage.objects.filter(pk=image.pk).update(fingerprint=result)
            done += 1
        self.stdout.write(f"Photo fingerprints: {done} added, {failed} unreadable.")

        from django.conf import settings

        ftl = {**settings.FTL, "MATCH_EMAILS": False}
        notified = 0
        with override_settings(FTL=ftl):
            open_lost = Post.objects.filter(
                post_type=Post.Type.LOST, status=Post.Status.OPEN, expires_at__gt=timezone.now()
            )
            for post in open_lost.iterator():
                notified += safe_notify_matches(post)
        self.stdout.write(f"Match notifications: {notified} new.")
