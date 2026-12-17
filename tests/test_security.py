PASSWORD = "StrongPass123!"


def test_production_password_hashing_uses_recommended_argon2_costs(
    production_password_hash,
):
    """Guard the real production hasher against accidental cost reductions."""
    hashed_password = production_password_hash.hash(PASSWORD)

    assert hashed_password.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert production_password_hash.verify(PASSWORD, hashed_password)
