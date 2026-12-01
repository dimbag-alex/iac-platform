"""!
@file security.py
@brief Криптографические примитивы аутентификации: хеширование паролей
(PBKDF2-HMAC-SHA256) и одноразовые коды TOTP (RFC 6238) для MFA.

Используются только модули стандартной библиотеки (hashlib, hmac, secrets,
base64) — без внешних зависимостей.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time

#: Параметры PBKDF2 (число итераций согласно актуальным рекомендациям OWASP).
_PBKDF2_ITERATIONS = 200_000
_PBKDF2_ALGO = "sha256"


def hash_password(password: str) -> str:
    """!
    @brief Хеширует пароль в формате «итерации$соль$хеш» (hex).
    Соль случайна при каждом вызове — одинаковые пароли дают разные хеши.
    """
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(_PBKDF2_ALGO, password.encode(), salt, _PBKDF2_ITERATIONS)
    return f"{_PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """! Проверка пароля против сохранённого хеша (constant-time сравнение)."""
    try:
        iterations_s, salt_hex, digest_hex = stored.split("$")
        iterations = int(iterations_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, AttributeError):
        return False
    actual = hashlib.pbkdf2_hmac(_PBKDF2_ALGO, password.encode(), salt, iterations)
    return hmac.compare_digest(actual, expected)


def generate_totp_secret() -> str:
    """! Новый секрет TOTP (base32, 160 бит)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_code(secret: str, at_time: float = None, step: int = 30, digits: int = 6) -> str:
    """!
    @brief Одноразовый код TOTP для момента времени.
    @param secret Секрет base32 (без паддинга допустим).
    @param at_time Время UNIX; по умолчанию — текущее.
    """
    padded = secret.upper() + "=" * (-len(secret) % 8)
    key = base64.b32decode(padded)
    counter = int((time.time() if at_time is None else at_time) // step)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** digits)).zfill(digits)


def verify_totp(secret: str, code: str, window: int = 1) -> bool:
    """! Проверка кода с допуском ±window шагов (дрейф часов клиента)."""
    if not code or not code.isdigit():
        return False
    now = time.time()
    return any(
        hmac.compare_digest(totp_code(secret, at_time=now - 30 * shift), code)
        for shift in range(-window, window + 1)
    )
