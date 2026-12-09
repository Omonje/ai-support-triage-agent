"""The only place that talks to the monday.com API. Column IDs are fixed
for the Support Triage Queue board created for this project (see
DECISIONS.md #4), not meant to be reconfigured per deployment."""

import json as json_module
from dataclasses import dataclass

import requests

from app.errors import GatewayError

API_URL = "https://api.monday.com/v2"

COLUMN_STATUS = "color_mm7tjn17"
COLUMN_INTENT = "color_mm7tfbz2"
COLUMN_URGENCY = "color_mm7t8wpv"
COLUMN_CONFIDENCE = "numeric_mm7tgk70"
COLUMN_GMAIL_MESSAGE_ID = "text_mm7tn406"
COLUMN_GMAIL_DRAFT_ID = "text_mm7tsys9"
COLUMN_KB_ARTICLES_USED = "text_mm7t7ccn"
COLUMN_REASONING = "long_text_mm7trma5"
COLUMN_PROCESSED_AT = "date_mm7tca2s"

_CREATE_ITEM_MUTATION = """
mutation ($boardId: ID!, $itemName: String!, $columnValues: JSON!) {
  create_item(board_id: $boardId, item_name: $itemName, column_values: $columnValues) {
    id
  }
}
"""

_UPDATE_STATUS_MUTATION = """
mutation ($boardId: ID!, $itemId: ID!, $columnValues: JSON!) {
  change_multiple_column_values(board_id: $boardId, item_id: $itemId, column_values: $columnValues) {
    id
  }
}
"""

_LIST_ITEMS_QUERY = (
    """
query ($boardId: ID!) {
  boards(ids: [$boardId]) {
    items_page(limit: 100) {
      items {
        id
        column_values(ids: ["%s", "%s"]) {
          id
          text
        }
      }
    }
  }
}
"""
    % (COLUMN_STATUS, COLUMN_GMAIL_DRAFT_ID)
)


_FIND_BY_MESSAGE_ID_QUERY = (
    """
query ($boardId: ID!, $messageId: String!) {
  items_page_by_column_values(
    board_id: $boardId, limit: 1,
    columns: [{column_id: "%s", column_values: [$messageId]}]
  ) {
    items {
      id
    }
  }
}
"""
    % COLUMN_GMAIL_MESSAGE_ID
)


@dataclass(frozen=True)
class TriageRecord:
    gmail_message_id: str
    item_name: str
    status: str
    intent: str
    urgency: str
    confidence: float
    kb_articles_used: str
    reasoning: str
    processed_at: str  # ISO date, "YYYY-MM-DD"
    gmail_draft_id: str = ""


class MondayGateway:
    def __init__(self, api_token: str, board_id: str, http_post=requests.post):
        self._api_token = api_token
        self._board_id = board_id
        self._http_post = http_post

    def create_item(self, record: TriageRecord) -> str:
        column_values = {
            COLUMN_STATUS: {"label": record.status},
            COLUMN_INTENT: {"label": record.intent},
            COLUMN_URGENCY: {"label": record.urgency},
            COLUMN_CONFIDENCE: record.confidence,
            COLUMN_GMAIL_MESSAGE_ID: record.gmail_message_id,
            COLUMN_GMAIL_DRAFT_ID: record.gmail_draft_id,
            COLUMN_KB_ARTICLES_USED: record.kb_articles_used,
            COLUMN_REASONING: record.reasoning,
            COLUMN_PROCESSED_AT: {"date": record.processed_at},
        }

        variables = {
            "boardId": self._board_id,
            "itemName": record.item_name,
            "columnValues": json_module.dumps(column_values),
        }

        data = self._execute(_CREATE_ITEM_MUTATION, variables)
        return data["create_item"]["id"]

    def find_item_id(self, gmail_message_id: str) -> str | None:
        """The board item already written for this Gmail message, if any."""
        variables = {"boardId": self._board_id, "messageId": gmail_message_id}
        data = self._execute(_FIND_BY_MESSAGE_ID_QUERY, variables)
        items = data["items_page_by_column_values"]["items"]
        return items[0]["id"] if items else None

    def update_item_status(self, item_id: str, status: str, gmail_draft_id: str | None = None) -> None:
        column_values = {COLUMN_STATUS: {"label": status}}
        if gmail_draft_id is not None:
            column_values[COLUMN_GMAIL_DRAFT_ID] = gmail_draft_id

        variables = {
            "boardId": self._board_id,
            "itemId": item_id,
            "columnValues": json_module.dumps(column_values),
        }

        self._execute(_UPDATE_STATUS_MUTATION, variables)

    def list_items_with_status(self, status: str) -> list[dict]:
        """Fetches every item and filters client-side on the status
        column's text. monday's own query_params status filter needs the
        column's internal numeric index, not the label text, so filtering
        server-side silently returned nothing even for matching items
        (caught 2026-10-08, see LOG.md)."""
        variables = {"boardId": self._board_id}
        data = self._execute(_LIST_ITEMS_QUERY, variables)

        boards = data.get("boards") or []
        if not boards:
            return []

        items = boards[0]["items_page"]["items"]
        result = []
        for item in items:
            by_column_id = {
                cv["id"]: cv.get("text") for cv in (item.get("column_values") or [])
            }
            if by_column_id.get(COLUMN_STATUS) != status:
                continue
            result.append(
                {
                    "item_id": item["id"],
                    "gmail_draft_id": by_column_id.get(COLUMN_GMAIL_DRAFT_ID) or "",
                }
            )
        return result

    def _execute(self, query: str, variables: dict) -> dict:
        try:
            response = self._http_post(
                API_URL,
                headers={"Authorization": self._api_token, "Content-Type": "application/json"},
                json={"query": query, "variables": variables},
            )
        except Exception as exc:
            raise GatewayError("monday", f"API call failed: {exc}") from exc

        payload = response.json()
        if "errors" in payload:
            raise GatewayError("monday", f"API returned errors: {payload['errors']}")

        return payload["data"]
