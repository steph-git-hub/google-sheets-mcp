# Google Sheets MCP Plugin — Setup Guide

**Runtime:** ~10 minutes

This walks you through creating a Google Cloud project + OAuth client so Claude can read/write your Google Sheets directly.

## Phase 1: Google Cloud Setup

### 1. Open Google Cloud Console

Go to https://console.cloud.google.com and sign in with your Google account.

### 2. Create a project

Click the project dropdown (top bar) → New Project. Name it something like `sheets-mcp`. Click Create, then select it.

### 3. Enable the Google Sheets API

Navigation menu → APIs & Services → Library → search "Google Sheets API" → click it → Enable.

### 4. Configure the OAuth consent screen

APIs & Services → OAuth consent screen → User Type = External → Create.

Fill in: App name = `Google Sheets MCP`, your email for support and developer contact. Save and Continue through Scopes.

On the Test users screen: click Add Users, paste your Google account email. Save and Continue.

### 5. Create OAuth credentials

APIs & Services → Credentials → Create Credentials → OAuth client ID → Desktop app. Click Create and Download JSON.

### 6. Place the credentials file

```bash
mkdir -p ~/.config/google-sheets-mcp
mv ~/Downloads/client_secret_*.json ~/.config/google-sheets-mcp/credentials.json
```

## Phase 2: First-time Auth

Install the plugin in Cowork, then ask Claude to do anything with a Google Sheet. The server opens your browser for OAuth consent. Accept, and the refresh token is cached. Done.

## Troubleshooting

- **"Credentials not found"** → Re-do step 6.
- **"This app isn't verified"** → Click Advanced → Continue. Normal for personal OAuth apps.
- **"403 PERMISSION_DENIED"** → The Sheet isn't shared with your Google account.
- **Token expired** → Delete `~/.config/google-sheets-mcp/token.json` and retry.

## Security

OAuth scope is `spreadsheets` only. Credentials stay on your machine. Delete the token file to revoke access.
