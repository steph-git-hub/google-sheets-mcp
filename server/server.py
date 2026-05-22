"""
Google Sheets MCP Server — v2.0.0

A Model Context Protocol server that exposes Google Sheets as 43 MCP tools
covering data, formatting, structure, charts, filters, pivot tables, data
validation, notes, hyperlinks, and CSV export. Uses OAuth installed-app
flow on first run, then caches a refresh token for subsequent calls.

Auth setup:
  1. Create a Desktop OAuth client in Google Cloud Console (see README).
  2. Save the downloaded JSON at:
     ~/.config/google-sheets-mcp/credentials.json
  3. First tool call triggers an OAuth consent flow in the browser.
  4. Refresh token is cached at ~/.config/google-sheets-mcp/token.json.

Environment variables:
  SHEETS_MCP_CONFIG_DIR  Override the config directory
                         (default: ~/.config/google-sheets-mcp)
"""

from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

# Third-party imports — installed via requirements.txt
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from mcp.server.fastmcp import FastMCP


# ---------- Auth -------------------------------------------------------------

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def config_dir() -> Path:
    raw = os.environ.get("SHEETS_MCP_CONFIG_DIR", "~/.config/google-sheets-mcp")
    return Path(os.path.expanduser(raw))


def credentials_path() -> Path:
    return config_dir() / "credentials.json"


def token_path() -> Path:
    return config_dir() / "token.json"


def get_credentials() -> Credentials:
    """Load cached creds; refresh if expired; or run installed-app OAuth flow."""
    config_dir().mkdir(parents=True, exist_ok=True)

    creds: Credentials | None = None
    if token_path().exists():
        creds = Credentials.from_authorized_user_file(str(token_path()), SCOPES)

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token_path().write_text(creds.to_json())
        return creds

    if not credentials_path().exists():
        raise RuntimeError(
            f"Google OAuth client credentials not found at {credentials_path()}. "
            "Download a Desktop OAuth client JSON from Google Cloud Console "
            "and save it to that path. See plugin README."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path()), SCOPES)
    creds = flow.run_local_server(port=0)
    token_path().write_text(creds.to_json())
    return creds


def sheets_service():
    return build("sheets", "v4", credentials=get_credentials(), cache_discovery=False)


def _resolve_sheet_name(spreadsheet_id: str, sheet_id: int) -> str:
    """Look up a tab's title from its numeric sheetId."""
    svc = sheets_service()
    meta = (
        svc.spreadsheets()
        .get(spreadsheetId=spreadsheet_id, fields="sheets.properties")
        .execute()
    )
    for s in meta.get("sheets", []):
        if s.get("properties", {}).get("sheetId") == sheet_id:
            return s["properties"]["title"]
    raise ValueError(f"sheet_id {sheet_id} not found in spreadsheet {spreadsheet_id}")


def _index_to_col_letter(idx: int) -> str:
    """Convert 0-based column index to letter (0->A, 25->Z, 26->AA)."""
    result = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


# ---------- MCP Server -------------------------------------------------------

mcp = FastMCP("google-sheets-mcp")


@mcp.tool()
def read_range(spreadsheet_id: str, range_a1: str) -> dict[str, Any]:
    """Read values from a range in a Google Sheet.

    Args:
        spreadsheet_id: The Sheet ID (from the URL: /spreadsheets/d/<ID>/edit).
        range_a1: A1-notation range, e.g. 'Sheet1!A1:C10' or 'Budget!B2:D12'.

    Returns dict with: range, majorDimension, values (2D array, may be sparse).
    """
    try:
        svc = sheets_service()
        result = (
            svc.spreadsheets()
            .values()
            .get(spreadsheetId=spreadsheet_id, range=range_a1)
            .execute()
        )
        return {
            "range": result.get("range"),
            "majorDimension": result.get("majorDimension"),
            "values": result.get("values", []),
        }
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def update_range(
    spreadsheet_id: str, range_a1: str, values: list[list[Any]]
) -> dict[str, Any]:
    """Write a 2D array of values to a range. Overwrites existing content.

    Args:
        spreadsheet_id: The Sheet ID.
        range_a1: A1-notation top-left of the write area, e.g. 'Sheet1!AQ12'.
                  The values 2D array determines how many cells get filled.
        values: 2D array of cell values. Outer = rows, inner = columns.

    Returns dict with: updatedRange, updatedRows, updatedColumns, updatedCells.
    """
    try:
        svc = sheets_service()
        body = {"values": values}
        result = (
            svc.spreadsheets()
            .values()
            .update(
                spreadsheetId=spreadsheet_id,
                range=range_a1,
                valueInputOption="USER_ENTERED",
                body=body,
            )
            .execute()
        )
        return {
            "updatedRange": result.get("updatedRange"),
            "updatedRows": result.get("updatedRows"),
            "updatedColumns": result.get("updatedColumns"),
            "updatedCells": result.get("updatedCells"),
        }
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def update_cell(spreadsheet_id: str, cell_a1: str, value: Any) -> dict[str, Any]:
    """Write a single value to a single cell. Convenience wrapper around update_range.

    Args:
        spreadsheet_id: The Sheet ID.
        cell_a1: A1-notation single cell, e.g. 'Budget!B2'.
        value: The value to write (string, number, or bool).
    """
    return update_range(spreadsheet_id, cell_a1, [[value]])


@mcp.tool()
def append_rows(
    spreadsheet_id: str, range_a1: str, values: list[list[Any]]
) -> dict[str, Any]:
    """Append rows to the end of a sheet's data region.

    Args:
        spreadsheet_id: The Sheet ID.
        range_a1: A1-notation range that defines the table to append to,
                  e.g. 'Sheet1!A1' or 'Sheet1!A:Z'. Sheets finds the last row.
        values: 2D array of new rows.
    """
    try:
        svc = sheets_service()
        body = {"values": values}
        result = (
            svc.spreadsheets()
            .values()
            .append(
                spreadsheetId=spreadsheet_id,
                range=range_a1,
                valueInputOption="USER_ENTERED",
                insertDataOption="INSERT_ROWS",
                body=body,
            )
            .execute()
        )
        return {
            "tableRange": result.get("tableRange"),
            "updates": result.get("updates", {}),
        }
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def batch_update(
    spreadsheet_id: str, updates: list[dict[str, Any]]
) -> dict[str, Any]:
    """Apply multiple range updates atomically in a single API call.

    Args:
        spreadsheet_id: The Sheet ID.
        updates: List of {range, values} dicts. Each entry is one range write.
                 Example: [{"range": "Sheet1!A1", "values": [["hello"]]},
                           {"range": "Sheet1!B5:C5", "values": [[1, 2]]}]

    Returns dict with: totalUpdatedCells, totalUpdatedRows, responses.
    """
    try:
        svc = sheets_service()
        data = [
            {"range": u["range"], "values": u["values"]} for u in updates
        ]
        body = {"valueInputOption": "USER_ENTERED", "data": data}
        result = (
            svc.spreadsheets()
            .values()
            .batchUpdate(spreadsheetId=spreadsheet_id, body=body)
            .execute()
        )
        return {
            "totalUpdatedCells": result.get("totalUpdatedCells"),
            "totalUpdatedRows": result.get("totalUpdatedRows"),
            "totalUpdatedColumns": result.get("totalUpdatedColumns"),
            "responses": result.get("responses", []),
        }
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def get_sheet_info(spreadsheet_id: str) -> dict[str, Any]:
    """Get metadata about a spreadsheet: title, list of tabs, each tab's dimensions and gid.

    Args:
        spreadsheet_id: The Sheet ID.
    """
    try:
        svc = sheets_service()
        result = (
            svc.spreadsheets()
            .get(spreadsheetId=spreadsheet_id, fields="properties.title,sheets.properties")
            .execute()
        )
        sheets_meta = []
        for s in result.get("sheets", []):
            p = s.get("properties", {})
            grid = p.get("gridProperties", {})
            sheets_meta.append(
                {
                    "title": p.get("title"),
                    "sheetId": p.get("sheetId"),
                    "index": p.get("index"),
                    "rowCount": grid.get("rowCount"),
                    "columnCount": grid.get("columnCount"),
                }
            )
        return {
            "title": result.get("properties", {}).get("title"),
            "sheets": sheets_meta,
        }
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


# ---------- Helpers for batchUpdate tools ------------------------------------


def _col_letter_to_index(col: str) -> int:
    """Convert column letter(s) to 0-based index. A=0, B=1, Z=25, AA=26."""
    result = 0
    for c in col.upper():
        result = result * 26 + (ord(c) - ord("A") + 1)
    return result - 1


