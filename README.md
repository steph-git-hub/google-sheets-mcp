# Google Sheets MCP Plugin v1.0.0

A Cowork plugin that gives Claude full read, write, format, and structural control over Google Sheets — no browser automation needed.

## What's included

14 MCP tools across three categories:

### Data tools

| Tool             | Purpose                                                  |
| ---------------- | -------------------------------------------------------- |
| `read_range`     | Read values from a range (e.g. `Sheet1!A1:C10`)          |
| `update_range`   | Write a 2D array to a range                              |
| `update_cell`    | Write a single value to a single cell                    |
| `append_rows`    | Append rows to the end of a sheet                        |
| `batch_update`   | Apply many range writes atomically                       |
| `get_sheet_info` | List tabs + dimensions for a spreadsheet                 |

### Formatting tools

| Tool                | Purpose                                                     |
| ------------------- | ----------------------------------------------------------- |
| `format_ranges`     | Bold, italic, font/bg colors, borders, number formats, alignment, wrap |
| `conditional_format` | Color scales, threshold-based highlighting, custom formula rules |
| `merge_cells`       | Merge or unmerge cell ranges                                |

### Structure tools

| Tool                       | Purpose                                          |
| -------------------------- | ------------------------------------------------ |
| `manage_sheets`            | Create, delete, rename, or duplicate tabs        |
| `insert_delete_dimensions` | Insert or delete rows and columns                |
| `sort_range`               | Sort a range by one or more columns              |
| `auto_resize_columns`      | Auto-fit column widths to content                |
| `set_data_validation`      | Dropdowns, number constraints, custom formulas   |

## Why this exists

The default Google Sheets MCP connector only supports reading and writing cell values. This plugin adds everything else — formatting, borders, conditional formatting, data validation, tab management, sorting, column resizing, and more. It turns Claude from "can edit spreadsheet data" into "can build and style a professional spreadsheet from scratch."

## Setup

### 1. Install Python dependencies

```bash
pip3 install -r server/requirements.txt --break-system-packages
```

### 2. Create a Google Cloud OAuth client

1. Go to [Google Cloud Console](https://console.cloud.google.com/) and create a project (or pick an existing one).
2. Enable the **Google Sheets API**: APIs & Services → Library → search "Google Sheets API" → Enable.
3. Configure the **OAuth consent screen** (User Type = External; add your email as a test user).
4. Create credentials: APIs & Services → Credentials → Create Credentials → OAuth client ID → **Desktop app**.
5. Download the JSON file.

### 3. Place the credentials file

```bash
mkdir -p ~/.config/google-sheets-mcp
mv ~/Downloads/client_secret_*.json ~/.config/google-sheets-mcp/credentials.json
```

### 4. Install the plugin

Drop the `.plugin` file into Cowork's plugin install dialog.

### 5. First-time auth

The first tool call opens your browser for OAuth consent. Accept the scope (read/write Google Sheets) and the refresh token gets cached at `~/.config/google-sheets-mcp/token.json`. Subsequent calls run without prompting.

## Usage

Once installed, just ask Claude things like:

- "Read A1:F20 from my revenue forecast sheet"
- "Bold the header row and add borders"
- "Add a color scale to the variance column — red for negative, green for positive"
- "Create a new tab called 'May Review' and copy the template into it"
- "Add a dropdown in column C with options: Approved, Pending, Rejected"
- "Sort rows 2-100 by column D descending"

Claude picks the right tool. The Sheet ID is the part of the URL between `/spreadsheets/d/` and `/edit`.

**Note on sheet_id:** Formatting and structure tools require a numeric `sheet_id` (tab ID), not a tab name. Call `get_sheet_info` first to get each tab's `sheetId`.

## Configuration

| Env var                   | Default                        | Purpose                                         |
| ------------------------- | ------------------------------ | ----------------------------------------------- |
| `SHEETS_MCP_CONFIG_DIR`   | `~/.config/google-sheets-mcp`  | Directory holding `credentials.json` + `token.json` |

## Security

- OAuth scope is `spreadsheets` only — no Drive, Docs, or other Workspace access.
- The OAuth client is yours (created in your GCP project). Credentials never leave your machine.
- To revoke access: delete `~/.config/google-sheets-mcp/token.json` and remove the grant at https://myaccount.google.com/permissions.

## License

MIT — see [LICENSE](LICENSE).

## Author

Stephen Pierson — sapierso@gmail.com
