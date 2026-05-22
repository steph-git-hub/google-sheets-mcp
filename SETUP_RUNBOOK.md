# Google Sheets MCP Plugin — Setup Guide

**Runtime:** ~10 minutes

This walks you through creating a Google Cloud project + OAuth client so Claude can read/write your Google Sheets directly.

## Phase 1: Google Cloud Setup

### 1. Open Google Cloud Console

Go to https://console.cloud.google.com and sign in with your Google account.

### 2. Create a project

Click the project dropdown (top bar) → **New Project**. Name it something like `sheets-mcp`. Click **Create**, wait ~5 seconds, then select the new project.

### 3. Enable the Google Sheets API

Navigation menu (☰) → **APIs & Services → Library** → search "Google Sheets API" → click it → **Enable**.

### 4. Configure the OAuth consent screen

**APIs & Services → OAuth consent screen** → User Type = **External** → **Create**.

Fill in:
- App name: `Google Sheets MCP` (or whatever you want)
- User support email: your email
- Developer contact email: your email

Click **Save and Continue**. On the Scopes screen, click **Save and Continue** (no scopes to add here). On the Test users screen, click **Add Users**, paste your Google account email, click **Add**, then **Save and Continue**. **Back to Dashboard**.

### 5. Create OAuth credentials

**APIs & Services → Credentials** → **+ CREATE CREDENTIALS** → **OAuth client ID** → Application type: **Desktop app**. Name it whatever. Click **Create**. Click **DOWNLOAD JSON** in the dialog.

### 6. Place the credentials file

```bash
mkdir -p ~/.config/google-sheets-mcp
mv ~/Downloads/client_secret_*.json ~/.config/google-sheets-mcp/credentials.json
```

## Phase 2: First-time Auth

Install the plugin in Claude, then ask Claude to do anything with a Google Sheet (e.g., "read A1:B10 from <any sheet>"). The server opens your browser for OAuth consent:

1. Sign in with the same Google account you added as a test user.
2. You'll see "Google hasn't verified this app." Click **Advanced → Continue**. This is expected for a personal-use OAuth app.
3. Grant the Sheets scope.
4. Browser will say "The authentication flow has completed." Close the tab.

Your refresh token is cached at `~/.config/google-sheets-mcp/token.json`. Subsequent calls run without prompting.

## Troubleshooting

- **"Credentials not found"** → Re-do step 6.
- **"This app isn't verified"** → Click Advanced → Continue. Normal for personal OAuth apps.
- **"Access blocked: This app's request is invalid"** → The OAuth consent screen wasn't fully configured. Re-check step 4 — ensure your email is added as a test user.
- **"403 PERMISSION_DENIED"** → The Sheet isn't shared with the Google account you authed with. Open the Sheet in your browser to confirm access.
- **Token expired** → Delete `~/.config/google-sheets-mcp/token.json` and retry.

## Security

OAuth scope is `spreadsheets` only — read/write spreadsheets you open. No Drive, Docs, or other Workspace access. Credentials never leave your machine. Delete the token file to revoke access locally, or remove the grant at https://myaccount.google.com/permissions.
