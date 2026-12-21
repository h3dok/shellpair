"""
Where the conversations live: Pydantic AI's `ConversationStore` on the session row and the
`ConversationEntry` table. The backend holds the history; a browser only sends its new message.

The store works out what a run added and appends it; this module is only the storage: the record
(`AgentSession.conversation`, replaced under a compare-and-swap on `conversation_revision`) and
the entries, one model message each.
"""

from collections.abc import Sequence

from asgiref.sync import sync_to_async
from django.db import transaction
from pydantic import TypeAdapter
from pydantic_ai.conversation_store import (
    ConversationConflict,
    ConversationRecord,
    ConversationStore,
)
from pydantic_ai.conversation_store import ConversationEntry as Entry
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter

from .models import AgentSession, ConversationEntry

_record = TypeAdapter(ConversationRecord)


def _entry(row: ConversationEntry) -> Entry:
    (message,) = ModelMessagesTypeAdapter.validate_python([row.message])
    return Entry(id=row.id, parent_id=row.parent_id, message=message)


def history(session_id: str) -> list[ModelMessage]:
    """The model messages of a session's conversation, in order (a blocking query)."""
    row = AgentSession.objects.filter(pk=session_id).values_list("conversation", flat=True).first()
    return [e.message for e in _history(session_id, (row or {}).get("head_id"))]


def _history(session_id: str, head_id: str | None, limit: int | None = None) -> list[Entry]:
    rows = {r.id: r for r in ConversationEntry.objects.filter(session_id=session_id)}
    out: list[Entry] = []
    while head_id is not None and (limit is None or len(out) < limit):
        row = rows[head_id]  # KeyError is the LookupError the store expects for a missing entry
        out.append(_entry(row))
        head_id = row.parent_id
    out.reverse()
    return out


class DjangoConversationStore(ConversationStore):
    @sync_to_async
    def read_record(self, conversation_id: str) -> ConversationRecord | None:
        data = (
            AgentSession.objects.filter(pk=conversation_id)
            .values_list("conversation", flat=True)
            .first()
        )
        return _record.validate_python(data) if data else None

    @sync_to_async
    def read_records(
        self, *, scope: str | None = None, limit: int | None = None
    ) -> Sequence[ConversationRecord]:
        rows = AgentSession.objects.exclude(conversation=None).values_list("conversation", flat=True)
        return [_record.validate_python(data) for data in rows[:limit]]

    @sync_to_async
    def write_record(
        self,
        record: ConversationRecord,
        *,
        new_entries: Sequence[Entry] = (),
        expected_revision: str | None,
    ) -> None:
        with transaction.atomic():
            written = AgentSession.objects.filter(
                pk=record.conversation_id, conversation_revision=expected_revision or ""
            ).update(
                conversation=_record.dump_python(record, mode="json"),
                conversation_revision=record.revision,
            )
            if not written:
                raise ConversationConflict(record.conversation_id)
            ConversationEntry.objects.bulk_create(
                ConversationEntry(
                    id=e.id,
                    session_id=record.conversation_id,
                    parent_id=e.parent_id,
                    message=ModelMessagesTypeAdapter.dump_python([e.message], mode="json")[0],
                )
                for e in new_entries
            )

    @sync_to_async
    def delete_record(self, conversation_id: str, *, expected_revision: str) -> None:
        with transaction.atomic():
            cleared = AgentSession.objects.filter(
                pk=conversation_id, conversation_revision=expected_revision
            ).update(conversation=None, conversation_revision="")
            if not cleared:
                raise ConversationConflict(conversation_id)
            ConversationEntry.objects.filter(session_id=conversation_id).delete()

    @sync_to_async
    def read_entry(self, entry_id: str) -> Entry:
        row = ConversationEntry.objects.filter(pk=entry_id).first()
        if row is None:
            raise LookupError(entry_id)
        return _entry(row)

    async def read_history(self, head_id: str | None, *, limit: int | None = None) -> list[Entry]:
        if head_id is None:
            return []
        return await sync_to_async(self._history_from)(head_id, limit)

    @staticmethod
    def _history_from(head_id: str, limit: int | None) -> list[Entry]:
        session_id = (
            ConversationEntry.objects.filter(pk=head_id).values_list("session_id", flat=True).first()
        )
        if session_id is None:
            raise LookupError(head_id)
        return _history(session_id, head_id, limit)


store = DjangoConversationStore()
