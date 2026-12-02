"""Mã nguồn được xáo bằng HMAC, không chứa vai hay tên ca (10.S2)."""

import hashlib
import hmac

from evidentia.canon import canonical


class SeededIds:
    def __init__(self, seed: int):
        if type(seed) is not int or seed < 0:
            raise ValueError("seed must be a non-negative integer")
        self._key = hashlib.sha256(canonical({"seed": seed, "ids_version": 1})).digest()

    def ref(self, domain: str, *coordinates: str | int) -> str:
        if not isinstance(domain, str) or not domain:
            raise ValueError("domain must be a non-empty string")
        if any(type(value) not in (str, int) for value in coordinates):
            raise TypeError("coordinates must be strings or integers")
        message = canonical([domain, list(coordinates)])
        return "id:" + hmac.new(self._key, message, hashlib.sha256).hexdigest()
