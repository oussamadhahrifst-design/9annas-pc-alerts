# 9annas PC Telegram Alerts

A GitHub Actions bot that checks 9annas PC listings every 15 minutes and sends Telegram notifications for newly discovered listings.

## Setup

1. Create a Telegram bot with BotFather and obtain its token.
2. Obtain your Telegram chat ID.
3. In this GitHub repository, open **Settings → Secrets and variables → Actions**.
4. Add these repository secrets:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
5. Enable GitHub Actions. The workflow runs every 15 minutes; you can also start it manually from the Actions tab.

The first run records existing listings as a baseline and does not send alerts for old listings.