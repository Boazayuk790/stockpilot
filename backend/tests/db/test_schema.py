import re

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import Role


def test_role_enum_matches_database_check_constraint(owner_db):
    sql = "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :n"
    with owner_db.connect() as c:
        definition = c.execute(text(sql), {"n": "ck_memberships_role_valid"}).scalar_one()
    assert set(re.findall(r"'(\w+)'::text", definition)) == {r.value for r in Role}


def test_emails_must_be_lowercase(owner_db):
    with pytest.raises(IntegrityError), owner_db.begin() as c:
        c.execute(
            text("INSERT INTO users (email, password_hash) VALUES ('MiXed@Example.com', 'x')")
        )


def test_emails_are_unique(owner_db):
    insert = text("INSERT INTO users (email, password_hash) VALUES ('dup@example.test', 'x')")
    with owner_db.begin() as c:
        c.execute(insert)
    with pytest.raises(IntegrityError), owner_db.begin() as c:
        c.execute(insert)


def test_check_constraint_names_follow_the_naming_convention(owner_db):
    sql = (
        "SELECT conname FROM pg_constraint "
        "WHERE contype = 'c' AND connamespace = 'public'::regnamespace"
    )
    with owner_db.connect() as c:
        names = {r[0] for r in c.execute(text(sql))}
    assert not any("_ck_" in n for n in names)  # no double prefix
    assert names >= {
        "ck_tenants_name_length",
        "ck_users_email_lowercase",
        "ck_memberships_role_valid",
        "ck_audit_logs_outcome_valid",
    }
