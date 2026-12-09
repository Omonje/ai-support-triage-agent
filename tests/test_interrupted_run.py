"""A run can stop partway: after the Gmail draft is created, or after the
monday.com item is written, but before the message is marked processed.
The next run must finish the job without creating either one twice."""

from app.gateways.claude_gateway import RawClassification
from app.service.pipeline import process_new_messages
from tests.test_pipeline import _KB_ARTICLES, _FakeClaudeGateway, _message


class _Gmail:
    """Remembers drafts and the processed label between runs."""

    escalation_label = "Needs-Human"

    def __init__(self, fail_mark_processed_once=False):
        self.drafts = {}  # source message id -> draft id
        self.drafts_created = 0
        self.processed = set()
        self._fail_mark = fail_mark_processed_once

    def list_new_message_ids(self):
        return [] if "m1" in self.processed else ["m1"]

    def get_message(self, message_id):
        return _message(message_id)

    def apply_label(self, message_id, label_name):
        pass

    def find_draft_id(self, thread_id, source_message_id):
        return self.drafts.get(source_message_id)

    def create_draft(self, thread_id, to, subject, body_text, source_message_id):
        self.drafts_created += 1
        draft_id = f"draft_{self.drafts_created}"
        self.drafts[source_message_id] = draft_id
        return draft_id

    def mark_processed(self, message_id):
        if self._fail_mark:
            self._fail_mark = False
            raise RuntimeError("stopped before marking processed")
        self.processed.add(message_id)


class _Monday:
    def __init__(self, fail_create_once=False):
        self.records = []
        self._fail_create = fail_create_once

    def find_item_id(self, gmail_message_id):
        for record in self.records:
            if record.gmail_message_id == gmail_message_id:
                return "item_1"
        return None

    def create_item(self, record):
        if self._fail_create:
            self._fail_create = False
            raise RuntimeError("monday.com is down")
        self.records.append(record)
        return "item_1"


def _run(gmail, monday, intent="order_status"):
    llm = _FakeClaudeGateway(
        RawClassification(intent=intent, urgency="low", confidence=0.9, reasoning="ok")
    )
    return process_new_messages(
        gmail_gateway=gmail,
        llm_gateway=llm,
        monday_gateway=monday,
        kb_articles=_KB_ARTICLES,
        confidence_threshold=0.6,
    )


def test_stop_after_draft_then_retry_reuses_the_draft():
    gmail, monday = _Gmail(), _Monday(fail_create_once=True)

    _, first_failures = _run(gmail, monday)
    _, second_failures = _run(gmail, monday)

    assert len(first_failures) == 1
    assert second_failures == []
    assert gmail.drafts_created == 1
    assert len(monday.records) == 1
    assert monday.records[0].gmail_draft_id == "draft_1"
    assert gmail.processed == {"m1"}


def test_stop_after_board_item_then_retry_only_marks_processed():
    gmail, monday = _Gmail(fail_mark_processed_once=True), _Monday()

    _run(gmail, monday)
    _, second_failures = _run(gmail, monday)

    assert second_failures == []
    assert gmail.drafts_created == 1
    assert len(monday.records) == 1
    assert gmail.processed == {"m1"}


def test_stop_after_escalated_item_then_retry_does_not_duplicate_it():
    gmail, monday = _Gmail(fail_mark_processed_once=True), _Monday()

    _run(gmail, monday, intent="defect_complaint")
    _run(gmail, monday, intent="defect_complaint")

    assert gmail.drafts_created == 0
    assert len(monday.records) == 1
    assert gmail.processed == {"m1"}
