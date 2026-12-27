"""A message on the command topic must never stop the bridge, whatever it contains.

Each case below made `submit` raise, or could plausibly do so. An exception there
propagates to the main loop and ends the process; if the message is retained by the
broker, the next start ends the same way.
"""

from __future__ import annotations

import json

import pytest

from boilerack.core import Reason
from boilerack.core.ack import AckStatus
from support import Harness, message, payload, rid


def _with_literal(literal: bytes) -> bytes:
    raw = payload(rid(1), "mode", 1)
    assert raw.endswith(b'"value": 1}')
    return raw[: -len(b"1}")] + literal + b"}"


@pytest.mark.parametrize(
    "raw,reason",
    [
        pytest.param(
            _with_literal(b"1" * 500), Reason.INVALID_VALUE_NON_FINITE, id="int-over-float"
        ),
        pytest.param(
            _with_literal(b"-" + b"1" * 500), Reason.INVALID_VALUE_NON_FINITE, id="negative"
        ),
        pytest.param(_with_literal(b"1e999"), Reason.INVALID_VALUE_NON_FINITE, id="1e999"),
        pytest.param(_with_literal(b"1" * 5000), Reason.INVALID_PAYLOAD, id="over-4300-digits"),
        pytest.param(b"[" * 200_000, Reason.INVALID_PAYLOAD, id="nested-arrays"),
        pytest.param(b'{"a":' * 100_000, Reason.INVALID_PAYLOAD, id="nested-objects"),
        pytest.param(b"", Reason.INVALID_PAYLOAD, id="empty"),
        pytest.param(b"\xff\xfe", Reason.INVALID_PAYLOAD, id="not-utf8"),
        pytest.param(b"null", Reason.INVALID_PAYLOAD, id="null"),
    ],
)
def test_hostile_payload_is_rejected_and_the_next_command_is_served(
    raw: bytes, reason: Reason
) -> None:
    h = Harness()
    ack = h.core.submit(message(raw))
    assert ack is not None
    assert (ack.status, ack.reason) == (AckStatus.REJECTED, reason)
    assert h.core.queue_depth == 0
    assert not h.vclient.calls

    following = h.core.submit(message(payload(rid(2), "mode", 1)))
    assert following is not None and following.status is AckStatus.ACCEPTED


def test_an_oversized_value_keeps_its_correlation() -> None:
    """The envelope is readable, so the caller gets its own request id back."""
    h = Harness()
    h.core.submit(message(_with_literal(b"1" * 500)))
    published = h.mqtt.publications[-1].publication
    assert json.loads(published.payload)["request_id"] == rid(1)
    assert published.topic.endswith("/mode")


@pytest.mark.parametrize(
    "role",
    ["a\0b", "a\n", "\x81", "\uffff", "x+", "#", "a/" * 220, "é" * 65],
)
def test_a_role_that_cannot_be_a_topic_is_answered_on_the_neutral_one(role: str) -> None:
    """A broker drops the client that publishes on such a topic.

    Reproduced against Mosquitto 2.0.18: the QoS 1 verdict was sent again at each
    reconnection, and the bridge stayed offline for good.
    """
    h = Harness()
    ack = h.core.submit(message(payload(rid(1), role, 1)))
    assert ack is not None and ack.reason is Reason.UNSUPPORTED_ROLE
    assert [p.publication.topic.rsplit("/", 1)[-1] for p in h.mqtt.publications] == ["_unknown"]


@pytest.mark.parametrize("role", ["nope", "a/b", "$x", "with space", "é" * 64])
def test_an_ordinary_unknown_role_keeps_its_own_topic(role: str) -> None:
    h = Harness()
    h.core.submit(message(payload(rid(1), role, 1)))
    assert [p.publication.topic.endswith("/" + role) for p in h.mqtt.publications] == [True]
