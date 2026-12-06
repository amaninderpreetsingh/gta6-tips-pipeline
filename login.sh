#!/bin/zsh
# Opens the scraper's Chrome profile on Reddit so you can clear a captcha / log in.
cd "$(dirname "$0")/node" && /opt/homebrew/bin/node reddit_pw.mjs login
