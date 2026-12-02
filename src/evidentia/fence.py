"""The fence around text nobody in the institution wrote (part 3, section 7.1).

The fence is not where safety comes from: the agent has no tool with an effect outside, and every
claim is checked. The fence only makes injected instructions less likely to be read as instructions.
"""

from __future__ import annotations

import re

from .canon import hmac_hex

_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def tag_for(session_key: bytes) -> str:
    """A tag name with a suffix that changes every session, so text cannot guess its closing tag."""
    return "data-" + hmac_hex(session_key, b"fence")[:10]


def fence(text: str, *, ref: str, field: str, author: str, session_key: bytes) -> str:
    tag = tag_for(session_key)
    body = _CTRL.sub(" ", text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    body = re.sub(re.escape(tag), "data-x", body, flags=re.IGNORECASE)
    attrs = " ".join(f'{k}="{v.replace(chr(34), "")}"' for k, v in (("ref", ref), ("field", field), ("author", author)))
    return f"<{tag} {attrs}>\n{body}\n</{tag}>"