def _parse_a1_range(range_str: str) -> dict:
    """Parse 'A1:C10' into GridRange indices (0-based, end-exclusive).

    Strips sheet name prefix if present ('Sheet1!A1:C10' -> 'A1:C10').
    Does NOT include sheetId — caller must add it.
    """
    if "!" in range_str:
        range_str = range_str.split("!", 1)[1]
    match = re.match(r"^([A-Za-z]+)(\d+)(?::([A-Za-z]+)(\d+))?$", range_str)
    if not match:
        raise ValueError(f"Cannot parse A1 range: {range_str}")
    start_col = _col_letter_to_index(match.group(1))
    start_row = int(match.group(2)) - 1
    if match.group(3) and match.group(4):
        end_col = _col_letter_to_index(match.group(3)) + 1  # exclusive
        end_row = int(match.group(4))  # exclusive
    else:
        end_col = start_col + 1
        end_row = start_row + 1
    return {
        "startRowIndex": start_row,
        "endRowIndex": end_row,
        "startColumnIndex": start_col,
        "endColumnIndex": end_col,
    }


def _hex_to_color(hex_str: str) -> dict:
    """Convert '#RRGGBB' or 'RRGGBB' to Sheets Color {red, green, blue} (0-1 floats)."""
    h = hex_str.lstrip("#")
    return {
        "red": int(h[0:2], 16) / 255.0,
        "green": int(h[2:4], 16) / 255.0,
        "blue": int(h[4:6], 16) / 255.0,
    }


def _do_batch_update(spreadsheet_id: str, requests: list[dict]) -> dict:
    """Execute spreadsheets().batchUpdate() with a list of request objects."""
    svc = sheets_service()
    result = (
        svc.spreadsheets()
        .batchUpdate(spreadsheetId=spreadsheet_id, body={"requests": requests})
        .execute()
    )
    return {
        "spreadsheetId": result.get("spreadsheetId"),
        "replies": result.get("replies", []),
    }


# ---------- Formatting tools -------------------------------------------------


@mcp.tool()
def format_ranges(
    spreadsheet_id: str,
    sheet_id: int,
    range_a1: str,
    bold: bool | None = None,
    italic: bool | None = None,
    strikethrough: bool | None = None,
    font_size: int | None = None,
    font_family: str | None = None,
    font_color: str | None = None,
    background_color: str | None = None,
    number_format: str | None = None,
    horizontal_align: str | None = None,
    vertical_align: str | None = None,
    wrap_strategy: str | None = None,
    borders: dict | None = None,
) -> dict[str, Any]:
    """Apply formatting to a cell range. Only supplied options are changed; others are untouched.

    Args:
        spreadsheet_id: The Sheet ID.
        sheet_id: Numeric tab ID (from get_sheet_info 'sheetId' field).
        range_a1: A1-notation range, e.g. 'A1:C10'. Do NOT include sheet name.
        bold: Set text bold.
        italic: Set text italic.
        strikethrough: Set text strikethrough.
        font_size: Font size in points.
        font_family: Font name, e.g. 'Arial', 'Roboto Mono'.
        font_color: Hex color for text, e.g. '#FF0000'.
        background_color: Hex color for cell fill, e.g. '#FFFF00'.
        number_format: Format pattern string, e.g. '0.00%', '$#,##0.00', 'yyyy-mm-dd'.
                       Type is auto-detected from the pattern.
        horizontal_align: 'LEFT', 'CENTER', or 'RIGHT'.
        vertical_align: 'TOP', 'MIDDLE', or 'BOTTOM'.
        wrap_strategy: 'OVERFLOW_CELL', 'CLIP', or 'WRAP'.
        borders: Border config dict. Keys: top, bottom, left, right, innerHorizontal, innerVertical.
                 Each value: {"style": "SOLID", "color": "#000000"}.
                 Styles: SOLID, SOLID_MEDIUM, SOLID_THICK, DASHED, DOTTED, DOUBLE, NONE.
    """
    try:
        grid_range = _parse_a1_range(range_a1)
        grid_range["sheetId"] = sheet_id

        requests: list[dict] = []

        # --- Cell formatting via RepeatCell ---
        cell_format: dict[str, Any] = {}
        fields: list[str] = []

        text_format: dict[str, Any] = {}
        if bold is not None:
            text_format["bold"] = bold
            fields.append("userEnteredFormat.textFormat.bold")
        if italic is not None:
            text_format["italic"] = italic
            fields.append("userEnteredFormat.textFormat.italic")
        if strikethrough is not None:
            text_format["strikethrough"] = strikethrough
            fields.append("userEnteredFormat.textFormat.strikethrough")
        if font_size is not None:
            text_format["fontSize"] = font_size
            fields.append("userEnteredFormat.textFormat.fontSize")
        if font_family is not None:
            text_format["fontFamily"] = font_family
            fields.append("userEnteredFormat.textFormat.fontFamily")
        if font_color is not None:
            text_format["foregroundColorStyle"] = {"rgbColor": _hex_to_color(font_color)}
            fields.append("userEnteredFormat.textFormat.foregroundColorStyle")
        if text_format:
            cell_format["textFormat"] = text_format

        if background_color is not None:
            cell_format["backgroundColorStyle"] = {"rgbColor": _hex_to_color(background_color)}
            fields.append("userEnteredFormat.backgroundColorStyle")

        if number_format is not None:
            pat_lower = number_format.lower()
            if "%" in number_format:
                nf_type = "PERCENT"
            elif any(c in number_format for c in "$"):
                nf_type = "CURRENCY"
            elif any(x in pat_lower for x in ("yyyy", "mm/dd", "dd/", "yy-", "mmm")):
                nf_type = "DATE"
            else:
                nf_type = "NUMBER"
            cell_format["numberFormat"] = {"type": nf_type, "pattern": number_format}
            fields.append("userEnteredFormat.numberFormat")

        if horizontal_align is not None:
            cell_format["horizontalAlignment"] = horizontal_align.upper()
            fields.append("userEnteredFormat.horizontalAlignment")
        if vertical_align is not None:
            cell_format["verticalAlignment"] = vertical_align.upper()
            fields.append("userEnteredFormat.verticalAlignment")
        if wrap_strategy is not None:
            cell_format["wrapStrategy"] = wrap_strategy.upper()
            fields.append("userEnteredFormat.wrapStrategy")

        if cell_format:
            requests.append(
                {
                    "repeatCell": {
                        "range": grid_range,
                        "cell": {"userEnteredFormat": cell_format},
                        "fields": ",".join(fields),
                    }
                }
            )

        # --- Borders via UpdateBorders ---
        if borders:
            border_req: dict[str, Any] = {"range": grid_range}
            for side in ("top", "bottom", "left", "right", "innerHorizontal", "innerVertical"):
                if side in borders:
                    b = borders[side]
                    border_obj: dict[str, Any] = {"style": b.get("style", "SOLID")}
                    if "color" in b:
                        border_obj["colorStyle"] = {"rgbColor": _hex_to_color(b["color"])}
                    border_req[side] = border_obj
            requests.append({"updateBorders": border_req})

        if not requests:
            return {"message": "No formatting options provided."}

        return _do_batch_update(spreadsheet_id, requests)
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def conditional_format(
    spreadsheet_id: str,
    sheet_id: int,
    range_a1: str,
    rule_type: str,
    values: list[str] | None = None,
    min_value: str | None = None,
    mid_value: str | None = None,
    max_value: str | None = None,
    min_color: str = "#FF0000",
    mid_color: str = "#FFFF00",
    max_color: str = "#00FF00",
    bold: bool | None = None,
    italic: bool | None = None,
    text_color: str | None = None,
    background_color: str | None = None,
    custom_formula: str | None = None,
) -> dict[str, Any]:
    """Add a conditional formatting rule to a range.

    Args:
        spreadsheet_id: The Sheet ID.
        sheet_id: Numeric tab ID (from get_sheet_info).
        range_a1: A1-notation range, e.g. 'B2:B100'. No sheet name prefix.
        rule_type: One of:
            'COLOR_SCALE'       - gradient between min/mid/max colors based on cell values.
            'GREATER_THAN'      - format cells > values[0].
            'LESS_THAN'         - format cells < values[0].
            'BETWEEN'           - format cells between values[0] and values[1].
            'TEXT_CONTAINS'     - format cells containing values[0].
            'TEXT_NOT_CONTAINS' - format cells NOT containing values[0].
            'IS_EMPTY'          - format empty cells.
            'IS_NOT_EMPTY'      - format non-empty cells.
            'CUSTOM_FORMULA'    - format cells where custom_formula evaluates true.
        values: Comparison values (used by GREATER_THAN, LESS_THAN, BETWEEN, TEXT_CONTAINS, etc.).
        min_value: For COLOR_SCALE, the min-point value (number string). Omit for auto.
        mid_value: For COLOR_SCALE, the mid-point value. Omit to skip midpoint.
        max_value: For COLOR_SCALE, the max-point value. Omit for auto.
        min_color: Hex color for the low end of a COLOR_SCALE. Default '#FF0000'.
        mid_color: Hex color for the midpoint. Default '#FFFF00'.
        max_color: Hex color for the high end. Default '#00FF00'.
        bold: Bold text when condition is met (boolean rules only).
        italic: Italic text when condition is met (boolean rules only).
        text_color: Hex text color when condition is met (boolean rules only).
        background_color: Hex background color when condition is met (boolean rules only).
        custom_formula: Formula for CUSTOM_FORMULA type, e.g. '=A1>100'. Use relative refs.
    """
    try:
        grid_range = _parse_a1_range(range_a1)
        grid_range["sheetId"] = sheet_id

        rule: dict[str, Any] = {"ranges": [grid_range]}

        if rule_type == "COLOR_SCALE":
            gradient = {}
            # Min point — gradient uses plain Color, not ColorStyle
            min_point: dict[str, Any] = {"color": _hex_to_color(min_color)}
            if min_value is not None:
                min_point["type"] = "NUMBER"
                min_point["value"] = min_value
            else:
                min_point["type"] = "MIN"
            gradient["minpoint"] = min_point
            # Mid point (optional)
            if mid_value is not None:
                mid_point: dict[str, Any] = {"color": _hex_to_color(mid_color)}
                mid_point["type"] = "NUMBER"
                mid_point["value"] = mid_value
                gradient["midpoint"] = mid_point
            # Max point
            max_point: dict[str, Any] = {"color": _hex_to_color(max_color)}
            if max_value is not None:
                max_point["type"] = "NUMBER"
                max_point["value"] = max_value
            else:
                max_point["type"] = "MAX"
            gradient["maxpoint"] = max_point
            rule["gradientRule"] = gradient
        else:
            # Boolean rule
            condition: dict[str, Any] = {}
            cond_values: list[dict] = []

            type_map = {
                "GREATER_THAN": "NUMBER_GREATER",
                "LESS_THAN": "NUMBER_LESS",
                "BETWEEN": "NUMBER_BETWEEN",
                "TEXT_CONTAINS": "TEXT_CONTAINS",
                "TEXT_NOT_CONTAINS": "TEXT_NOT_CONTAINS",
                "IS_EMPTY": "BLANK",
                "IS_NOT_EMPTY": "NOT_BLANK",
                "CUSTOM_FORMULA": "CUSTOM_FORMULA",
            }
            condition["type"] = type_map.get(rule_type, rule_type)

            if rule_type == "CUSTOM_FORMULA" and custom_formula:
                cond_values.append({"userEnteredValue": custom_formula})
            elif values:
                for v in values:
                    cond_values.append({"userEnteredValue": v})

            if cond_values:
                condition["values"] = cond_values

            fmt: dict[str, Any] = {}
            text_fmt: dict[str, Any] = {}
            if bold is not None:
                text_fmt["bold"] = bold
            if italic is not None:
                text_fmt["italic"] = italic
            if text_color is not None:
                text_fmt["foregroundColorStyle"] = {"rgbColor": _hex_to_color(text_color)}
            if text_fmt:
                fmt["textFormat"] = text_fmt
            if background_color is not None:
                fmt["backgroundColorStyle"] = {"rgbColor": _hex_to_color(background_color)}

            # Default: green background if nothing specified
            if not fmt:
                fmt["backgroundColorStyle"] = {"rgbColor": _hex_to_color("#E6F4EA")}

            rule["booleanRule"] = {"condition": condition, "format": fmt}

        request = {"addConditionalFormatRule": {"rule": rule, "index": 0}}
        return _do_batch_update(spreadsheet_id, [request])
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def merge_cells(
    spreadsheet_id: str,
    sheet_id: int,
    range_a1: str,
    merge_type: str = "MERGE_ALL",
    unmerge: bool = False,
) -> dict[str, Any]:
    """Merge or unmerge a range of cells.

    Args:
        spreadsheet_id: The Sheet ID.
        sheet_id: Numeric tab ID (from get_sheet_info).
        range_a1: A1-notation range, e.g. 'A1:C1'. No sheet name prefix.
        merge_type: 'MERGE_ALL' (single block), 'MERGE_COLUMNS' (merge within each column),
                    or 'MERGE_ROWS' (merge within each row). Ignored if unmerge=True.
        unmerge: If True, unmerge the range instead of merging.
    """
    try:
        grid_range = _parse_a1_range(range_a1)
        grid_range["sheetId"] = sheet_id

        if unmerge:
            request = {"unmergeCells": {"range": grid_range}}
        else:
            request = {"mergeCells": {"range": grid_range, "mergeType": merge_type}}

        return _do_batch_update(spreadsheet_id, [request])
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


