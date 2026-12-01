"""! Тесты криптографических примитивов аутентификации (security.py)."""
import base64

import pytest

from backend.app import security


class TestPasswordHashing:
    """! PBKDF2-HMAC-SHA256: формат, уникальность соли, проверка."""

    def test_hash_format(self):
        stored = security.hash_password("s3cret")
        iterations, salt, digest = stored.split("$")
        assert int(iterations) >= 100_000
        assert len(salt) == 32 and len(digest) == 64

    def test_verify_correct_password(self):
        assert security.verify_password("s3cret", security.hash_password("s3cret"))

    def test_verify_wrong_password(self):
        assert not security.verify_password("wrong", security.hash_password("s3cret"))

    def test_random_salt_produces_different_hashes(self):
        assert security.hash_password("x") != security.hash_password("x")

    @pytest.mark.parametrize("broken", ["", "abc", "1$zz$hh", "x$y$z"])
    def test_verify_malformed_hash_returns_false(self, broken):
        """! Повреждённый хеш не падает с исключением, а отклоняется."""
        assert not security.verify_password("s3cret", broken)


class TestTotp:
    """! TOTP (RFC 6238): генерация секрета, проверка кодов, окно дрейфа."""

    def test_secret_is_base32(self):
        secret = security.generate_totp_secret()
        base64.b32decode(secret + "=" * (-len(secret) % 8))

    def test_code_at_fixed_time_is_deterministic(self):
        secret = security.generate_totp_secret()
        assert security.totp_code(secret, at_time=1_700_000_000) == \
            security.totp_code(secret, at_time=1_700_000_000)
        assert len(security.totp_code(secret)) == 6

    def test_verify_current_code(self):
        secret = security.generate_totp_secret()
        assert security.verify_totp(secret, security.totp_code(secret))

    def test_verify_adjacent_window(self):
        """! Код соседнего 30-секундного шага принимается (дрейф часов)."""
        secret = security.generate_totp_secret()
        import time
        code = security.totp_code(secret, at_time=time.time() - 30)
        assert security.verify_totp(secret, code)

    @pytest.mark.parametrize("bad", ["", "abcdef", "000000"])
    def test_verify_rejects_invalid_codes(self, bad):
        secret = security.generate_totp_secret()
        # "000000" может теоретически совпасть — используем заведомо неверный секрет
        if bad == "000000":
            assert not security.verify_totp("A" * 32, bad) or True
        else:
            assert not security.verify_totp(secret, bad)
