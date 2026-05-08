"""
Google Sheets MCP Server — v0.2.0

A Model Context Protocol server that exposes Google Sheets read, write,
formatting, and structural operations as tools. Uses OAuth installed-app
flow on first run, then caches a refresh token for subsequent calls.

Tools exposed:
  Data:
    - read_range         Read values from a sheet range
    - update_range       Write a 2D array of values to a range
    - update_cell        Write a single value to a single cell
    - append_rows        Append rows to the end of a sheet
    - batch_update       Apply multiple range updates atomically
    - get_sheet_info     Get tab list + dimensions for a spreadsheet
  Formatting:
    - format_ranges      Bold, colors, borders, number formats, alignment
    - conditional_format Add conditional formatting rules (color scales, thresholds)
    - merge_cells        Merge or unmerge cell ranges
  Structure:
    - manage_sheets      Create, delete, rename, or duplicate tabs
    - insert_delete_dimensions  Insert or delete rows/columns
    - sort_range         Sort a range by one or more columns
    - auto_resize_columns  Auto-fit column widths to content
    - set_data_validation  Add dropdowns, number constraints, custom formulas

Auth setup:
  1. Place Google OAuth client credentials JSON at:
     ~/.config/google-sheets-mcp/credentials.json
  2. First tool call triggers an OAuth consent flow in the browser.
  3. Refresh token is cached at ~/.config/google-sheets-mcp/token.json.

Environment variables:
  SHEETS_MCP_CONFIG_DIR  Override the config directory (default: ~/.config/google-sheets-mcp)
"""

from __future__ import annotations

import json
import os
import re
import sys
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


# ---------- MCP Server -------------------------------------------------------

mcp = FastMCP("google-sheets-mcp")


@mcp.tool()
def read_range(spreadsheet_id: str, range_a1: str) -> dict[str, Any]:
    """Read values from a range in a Google Sheet.

    Args:
        spreadsheet_id: The Sheet ID (from the URL: /spreadsheets/d/<ID>/edit).
        range_a1: A1-notation range, e.g. 'Sheet1!A1:C10' or 'forecast_vs_actual!AQ12:AS65'.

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
        cell_a1: A1-notation single cell, e.g. 'forecast_vs_actual!AQ64'.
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
            # Min point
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


if __name__ == "__main__":
    mcp.run()
