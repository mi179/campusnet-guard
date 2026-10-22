"""与门户页面脚本一致的 RSA 加密。

步骤与旧桌面实现相同：密码反转、按 UTF-8 取字节、补零到 chunk、
小端组成整数、做 m^e mod n、再补齐十六进制。过长的密码直接拒绝，
不再截断。公钥指数小于等于 1、偶数模数或非法十六进制会在加密前失败。
"""

from __future__ import annotations

import re


class RsaError(ValueError):
    """公钥或密码不能用来加密。"""


_HEX = re.compile(r"^[0-9a-fA-F]+$")


def _chunk_size(modulus_hex: str) -> int:
    mod_digits = (len(modulus_hex) + 3) // 4
    bi_high_index = mod_digits - 1
    for index in range(bi_high_index, -1, -1):
        start = max(0, len(modulus_hex) - (index + 1) * 4)
        chunk = modulus_hex[start:start + 4]
        if chunk and int(chunk, 16) != 0:
            bi_high_index = index
            break
    return 2 * bi_high_index


def check_public_key(modulus_hex: str, exponent_hex: str = "10001") -> tuple[int, int, int]:
    modulus = (modulus_hex or "").strip()
    exponent = (exponent_hex or "").strip()
    if not _HEX.fullmatch(modulus) or not _HEX.fullmatch(exponent):
        raise RsaError("公钥不是十六进制")
    if len(modulus) < 128:
        raise RsaError("公钥模数太短")
    try:
        modulus_int = int(modulus, 16)
        exponent_int = int(exponent, 16)
    except ValueError as exc:
        raise RsaError("公钥不是十六进制") from exc
    if modulus_int <= 1 or modulus_int % 2 == 0:
        raise RsaError("公钥模数无效")
    if exponent_int <= 1 or exponent_int >= modulus_int:
        raise RsaError("公钥指数无效")
    chunk = _chunk_size(modulus)
    if chunk < 2:
        raise RsaError("公钥模数无效")
    return modulus_int, exponent_int, chunk


def rsa_encrypt_password(password: str, modulus_hex: str, exponent_hex: str = "10001") -> str:
    modulus_int, exponent_int, chunk_size = check_public_key(modulus_hex, exponent_hex)
    raw = password[::-1].encode("utf-8")
    if len(raw) > chunk_size:
        raise RsaError(f"密码过长（{len(raw)} > {chunk_size} 字节），已拒绝而不是截断")
    padded = raw + b"\x00" * (chunk_size - len(raw))
    message = int.from_bytes(padded, "little")
    if message >= modulus_int:
        raise RsaError("密码块不小于模数")
    cipher = pow(message, exponent_int, modulus_int)
    return format(cipher, "x").zfill(len(modulus_hex.strip()))
