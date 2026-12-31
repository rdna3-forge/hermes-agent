"""Resolved-prompt edits that keep the request visible, kept out of the adapter facade.

Replacing an approval or slash-confirm prompt with only the decision ("✅ Approved once by Ana")
erases what was approved, so a shared chat loses its record. The edit keeps the prompt's own
rendering (``Message.text_html`` rebuilds it from the entities, code block included), drops the
"if you don't answer within N minutes" line that no longer applies, and appends the decision.
"""

from __future__ import annotations

import html
import logging
from typing import Any, Optional

from agent.i18n import t
from gateway.platforms.base_exec_approval import approval_expired_text
from gateway.run_turn_runner_approval_settle import answered_text

logger = logging.getLogger(__name__)

_LABEL_KEYS = {"once": "resolved_once", "session": "resolved_session", "always": "resolved_always", "deny": "resolved_deny"}


def tap_outcome(choice: str, count: int, user: str, request_id: Optional[str]) -> tuple[str, str]:
    """``(toast, card text)`` for an approval tap; ``count`` is how many requests it answered. A tap that lost
    to a typed answer shows that answer."""
    if count:
        label = t("platform.telegram.approval." + _LABEL_KEYS.get(choice, "resolved_generic"))
        return label, t("platform.telegram.approval.resolved_by_user", label=label, user=user)
    if answered := answered_text(request_id):
        return answered, answered
    label = t("platform.telegram.approval.expired")
    return label, approval_expired_text("platform.telegram.approval.expired_detail", label=label)


async def edit_keeping_prompt(adapter: Any, query: Any, decision: str) -> None:
    """Append *decision* to the prompt and drop its buttons; the adapter's decision-only edit runs when
    the prompt has no readable body or the appended line pushes it past Telegram's length cap."""
    from telegram.error import BadRequest, NetworkError

    body = getattr(query.message, "text_html", None) if query.message else None
    if isinstance(body, str) and body:
        body = body.replace(adapter._ea_deadline_line(), "")  # same escaping as text_html
        try:
            await query.edit_message_text(text=f"{body}\n\n— {html.escape(decision)}", parse_mode="HTML", reply_markup=None)
            return
        except BadRequest:  # too long / unparsable: the decision-only edit below still clears the buttons
            pass
        except NetworkError as exc:  # network/timeout: the edit may have landed, so keep the prompt as is
            logger.debug("Telegram resolved-prompt edit failed: %s", exc)
            return
    await adapter._edit_md_quiet(query, decision)
