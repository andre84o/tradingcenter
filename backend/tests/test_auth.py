from app.services.auth import user_matches_identifier


def test_username_matches_user_metadata() -> None:
    user = {
        "email": "owner@example.com",
        "user_metadata": {"username": "andre84o"},
    }

    assert user_matches_identifier(user, "andre84o") is True
    assert user_matches_identifier(user, "ANDRE84O") is True


def test_email_prefix_is_a_username_fallback() -> None:
    user = {
        "email": "andre@example.com",
        "user_metadata": {},
    }

    assert user_matches_identifier(user, "andre") is True


def test_unrelated_username_does_not_match() -> None:
    user = {
        "email": "andre@example.com",
        "user_metadata": {"username": "andre84o"},
    }

    assert user_matches_identifier(user, "someone-else") is False
