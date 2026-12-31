"""An approval card answered anywhere but on its own buttons shows what was decided, and keeps no live buttons."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from approval import gate
from approval.gateway_wait import _ApprovalEntry
from gateway import run_turn_runner_approval_settle as settle
from gateway.platforms.base import SendResult
from tests.gateway.test_slack_approval_buttons import _make_adapter as slack_adapter
from tests.gateway.test_telegram_approval_buttons import _make_adapter as telegram_adapter
from tests.waiting import async_wait_until

SESSION = "agent:main:chat:dm:1"


@pytest.fixture
def waiting(monkeypatch):
    monkeypatch.setattr(settle, "_CARD_EDIT_RETRY_DELAYS_S", (0.0, 0.0), raising=False)
    entry = _ApprovalEntry({"command": "rm -rf build", "description": "recursive delete", "pattern_key": "k"})
    with gate._lock:
        gate._gateway_queues[SESSION] = [entry]
    yield entry
    with gate._lock:
        gate._gateway_queues.pop(SESSION, None)


def _end(entry, result, reason):
    """What ``_await_gateway_decision`` does when the wait is over."""
    entry.result, entry.cancelled = result, result is None
    for observer in entry.observers:
        observer(reason)


async def _card(platform, entry):
    adapter = slack_adapter() if platform == "slack" else telegram_adapter()
    if platform == "slack":
        adapter._team_clients["T1"].chat_postMessage = AsyncMock(return_value={"ts": "1.2", "channel": "C1"})
    else:
        adapter._bot.send_message = AsyncMock(return_value=MagicMock(message_id=42))
    adapter.edit_message = AsyncMock(side_effect=[SendResult(success=False, error="flood"), SendResult(success=True)])
    await adapter.send_exec_approval(chat_id="C1" if platform == "slack" else "12345", command="rm -rf build",
                                     session_key=SESSION, description="recursive delete", request_id=entry.data["request_id"])
    return adapter


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["slack", "telegram"])
@pytest.mark.parametrize("result, reason, shown", [("deny", "answered", "Denied"), ("once", "answered", "Approved once"),
                                                   (None, "interrupted", "not run")])
async def test_a_card_answered_elsewhere_ends_in_the_decided_state(waiting, platform, result, reason, shown):
    adapter = await _card(platform, waiting)

    _end(waiting, result, reason)

    await async_wait_until(lambda: adapter.edit_message.await_count == 2, what="the refused edit tried again")
    _chat, message_id, body = adapter.edit_message.await_args.args
    assert message_id == ("1.2" if platform == "slack" else "42")
    assert shown.lower() in body.lower() and "rm -rf build" in body
    assert adapter.edit_message.await_args.kwargs["finalize"], "a busy chat skips a preview edit"


@pytest.mark.asyncio
async def test_a_tap_that_lost_to_a_typed_answer_shows_that_answer(waiting):
    adapter = await _card("telegram", waiting)
    _end(waiting, "deny", "answered")  # its card edit is still queued on the loop
    query = AsyncMock(data=f"ea:once:{next(iter(adapter._approval_state))}")
    query.message, query.from_user = MagicMock(chat_id=12345, text_html="rm -rf build"), MagicMock(first_name="Ana", id="12345")
    with patch.dict("os.environ", {"TELEGRAM_ALLOWED_USERS": "*"}), \
            patch("approval.gate.resolve_gateway_approval_card", return_value=0):
        await adapter._handle_callback_query(MagicMock(callback_query=query), MagicMock())
    await asyncio.sleep(0)

    said = str(query.edit_message_text.await_args_list) + str(adapter.edit_message.await_args_list)
    assert "Denied" in said and "expired" not in said.lower() and "Approved" not in said