# ---------- Structure tools --------------------------------------------------


@mcp.tool()
def manage_sheets(
    spreadsheet_id: str,
    action: str,
    title: str | None = None,
    sheet_id: int | None = None,
    new_title: str | None = None,
    index: int | None = None,
) -> dict[str, Any]:
    """Create, delete, rename, or duplicate a tab (sheet) in a spreadsheet.

    Args:
        spreadsheet_id: The Sheet ID.
        action: One of 'create', 'delete', 'rename', 'duplicate'.
        title: Tab name for 'create' action.
        sheet_id: Numeric tab ID for 'delete', 'rename', 'duplicate' (from get_sheet_info).
        new_title: New name for 'rename' or 'duplicate' actions.
        index: Tab position (0-based) for 'create' or 'duplicate'. Omit to append.
    """
    try:
        if action == "create":
            if not title:
                raise ValueError("'title' is required for 'create' action.")
            props: dict[str, Any] = {"title": title}
            if index is not None:
                props["index"] = index
            request = {"addSheet": {"properties": props}}

        elif action == "delete":
            if sheet_id is None:
                raise ValueError("'sheet_id' is required for 'delete' action.")
            request = {"deleteSheet": {"sheetId": sheet_id}}

        elif action == "rename":
            if sheet_id is None or not new_title:
                raise ValueError("'sheet_id' and 'new_title' are required for 'rename'.")
            request = {
                "updateSheetProperties": {
                    "properties": {"sheetId": sheet_id, "title": new_title},
                    "fields": "title",
                }
            }

        elif action == "duplicate":
            if sheet_id is None:
                raise ValueError("'sheet_id' is required for 'duplicate' action.")
            dup: dict[str, Any] = {"sourceSheetId": sheet_id}
            if new_title:
                dup["newSheetName"] = new_title
            if index is not None:
                dup["insertSheetIndex"] = index
            request = {"duplicateSheet": dup}

        else:
            raise ValueError(f"Unknown action: {action}. Use create/delete/rename/duplicate.")

        return _do_batch_update(spreadsheet_id, [request])
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def insert_delete_dimensions(
    spreadsheet_id: str,
    sheet_id: int,
    dimension: str,
    start_index: int,
    end_index: int,
    action: str = "insert",
    inherit_from_before: bool = True,
) -> dict[str, Any]:
    """Insert or delete rows or columns.

    Args:
        spreadsheet_id: The Sheet ID.
        sheet_id: Numeric tab ID (from get_sheet_info).
        dimension: 'ROWS' or 'COLUMNS'.
        start_index: 0-based start index (inclusive). For rows: row 1 = index 0.
        end_index: 0-based end index (exclusive). To insert 3 rows at row 5:
                   start_index=4, end_index=7, dimension='ROWS'.
        action: 'insert' or 'delete'. Default 'insert'.
        inherit_from_before: For insert, copy formatting from the row/column before.
    """
    try:
        dim_range = {
            "sheetId": sheet_id,
            "dimension": dimension.upper(),
            "startIndex": start_index,
            "endIndex": end_index,
        }
        if action == "insert":
            request = {
                "insertDimension": {
                    "range": dim_range,
                    "inheritFromBefore": inherit_from_before,
                }
            }
        elif action == "delete":
            request = {"deleteDimension": {"range": dim_range}}
        else:
            raise ValueError(f"Unknown action: {action}. Use 'insert' or 'delete'.")

        return _do_batch_update(spreadsheet_id, [request])
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def sort_range(
    spreadsheet_id: str,
    sheet_id: int,
    range_a1: str,
    sort_specs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Sort a range by one or more columns.

    Args:
        spreadsheet_id: The Sheet ID.
        sheet_id: Numeric tab ID (from get_sheet_info).
        range_a1: A1-notation range to sort, e.g. 'A2:F100'. No sheet name prefix.
                  Typically exclude the header row.
        sort_specs: List of sort specifications. Each dict has:
            'column_index': 0-based column index within the sheet (A=0, B=1, ...).
            'order': 'ASCENDING' or 'DESCENDING'. Default 'ASCENDING'.
            Example: [{"column_index": 2, "order": "DESCENDING"}]
            For multi-column: [{"column_index": 0}, {"column_index": 2, "order": "DESCENDING"}]
    """
    try:
        grid_range = _parse_a1_range(range_a1)
        grid_range["sheetId"] = sheet_id

        specs = []
        for s in sort_specs:
            spec: dict[str, Any] = {
                "dimensionIndex": s["column_index"],
                "sortOrder": s.get("order", "ASCENDING").upper(),
            }
            specs.append(spec)

        request = {"sortRange": {"range": grid_range, "sortSpecs": specs}}
        return _do_batch_update(spreadsheet_id, [request])
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def auto_resize_columns(
    spreadsheet_id: str,
    sheet_id: int,
    start_column: int = 0,
    end_column: int | None = None,
) -> dict[str, Any]:
    """Auto-fit column widths to their content.

    Args:
        spreadsheet_id: The Sheet ID.
        sheet_id: Numeric tab ID (from get_sheet_info).
        start_column: 0-based start column index (inclusive). Default 0 (column A).
        end_column: 0-based end column index (exclusive). Omit to resize all columns
                    from start_column to the last column with data.
    """
    try:
        dim_range: dict[str, Any] = {
            "sheetId": sheet_id,
            "dimension": "COLUMNS",
            "startIndex": start_column,
        }
        if end_column is not None:
            dim_range["endIndex"] = end_column

        request = {"autoResizeDimensions": {"dimensions": dim_range}}
        return _do_batch_update(spreadsheet_id, [request])
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def set_data_validation(
    spreadsheet_id: str,
    sheet_id: int,
    range_a1: str,
    validation_type: str,
    values: list[str] | None = None,
    custom_formula: str | None = None,
    strict: bool = True,
    input_message: str | None = None,
) -> dict[str, Any]:
    """Add data validation to a range (dropdowns, number constraints, formulas).

    Args:
        spreadsheet_id: The Sheet ID.
        sheet_id: Numeric tab ID (from get_sheet_info).
        range_a1: A1-notation range, e.g. 'C2:C100'. No sheet name prefix.
        validation_type: One of:
            'DROPDOWN'        - restrict to a list of values (pass values list).
            'NUMBER_GREATER'  - value must be > values[0].
            'NUMBER_LESS'     - value must be < values[0].
            'NUMBER_BETWEEN'  - value must be between values[0] and values[1].
            'TEXT_CONTAINS'   - value must contain values[0].
            'IS_NOT_EMPTY'    - cell cannot be empty.
            'CUSTOM_FORMULA'  - must satisfy custom_formula (e.g. '=LEN(C2)<=50').
        values: List of allowed values (for DROPDOWN) or comparison values.
        custom_formula: Formula for CUSTOM_FORMULA type.
        strict: If True (default), reject invalid input. If False, show warning only.
        input_message: Help text shown when the cell is selected.
    """
    try:
        grid_range = _parse_a1_range(range_a1)
        grid_range["sheetId"] = sheet_id

        condition: dict[str, Any] = {}
        cond_values: list[dict] = []

        if validation_type == "DROPDOWN":
            condition["type"] = "ONE_OF_LIST"
            for v in (values or []):
                cond_values.append({"userEnteredValue": v})
        elif validation_type == "CUSTOM_FORMULA":
            condition["type"] = "CUSTOM_FORMULA"
            if custom_formula:
                cond_values.append({"userEnteredValue": custom_formula})
        else:
            condition["type"] = validation_type
            for v in (values or []):
                cond_values.append({"userEnteredValue": v})

        if cond_values:
            condition["values"] = cond_values

        validation_rule: dict[str, Any] = {
            "condition": condition,
            "strict": strict,
        }
        if validation_type == "DROPDOWN":
            validation_rule["showCustomUi"] = True
        if input_message:
            validation_rule["inputMessage"] = input_message

        request = {
            "setDataValidation": {
                "range": grid_range,
                "rule": validation_rule,
            }
        }
        return _do_batch_update(spreadsheet_id, [request])
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def format_text_in_cell(
    spreadsheet_id: str,
    sheet_id: int,
    cell_a1: str,
    formats: list[dict[str, Any]],
) -> dict[str, Any]:
    """Apply inline character-range formatting WITHIN a single cell's text.

    Lets you bold, underline, color, etc. SPECIFIC WORDS OR PHRASES inside a cell —
    not just the whole cell. For example, bold "$391K" within a longer paragraph.

    The cell's existing value is preserved; only its inline text formatting is changed.

    Args:
        spreadsheet_id: The Sheet ID.
        sheet_id: Numeric tab ID (from get_sheet_info 'sheetId' field).
        cell_a1: A1-notation single cell, e.g. 'B7'. NO sheet name prefix.
        formats: List of formatting instructions. Each dict supports:
            - text (required): substring to find and format inside the cell
            - match_all (optional, default False): apply to all occurrences vs first only
            - bold (optional): bool
            - italic (optional): bool
            - underline (optional): bool
            - strikethrough (optional): bool
            - font_size (optional): int (points)
            - font_family (optional): str, e.g. 'Calibri'
            - font_color (optional): hex color string e.g. '#FF0000'

    Example:
        format_text_in_cell(
            spreadsheet_id, sheet_id, 'B7',
            formats=[
                {"text": "$391K", "bold": True, "underline": True},
                {"text": "+165%", "bold": True, "font_color": "#34A853"},
            ]
        )

    Returns dict with: cell, text, runs_applied, runs_count.
    """
    try:
        # Step 1: resolve sheet_id -> sheet name and read the current cell text
        svc = sheets_service()
        sheet_meta = (
            svc.spreadsheets()
            .get(spreadsheetId=spreadsheet_id, fields="sheets.properties")
            .execute()
        )
        sheet_name = None
        for s in sheet_meta.get("sheets", []):
            if s.get("properties", {}).get("sheetId") == sheet_id:
                sheet_name = s["properties"]["title"]
                break
        if sheet_name is None:
            raise ValueError(
                f"sheet_id {sheet_id} not found in spreadsheet {spreadsheet_id}"
            )

        full_range = f"'{sheet_name}'!{cell_a1}"
        result = (
            svc.spreadsheets()
            .values()
            .get(spreadsheetId=spreadsheet_id, range=full_range)
            .execute()
        )
        rows = result.get("values", [])
        if not rows or not rows[0]:
            raise ValueError(f"Cell {full_range} is empty — nothing to format")
        text = str(rows[0][0])

        # Step 2: build per-character format dict by walking through the formats list
        char_formats: list[dict[str, Any]] = [{} for _ in range(len(text))]
        runs_applied = 0

        for ins in formats:
            ins = dict(ins)  # don't mutate caller's dict
            substring = ins.pop("text", None)
            if not substring:
                raise ValueError("Each entry in 'formats' must include a 'text' key")
            match_all = bool(ins.pop("match_all", False))

            # Translate user-friendly keys to Sheets API TextFormat keys
            api_format: dict[str, Any] = {}
            for key in ("bold", "italic", "underline", "strikethrough"):
                if key in ins:
                    api_format[key] = bool(ins[key])
            if "font_size" in ins:
                api_format["fontSize"] = int(ins["font_size"])
            if "font_family" in ins:
                api_format["fontFamily"] = str(ins["font_family"])
            if "font_color" in ins:
                api_format["foregroundColor"] = _hex_to_color(ins["font_color"])

            # Find substring positions
            start_search = 0
            while True:
                idx = text.find(substring, start_search)
                if idx < 0:
                    break
                end = idx + len(substring)
                for i in range(idx, end):
                    char_formats[i].update(api_format)
                runs_applied += 1
                if not match_all:
                    break
                start_search = end

        if runs_applied == 0:
            raise ValueError(
                f"No substrings matched in cell text. Cell content: {text[:100]!r}"
            )

        # Step 3: compress per-character formats into Sheets textFormatRuns.
        # A run at startIndex applies that format until the next run's startIndex
        # (or end of text). Empty format {} means "use cell default formatting".
        runs: list[dict[str, Any]] = []
        prev_signature = None
        for i, fmt in enumerate(char_formats):
            signature = tuple(sorted(fmt.items())) if fmt else ()
            if i == 0 or signature != prev_signature:
                runs.append({"startIndex": i, "format": dict(fmt)})
                prev_signature = signature

        # Step 4: build and send updateCells request
        grid_range = _parse_a1_range(cell_a1)
        grid_range["sheetId"] = sheet_id

        cell_data: dict[str, Any] = {
            "userEnteredValue": {"stringValue": text},
            "textFormatRuns": runs,
        }

        request = {
            "updateCells": {
                "rows": [{"values": [cell_data]}],
                "range": grid_range,
                "fields": "userEnteredValue,textFormatRuns",
            }
        }

        _do_batch_update(spreadsheet_id, [request])

        return {
            "cell": full_range,
            "text": text,
            "runs_applied": runs_applied,
            "runs_count": len(runs),
        }
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


# ============================================================================
# v0.4.0 — additional tools
# ============================================================================

# ---------- Batch 1: Simple wrappers ----------------------------------------


@mcp.tool()
def freeze_rows_cols(
    spreadsheet_id: str,
    sheet_id: int,
    frozen_rows: int | None = None,
    frozen_columns: int | None = None,
) -> dict[str, Any]:
    """Freeze N rows from top and/or N columns from left of a tab.

    Args:
        spreadsheet_id: The Sheet ID.
        sheet_id: Numeric tab ID.
        frozen_rows: Number of header rows to freeze (omit to leave unchanged).
        frozen_columns: Number of leading columns to freeze (omit to leave unchanged).
    """
    if frozen_rows is None and frozen_columns is None:
        raise ValueError("Provide at least one of frozen_rows or frozen_columns")
    grid_props: dict[str, Any] = {}
    fields: list[str] = []
    if frozen_rows is not None:
        grid_props["frozenRowCount"] = int(frozen_rows)
        fields.append("gridProperties.frozenRowCount")
    if frozen_columns is not None:
        grid_props["frozenColumnCount"] = int(frozen_columns)
        fields.append("gridProperties.frozenColumnCount")
    request = {
        "updateSheetProperties": {
            "properties": {"sheetId": sheet_id, "gridProperties": grid_props},
            "fields": ",".join(fields),
        }
    }
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def hide_unhide_dimensions(
    spreadsheet_id: str,
    sheet_id: int,
    dimension: str,
    start_index: int,
    end_index: int,
    hidden: bool = True,
) -> dict[str, Any]:
    """Hide or unhide a range of rows or columns.

    Args:
        spreadsheet_id: The Sheet ID.
        sheet_id: Numeric tab ID.
        dimension: 'ROWS' or 'COLUMNS'.
        start_index: 0-based start (inclusive).
        end_index: 0-based end (exclusive).
        hidden: True to hide, False to unhide.
    """
    request = {
        "updateDimensionProperties": {
            "range": {
                "sheetId": sheet_id,
                "dimension": dimension.upper(),
                "startIndex": int(start_index),
                "endIndex": int(end_index),
            },
            "properties": {"hiddenByUser": bool(hidden)},
            "fields": "hiddenByUser",
        }
    }
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def set_column_width(
    spreadsheet_id: str,
    sheet_id: int,
    start_column: int,
    end_column: int,
    pixels: int,
) -> dict[str, Any]:
    """Set explicit pixel width for a range of columns.

    Args:
        start_column: 0-based start column index (inclusive).
        end_column: 0-based end column index (exclusive).
        pixels: Width in pixels (e.g. 100).
    """
    request = {
        "updateDimensionProperties": {
            "range": {
                "sheetId": sheet_id,
                "dimension": "COLUMNS",
                "startIndex": int(start_column),
                "endIndex": int(end_column),
            },
            "properties": {"pixelSize": int(pixels)},
            "fields": "pixelSize",
        }
    }
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def set_row_height(
    spreadsheet_id: str,
    sheet_id: int,
    start_row: int,
    end_row: int,
    pixels: int,
) -> dict[str, Any]:
    """Set explicit pixel height for a range of rows.

    Args:
        start_row: 0-based start row index (inclusive).
        end_row: 0-based end row index (exclusive).
        pixels: Height in pixels (e.g. 21 for default, 60+ for wrapped text).
    """
    request = {
        "updateDimensionProperties": {
            "range": {
                "sheetId": sheet_id,
                "dimension": "ROWS",
                "startIndex": int(start_row),
                "endIndex": int(end_row),
            },
            "properties": {"pixelSize": int(pixels)},
            "fields": "pixelSize",
        }
    }
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def batch_get_ranges(
    spreadsheet_id: str, ranges: list[str]
) -> dict[str, Any]:
    """Read multiple ranges in a single API call. Faster than several read_range calls.

    Args:
        ranges: List of A1-notation ranges, e.g. ['Sheet1!A1:C10', 'Sheet2!D1:F5'].
    """
    try:
        svc = sheets_service()
        result = (
            svc.spreadsheets()
            .values()
            .batchGet(spreadsheetId=spreadsheet_id, ranges=ranges)
            .execute()
        )
        return {
            "valueRanges": [
                {
                    "range": vr.get("range"),
                    "majorDimension": vr.get("majorDimension"),
                    "values": vr.get("values", []),
                }
                for vr in result.get("valueRanges", [])
            ]
        }
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def get_cell_formula(
    spreadsheet_id: str, range_a1: str
) -> dict[str, Any]:
    """Read formulas (the formula text, not the calculated value) from a range.

    Use this when you need to inspect or audit the formulas in cells, not the displayed values.
    """
    try:
        svc = sheets_service()
        result = (
            svc.spreadsheets()
            .values()
            .get(
                spreadsheetId=spreadsheet_id,
                range=range_a1,
                valueRenderOption="FORMULA",
            )
            .execute()
        )
        return {
            "range": result.get("range"),
            "values": result.get("values", []),
        }
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def find_and_replace(
    spreadsheet_id: str,
    find: str,
    replacement: str,
    sheet_id: int | None = None,
    range_a1: str | None = None,
    match_case: bool = False,
    match_entire_cell: bool = False,
    search_by_regex: bool = False,
) -> dict[str, Any]:
    """Find and replace text across a sheet, range, or whole spreadsheet.

    Args:
        find: Text to search for (or regex pattern if search_by_regex=True).
        replacement: Text to replace matches with.
        sheet_id: If set (and range_a1 omitted), search this whole tab.
        range_a1: If set, search only this range. Requires sheet_id too.
        match_case: Case-sensitive match.
        match_entire_cell: Match must be the entire cell content.
        search_by_regex: Treat 'find' as a regex pattern.

    If neither sheet_id nor range_a1 is provided, searches all sheets.
    """
    body: dict[str, Any] = {
        "find": find,
        "replacement": replacement,
        "matchCase": bool(match_case),
        "matchEntireCell": bool(match_entire_cell),
        "searchByRegex": bool(search_by_regex),
    }
    if range_a1:
        if sheet_id is None:
            raise ValueError("range_a1 requires sheet_id")
        gr = _parse_a1_range(range_a1)
        gr["sheetId"] = sheet_id
        body["range"] = gr
    elif sheet_id is not None:
        body["sheetId"] = sheet_id
    else:
        body["allSheets"] = True
    request = {"findReplace": body}
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def fill_down(
    spreadsheet_id: str,
    sheet_id: int,
    source_range_a1: str,
    fill_to_row: int,
) -> dict[str, Any]:
    """Copy a source range's content (formulas + formatting) down to fill_to_row.

    Useful for applying a formula across many rows.

    Args:
        source_range_a1: A1-notation source range (e.g. 'B2:D2'). NO sheet name prefix.
        fill_to_row: 1-based row number to fill down to (inclusive).
    """
    src = _parse_a1_range(source_range_a1)
    src["sheetId"] = sheet_id
    dst = dict(src)
    dst["startRowIndex"] = src["endRowIndex"]
    dst["endRowIndex"] = int(fill_to_row)
    if dst["startRowIndex"] >= dst["endRowIndex"]:
        raise ValueError(
            f"fill_to_row ({fill_to_row}) must be greater than the source's last row "
            f"({src['endRowIndex']})"
        )
    request = {
        "copyPaste": {
            "source": src,
            "destination": dst,
            "pasteType": "PASTE_NORMAL",
        }
    }
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def remove_duplicates(
    spreadsheet_id: str,
    sheet_id: int,
    range_a1: str,
    comparison_columns: list[int] | None = None,
) -> dict[str, Any]:
    """Remove duplicate rows from a range.

    Args:
        range_a1: A1-notation range. NO sheet name prefix.
        comparison_columns: 0-based column indices RELATIVE TO THE SHEET (not the range)
                           to use for comparison. Omit to use all columns in the range.
    """
    gr = _parse_a1_range(range_a1)
    gr["sheetId"] = sheet_id
    body: dict[str, Any] = {"range": gr}
    if comparison_columns:
        body["comparisonColumns"] = [
            {
                "sheetId": sheet_id,
                "dimension": "COLUMNS",
                "startIndex": int(c),
                "endIndex": int(c) + 1,
            }
            for c in comparison_columns
        ]
    request = {"deleteDuplicates": body}
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def split_text_to_columns(
    spreadsheet_id: str,
    sheet_id: int,
    range_a1: str,
    delimiter: str | None = None,
    delimiter_type: str = "AUTODETECT",
) -> dict[str, Any]:
    """Split text in a column into multiple columns by delimiter.

    Args:
        delimiter_type: 'AUTODETECT', 'COMMA', 'SEMICOLON', 'PERIOD', 'SPACE', 'CUSTOM'.
        delimiter: Required if delimiter_type='CUSTOM' (e.g., '|', '/').
    """
    gr = _parse_a1_range(range_a1)
    gr["sheetId"] = sheet_id
    body: dict[str, Any] = {"source": gr, "delimiterType": delimiter_type.upper()}
    if delimiter and delimiter_type.upper() == "CUSTOM":
        body["delimiter"] = delimiter
    request = {"textToColumns": body}
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def insert_hyperlink(
    spreadsheet_id: str, cell_a1: str, url: str, label: str | None = None
) -> dict[str, Any]:
    """Insert a hyperlink in a single cell using =HYPERLINK formula.

    Args:
        cell_a1: A1-notation single cell, e.g. 'Sheet1!B2'.
        url: Destination URL.
        label: Display text. Defaults to the URL itself.
    """
    label = label if label is not None else url
    safe_url = url.replace('"', '""')
    safe_label = str(label).replace('"', '""')
    formula = f'=HYPERLINK("{safe_url}","{safe_label}")'
    return update_cell(spreadsheet_id, cell_a1, formula)


@mcp.tool()
def add_dropdown_list(
    spreadsheet_id: str,
    sheet_id: int,
    range_a1: str,
    options: list[Any],
    allow_invalid: bool = False,
) -> dict[str, Any]:
    """Add a dropdown picker to a range with a fixed list of options.

    Convenience wrapper around set_data_validation for the common dropdown case.

    Args:
        options: List of values to show in the dropdown (strings, numbers, etc.).
        allow_invalid: If True, users can type values outside the list (warning shown).
                      If False (default), only listed options are accepted.
    """
    gr = _parse_a1_range(range_a1)
    gr["sheetId"] = sheet_id
    rule = {
        "condition": {
            "type": "ONE_OF_LIST",
            "values": [{"userEnteredValue": str(opt)} for opt in options],
        },
        "showCustomUi": True,
        "strict": not bool(allow_invalid),
    }
    request = {"setDataValidation": {"range": gr, "rule": rule}}
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def add_cell_note(
    spreadsheet_id: str, sheet_id: int, cell_a1: str, note: str
) -> dict[str, Any]:
    """Add a hover-tooltip note to a cell.

    Different from comments: notes are silent (no notifications) and visible only as
    a small triangle in the cell corner. Useful for data provenance, source notes, etc.

    Args:
        cell_a1: A1-notation single cell. NO sheet name prefix.
        note: The note text. Pass empty string to clear an existing note.
    """
    gr = _parse_a1_range(cell_a1)
    gr["sheetId"] = sheet_id
    request = {
        "updateCells": {
            "rows": [{"values": [{"note": note}]}],
            "range": gr,
            "fields": "note",
        }
    }
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def add_image_to_cell(
    spreadsheet_id: str, cell_a1: str, image_url: str, mode: int = 1
) -> dict[str, Any]:
    """Insert an image into a cell via URL using =IMAGE formula.

    Args:
        cell_a1: A1-notation single cell, e.g. 'Sheet1!B2'.
        image_url: Public URL to the image.
        mode: 1=fit cell preserving aspect (default), 2=stretch to cell, 3=original size, 4=custom dimensions.
    """
    safe_url = image_url.replace('"', '""')
    formula = f'=IMAGE("{safe_url}",{int(mode)})'
    return update_cell(spreadsheet_id, cell_a1, formula)


# ---------- Batch 2: Medium complexity --------------------------------------


@mcp.tool()
def apply_filter(
    spreadsheet_id: str, sheet_id: int, range_a1: str
) -> dict[str, Any]:
    """Apply a basic filter to a range. Lets users filter/sort data via the column dropdowns.

    Only one basic filter per sheet — re-applying replaces the existing one.
    """
    gr = _parse_a1_range(range_a1)
    gr["sheetId"] = sheet_id
    request = {"setBasicFilter": {"filter": {"range": gr}}}
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def clear_filter(spreadsheet_id: str, sheet_id: int) -> dict[str, Any]:
    """Remove the basic filter from a sheet."""
    request = {"clearBasicFilter": {"sheetId": sheet_id}}
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def create_filter_view(
    spreadsheet_id: str, sheet_id: int, title: str, range_a1: str
) -> dict[str, Any]:
    """Create a saved filter view (user-specific, doesn't disrupt other users' views).

    Args:
        title: Display name for the filter view.
        range_a1: A1-notation range. NO sheet name prefix.
    """
    gr = _parse_a1_range(range_a1)
    gr["sheetId"] = sheet_id
    request = {
        "addFilterView": {"filter": {"title": title, "range": gr}}
    }
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def group_rows_or_columns(
    spreadsheet_id: str,
    sheet_id: int,
    dimension: str,
    start_index: int,
    end_index: int,
    ungroup: bool = False,
) -> dict[str, Any]:
    """Create or remove a collapsible group of rows or columns.

    Args:
        dimension: 'ROWS' or 'COLUMNS'.
        start_index: 0-based start (inclusive).
        end_index: 0-based end (exclusive).
        ungroup: If True, remove the group instead of creating one.
    """
    range_obj = {
        "sheetId": sheet_id,
        "dimension": dimension.upper(),
        "startIndex": int(start_index),
        "endIndex": int(end_index),
    }
    key = "deleteDimensionGroup" if ungroup else "addDimensionGroup"
    request = {key: {"range": range_obj}}
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def protect_range(
    spreadsheet_id: str,
    sheet_id: int,
    range_a1: str | None = None,
    description: str | None = None,
    warning_only: bool = True,
    editor_emails: list[str] | None = None,
) -> dict[str, Any]:
    """Protect a range (or whole sheet) from edits.

    Args:
        range_a1: A1-notation range to protect. Omit to protect the entire sheet.
        description: Human-readable label for the protection.
        warning_only: True (default) shows a warning but allows edits.
                     False blocks edits except by editor_emails.
        editor_emails: List of emails allowed to edit (only if warning_only=False).
    """
    pr: dict[str, Any] = {"warningOnly": bool(warning_only)}
    if description:
        pr["description"] = description
    if range_a1:
        gr = _parse_a1_range(range_a1)
        gr["sheetId"] = sheet_id
        pr["range"] = gr
    else:
        pr["range"] = {"sheetId": sheet_id}
    if editor_emails and not warning_only:
        pr["editors"] = {"users": list(editor_emails)}
    request = {"addProtectedRange": {"protectedRange": pr}}
    return _do_batch_update(spreadsheet_id, [request])


@mcp.tool()
def find_cells_with_errors(
    spreadsheet_id: str, sheet_id: int, range_a1: str | None = None
) -> dict[str, Any]:
    """Scan a range (or whole sheet) for cells containing Excel errors.

    Returns list of cells with error type. Useful for auditing before sharing a sheet.

    Args:
        range_a1: A1-notation range to scan. Omit to scan the whole sheet.
    """
    try:
        sheet_name = _resolve_sheet_name(spreadsheet_id, sheet_id)
        full_range = f"'{sheet_name}'!{range_a1}" if range_a1 else f"'{sheet_name}'"
        svc = sheets_service()
        result = (
            svc.spreadsheets()
            .values()
            .get(spreadsheetId=spreadsheet_id, range=full_range)
            .execute()
        )
        # Determine starting row/col offset based on range
        start_row = 0
        start_col = 0
        if range_a1:
            gr = _parse_a1_range(range_a1)
            start_row = gr["startRowIndex"]
            start_col = gr["startColumnIndex"]

        error_patterns = (
            "#REF!",
            "#N/A",
            "#DIV/0!",
            "#VALUE!",
            "#NAME?",
            "#ERROR!",
            "#NUM!",
            "#NULL!",
        )
        errors = []
        for row_offset, row in enumerate(result.get("values", [])):
            for col_offset, cell in enumerate(row):
                cell_str = str(cell)
                if cell_str in error_patterns:
                    abs_row = start_row + row_offset + 1  # 1-based for display
                    abs_col = start_col + col_offset
                    col_letter = _index_to_col_letter(abs_col)
                    errors.append(
                        {"cell": f"{col_letter}{abs_row}", "error": cell_str}
                    )
        return {
            "sheet": sheet_name,
            "errors_found": len(errors),
            "cells": errors,
        }
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def copy_tab_to_spreadsheet(
    source_spreadsheet_id: str, source_sheet_id: int, dest_spreadsheet_id: str
) -> dict[str, Any]:
    """Copy a tab from one spreadsheet to another. Returns the new tab's properties.

    Args:
        source_spreadsheet_id: Source spreadsheet ID.
        source_sheet_id: Numeric tab ID in source.
        dest_spreadsheet_id: Destination spreadsheet ID. The new tab will be appended;
                            renamed automatically with " (copy)" suffix if a clash.
    """
    try:
        svc = sheets_service()
        body = {"destinationSpreadsheetId": dest_spreadsheet_id}
        result = (
            svc.spreadsheets()
            .sheets()
            .copyTo(
                spreadsheetId=source_spreadsheet_id,
                sheetId=source_sheet_id,
                body=body,
            )
            .execute()
        )
        return result
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def export_range_as_csv(
    spreadsheet_id: str, range_a1: str
) -> dict[str, Any]:
    """Read a range and return its values formatted as CSV text.

    Useful for emailing/sharing data without opening the Sheet.
    """
    try:
        svc = sheets_service()
        result = (
            svc.spreadsheets()
            .values()
            .get(spreadsheetId=spreadsheet_id, range=range_a1)
            .execute()
        )
        values = result.get("values", [])
        out = io.StringIO()
        writer = csv.writer(out)
        for row in values:
            writer.writerow(row)
        return {"range": range_a1, "csv": out.getvalue(), "rows": len(values)}
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


# ---------- Batch 3: Complex tools ------------------------------------------


def _split_range_for_chart(
    gr: dict, sheet_id: int
) -> tuple[dict, list[dict]]:
    """Split a multi-column GridRange into (domain, [series, ...]).

    The Sheets API requires every ChartSourceRange to be 1xN or Nx1. So a
    rectangular source like B6:D11 has to be broken into one column-shaped
    range per series.

    - Width 1: domain and series are the same single-column range.
    - Width 2+: domain = first column, series = each remaining column.
    """
    width = gr["endColumnIndex"] - gr["startColumnIndex"]
    if width <= 1:
        single = {**gr, "sheetId": sheet_id}
        return single, [single]

    domain = {
        **gr,
        "sheetId": sheet_id,
        "endColumnIndex": gr["startColumnIndex"] + 1,
    }
    series: list[dict] = []
    for col in range(gr["startColumnIndex"] + 1, gr["endColumnIndex"]):
        series.append({
            **gr,
            "sheetId": sheet_id,
            "startColumnIndex": col,
            "endColumnIndex": col + 1,
        })
    return domain, series


@mcp.tool()
def create_chart(
    spreadsheet_id: str,
    sheet_id: int,
    chart_type: str,
    source_range_a1: str,
    title: str | None = None,
    anchor_cell_a1: str | None = None,
    axis_titles: dict[str, str] | None = None,
    has_headers: bool = True,
) -> dict[str, Any]:
    """Create an embedded chart from a data range.

    Multi-column source ranges are auto-split: the first column becomes the
    domain (x-axis labels), and each remaining column becomes a separate
    series. So B6:D11 produces a chart with B as labels, C as series 1,
    D as series 2.

    Args:
        chart_type: 'LINE', 'BAR', 'COLUMN', 'PIE', 'AREA', 'SCATTER', 'COMBO'.
        source_range_a1: Data range, NO sheet name prefix (sheet is implied by sheet_id).
        title: Chart title.
        anchor_cell_a1: Where to place top-left of chart. Defaults to just below the data.
        axis_titles: Dict like {'x': 'Month', 'y': 'Revenue'}.
        has_headers: Whether the first row is headers (used for series labels).

    Returns dict with the new chart's chartId.
    """
    chart_type = chart_type.upper()
    gr = _parse_a1_range(source_range_a1)
    domain_src, series_srcs = _split_range_for_chart(gr, sheet_id)

    if chart_type == "PIE":
        # PIE wants exactly one series. Use first series column (or domain if width=1).
        pie_series = series_srcs[0] if series_srcs else domain_src
        spec: dict[str, Any] = {
            "pieChart": {
                "domain": {"sourceRange": {"sources": [domain_src]}},
                "series": {"sourceRange": {"sources": [pie_series]}},
            }
        }
    else:
        spec = {
            "basicChart": {
                "chartType": chart_type,
                "domains": [
                    {"domain": {"sourceRange": {"sources": [domain_src]}}}
                ],
                "series": [
                    {"series": {"sourceRange": {"sources": [s]}}}
                    for s in series_srcs
                ],
                "headerCount": 1 if has_headers else 0,
            }
        }
        if axis_titles:
            axes = []
            if "x" in axis_titles:
                axes.append({"position": "BOTTOM_AXIS", "title": axis_titles["x"]})
            if "y" in axis_titles:
                axes.append({"position": "LEFT_AXIS", "title": axis_titles["y"]})
            if axes:
                spec["basicChart"]["axis"] = axes

    if title:
        spec["title"] = title

    if anchor_cell_a1:
        anchor_gr = _parse_a1_range(anchor_cell_a1)
        anchor_pos = {
            "sheetId": sheet_id,
            "rowIndex": anchor_gr["startRowIndex"],
            "columnIndex": anchor_gr["startColumnIndex"],
        }
    else:
        anchor_pos = {
            "sheetId": sheet_id,
            "rowIndex": gr["endRowIndex"] + 1,
            "columnIndex": gr["startColumnIndex"],
        }

    request = {
        "addChart": {
            "chart": {
                "spec": spec,
                "position": {"overlayPosition": {"anchorCell": anchor_pos}},
            }
        }
    }
    result = _do_batch_update(spreadsheet_id, [request])
    new_chart = result.get("replies", [{}])[0].get("addChart", {}).get("chart", {})
    return {
        "chartId": new_chart.get("chartId"),
        "spec_summary": {
            "type": chart_type,
            "title": title,
            "source": source_range_a1,
            "series_count": len(series_srcs),
        },
    }


@mcp.tool()
def update_chart(
    spreadsheet_id: str,
    chart_id: int,
    sheet_id: int | None = None,
    source_range_a1: str | None = None,
    title: str | None = None,
    chart_type: str | None = None,
) -> dict[str, Any]:
    """Update an existing chart's spec.

    Only the fields you supply are changed; the rest of the spec is preserved.

    Args:
        chart_id: From create_chart's response or get_sheet_info.
        source_range_a1: New data range. Requires sheet_id too.
        sheet_id: Required if source_range_a1 is provided.
        title: New title.
        chart_type: New chart type ('LINE', 'BAR', etc.).
    """
    try:
        svc = sheets_service()
        sp = (
            svc.spreadsheets()
            .get(
                spreadsheetId=spreadsheet_id,
                fields="sheets(properties.sheetId,charts)",
            )
            .execute()
        )
        existing_spec: dict[str, Any] | None = None
        for sheet in sp.get("sheets", []):
            for chart in sheet.get("charts", []):
                if chart.get("chartId") == chart_id:
                    existing_spec = chart.get("spec", {})
                    break
            if existing_spec:
                break
        if existing_spec is None:
            raise ValueError(f"chart_id {chart_id} not found in spreadsheet")

        new_spec = json.loads(json.dumps(existing_spec))  # deep copy

        if title is not None:
            new_spec["title"] = title

        if source_range_a1:
            if sheet_id is None:
                raise ValueError("source_range_a1 requires sheet_id")
            gr = _parse_a1_range(source_range_a1)
            domain_src, series_srcs = _split_range_for_chart(gr, sheet_id)
            if "basicChart" in new_spec:
                new_spec["basicChart"]["domains"] = [
                    {"domain": {"sourceRange": {"sources": [domain_src]}}}
                ]
                new_spec["basicChart"]["series"] = [
                    {"series": {"sourceRange": {"sources": [s]}}}
                    for s in series_srcs
                ]
            elif "pieChart" in new_spec:
                pie_series = series_srcs[0] if series_srcs else domain_src
                new_spec["pieChart"]["domain"] = {"sourceRange": {"sources": [domain_src]}}
                new_spec["pieChart"]["series"] = {"sourceRange": {"sources": [pie_series]}}

        if chart_type:
            ct = chart_type.upper()
            if "basicChart" in new_spec:
                old_type = new_spec["basicChart"].get("chartType")
                new_spec["basicChart"]["chartType"] = ct
                if old_type and old_type != ct:
                    # Drop axis configs — they're orientation-specific
                    # (BAR vs COLUMN swap x/y) and the API rejects mismatches.
                    new_spec["basicChart"].pop("axis", None)
                    # Reset series.targetAxis: COLUMN/LINE/AREA/SCATTER series
                    # target LEFT_AXIS; BAR series must target BOTTOM_AXIS
                    # (because BAR is horizontal, so the value axis is at the bottom).
                    target_axis = "BOTTOM_AXIS" if ct == "BAR" else "LEFT_AXIS"
                    for s in new_spec["basicChart"].get("series", []):
                        s["targetAxis"] = target_axis
                    # COMBO assigns per-series chart sub-types; clear them on
                    # swap so the parent type re-applies cleanly.
                    if old_type == "COMBO" or ct == "COMBO":
                        for s in new_spec["basicChart"].get("series", []):
                            s.pop("type", None)

        request = {
            "updateChartSpec": {"chartId": chart_id, "spec": new_spec}
        }
        return _do_batch_update(spreadsheet_id, [request])
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def create_pivot_table(
    spreadsheet_id: str,
    source_sheet_id: int,
    source_range_a1: str,
    dest_sheet_id: int,
    dest_anchor_a1: str,
    rows: list[dict[str, Any]] | None = None,
    columns: list[dict[str, Any]] | None = None,
    values: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Create a pivot table from source data.

    Args:
        source_sheet_id: Numeric tab ID containing the source data.
        source_range_a1: Source data range (NO sheet name prefix).
        dest_sheet_id: Numeric tab ID where the pivot table will be placed.
        dest_anchor_a1: Top-left anchor cell for the pivot table (NO sheet name prefix).
        rows: List of row dimensions, e.g. [{'sourceColumnOffset': 0, 'sortOrder': 'ASCENDING', 'showTotals': True}].
        columns: List of column dimensions (same shape as rows).
        values: List of value aggregations, e.g. [{'summarizeFunction': 'SUM', 'sourceColumnOffset': 2, 'name': 'Revenue'}].

    sourceColumnOffset is 0-based, relative to the source range.
    summarizeFunction options: SUM, AVERAGE, COUNT, COUNTA, MIN, MAX, MEDIAN.
    """
    src = _parse_a1_range(source_range_a1)
    src["sheetId"] = source_sheet_id
    dest = _parse_a1_range(dest_anchor_a1)

    pivot: dict[str, Any] = {"source": src}
    if rows:
        pivot["rows"] = rows
    if columns:
        pivot["columns"] = columns
    if values:
        pivot["values"] = values

    request = {
        "updateCells": {
            "rows": [{"values": [{"pivotTable": pivot}]}],
            "start": {
                "sheetId": dest_sheet_id,
                "rowIndex": dest["startRowIndex"],
                "columnIndex": dest["startColumnIndex"],
            },
            "fields": "pivotTable",
        }
    }
    return _do_batch_update(spreadsheet_id, [request])


# Note: add_cell_comment, read_comments, and export_sheet_as_pdf were considered
# for v0.4.0 but skipped. They require the much broader Drive scope (read/write/delete
# all Drive files), which isn't worth granting for these convenience features:
#  - Comments: add/read in the Sheets UI directly (right-click → Comment).
#  - PDF export: File → Download → PDF in the browser.
# If we ever decide the trade-off is worth it, the prior implementations are in git
# history and can be restored.


# === v0.3 ADDITIONS ==========================================================


@mcp.tool()
def create_spreadsheet(
    title: str,
    tab_names: list[str] | None = None,
) -> dict[str, Any]:
    """Create a brand-new Google Spreadsheet with optional initial tab names.

    The new sheet lands in the authenticated user's My Drive root.

    Args:
        title: The new spreadsheet's display name.
        tab_names: Optional list of initial tab names. If omitted, Sheets
                   creates one default "Sheet1" tab.

    Returns: {spreadsheetId, title, spreadsheetUrl, sheets: [...]}
    """
    body: dict[str, Any] = {"properties": {"title": title}}
    if tab_names:
        body["sheets"] = [
            {"properties": {"title": name, "index": i}}
            for i, name in enumerate(tab_names)
        ]
    try:
        svc = sheets_service()
        result = svc.spreadsheets().create(body=body).execute()
        return {
            "spreadsheetId": result.get("spreadsheetId"),
            "title": result.get("properties", {}).get("title"),
            "spreadsheetUrl": result.get("spreadsheetUrl"),
            "sheets": [
                {
                    "title": s.get("properties", {}).get("title"),
                    "sheetId": s.get("properties", {}).get("sheetId"),
                }
                for s in result.get("sheets", [])
            ],
        }
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


@mcp.tool()
def delete_chart(spreadsheet_id: str, chart_id: int) -> dict[str, Any]:
    """Delete an embedded chart from a spreadsheet.

    Args:
        spreadsheet_id: The Sheet ID.
        chart_id: Numeric ID of the chart. Get from create_chart's response or
                  by inspecting the spreadsheet metadata.

    Returns: {deleted: true, chartId: <id>}
    """
    request = {"deleteEmbeddedObject": {"objectId": chart_id}}
    _do_batch_update(spreadsheet_id, [request])
    return {"deleted": True, "chartId": chart_id}


@mcp.tool()
def clear_range(
    spreadsheet_id: str,
    range_a1: str,
    sheet_id: int | None = None,
    include_formatting: bool = False,
) -> dict[str, Any]:
    """Clear cell contents in a range. Optionally also clear formatting.

    Args:
        spreadsheet_id: The Sheet ID.
        range_a1: A1-notation range. For values-only clearing, include the sheet
                  name (e.g. 'Sheet1!A1:C10'). For format-clearing (when
                  include_formatting=True), omit the sheet name (e.g. 'A1:C10')
                  and pass sheet_id explicitly.
        sheet_id: Numeric tab ID. Required when include_formatting=True.
                  Ignored otherwise.
        include_formatting: If False (default), clears values only via
                            values.clear (fast, preserves formatting). If True,
                            clears values AND formatting via batchUpdate
                            updateCells.

    Returns: {clearedRange}
    """
    try:
        svc = sheets_service()
        if not include_formatting:
            result = (
                svc.spreadsheets()
                .values()
                .clear(spreadsheetId=spreadsheet_id, range=range_a1, body={})
                .execute()
            )
            return {"clearedRange": result.get("clearedRange")}

        if sheet_id is None:
            raise ValueError(
                "sheet_id is required when include_formatting=True. "
                "Get the numeric tab ID from get_sheet_info."
            )
        parsed = _parse_a1_range(range_a1)
        grid_range = {
            "sheetId": sheet_id,
            "startRowIndex": parsed["startRowIndex"],
            "endRowIndex": parsed["endRowIndex"],
            "startColumnIndex": parsed["startColumnIndex"],
            "endColumnIndex": parsed["endColumnIndex"],
        }
        request = {
            "updateCells": {
                "range": grid_range,
                "fields": "userEnteredValue,userEnteredFormat",
            }
        }
        _do_batch_update(spreadsheet_id, [request])
        return {"clearedRange": range_a1, "includedFormatting": True}
    except HttpError as e:
        raise RuntimeError(f"Sheets API error: {e}") from e


if __name__ == "__main__":
    mcp.run()
