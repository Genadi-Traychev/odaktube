name: Update OdakTube Videos JSON

on:
  schedule:
    - cron: "*/30 * * * *"
  workflow_dispatch:

permissions:
  contents: write

jobs:
  build-videos-json:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install dependencies
        run: pip install requests

      - name: Fetch YouTube RSS feeds and generate videos.json
        env:
          FIRESTORE_PROJECT_ID: ${{ secrets.FIRESTORE_PROJECT_ID }}
          FIRESTORE_USER_UID: ${{ secrets.FIRESTORE_USER_UID }}
          YT_API_KEY: ${{ secrets.YT_API_KEY }}
        run: python scripts/fetch_videos.py

      - name: Commit and push videos.json if changed
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "github-actions[bot]@users.noreply.github.com"
          git add videos.json
          if git diff --staged --quiet; then
            echo "No changes in videos.json"
          else
            git commit -m "chore: update videos.json"
            git push
          fi
