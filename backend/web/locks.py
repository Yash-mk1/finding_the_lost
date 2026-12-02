"""
Database locks for the few places where two requests at the same moment
would otherwise both pass a check before either saves (PostgreSQL advisory
locks; they are released automatically when the transaction ends).
"""
from django.db import connection

# One number per kind of lock. Any fixed numbers work, as long as they differ.
SIGN_UP = 7_102_001
MATCHING = 7_102_002


def lock(key):
    """Wait for, then hold, lock `key` until the current transaction ends.
    Call inside transaction.atomic()."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])
