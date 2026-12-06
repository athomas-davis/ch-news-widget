name: Build Columbia Heights news feed

on:
  schedule:
    - cron: "17 */3 * * *"   # every 3 hours, at :17 past
  workflow_dispatch:          # "Run workflow" button for manual refreshes

permissions:
  contents: write   # commit the latest news.json (keeps a last-good copy + history)
  pages: write      # publish to GitHub Pages
  id-token: write

concurrency:
  group: build-feed
  cancel-in-progress: false

jobs:
  build:
    runs-on: ubuntu-latest
    environment:
      name: github-pages
      url: ${{ steps.deploy.outputs.page_url || steps.deploy2.outputs.page_url || steps.deploy3.outputs.page_url }}
    steps:
      - name: Check out repository
        uses: actions/checkout@v6

      - name: Check required files
        run: |
          missing=0
          for f in build_feed.py config.json requirements.txt; do
            if [ ! -f "$f" ]; then
              echo "::error title=Missing file::$f is not at the top level of the repository. Upload it next to README.md (not inside a subfolder)."
              missing=1
            fi
          done
          exit $missing

      - name: Set up Python
        uses: actions/setup-python@v6
        with:
          python-version: "3.12"

      - name: Install dependencies
        run: pip install -r requirements.txt

      - name: Build news.json
        run: python build_feed.py

      - name: Build mentions.json (In the News)
        # A problem here never blocks the neighborhood feed.
        continue-on-error: true
        run: |
          if [ -f build_mentions.py ]; then python build_mentions.py; else echo "build_mentions.py not uploaded yet; skipping."; fi

      - name: Save news.json to the repository
        # A failed save never blocks publishing: the site still gets the fresh feed below.
        continue-on-error: true
        run: |
          git config user.name  "news-feed-bot"
          git config user.email "news-feed-bot@users.noreply.github.com"
          cp docs/news.json /tmp/new.json
          [ -f docs/mentions.json ] && cp docs/mentions.json /tmp/mentions.json
          # Ignore the timestamp so we only commit real changes.
          same() { git show "HEAD:$1" >/tmp/prev.json 2>/dev/null && [ -f "$2" ] && \
                   diff -q <(jq 'del(.generated_at)' /tmp/prev.json) <(jq 'del(.generated_at)' "$2") >/dev/null; }
          if same docs/news.json /tmp/new.json && { [ ! -f /tmp/mentions.json ] || same docs/mentions.json /tmp/mentions.json; }; then
            echo "No content changes."
            exit 0
          fi
          for attempt in 1 2 3; do
            # Catch up with any commits made while this run was going (e.g. you edited a file).
            git fetch origin "$GITHUB_REF_NAME" && git reset --hard "origin/$GITHUB_REF_NAME"
            cp /tmp/new.json docs/news.json
            git add docs/news.json
            # mentions.json is an archive: saving it keeps stories found earlier, even after Google stops listing them.
            if [ -f /tmp/mentions.json ]; then cp /tmp/mentions.json docs/mentions.json; git add docs/mentions.json; fi
            git diff --cached --quiet && { echo "Nothing to commit."; exit 0; }
            git commit -m "Update news feed $(date -u +'%Y-%m-%d %H:%M UTC')"
            if git push 2>/tmp/push.log; then echo "Saved."; exit 0; fi
            cat /tmp/push.log
            if grep -qiE "403|denied|not permitted" /tmp/push.log; then
              echo "::warning title=Could not save news.json::GitHub refused permission. Go to Settings → Actions → General → Workflow permissions, choose 'Read and write permissions', and save. The site was still updated."
              exit 1
            fi
            sleep $((attempt * 5))
          done
          echo "::warning title=Could not save news.json::The repository kept changing during this run. The site was still updated; the next run will save normally."
          exit 1

      - name: Restore the fresh feed for publishing
        run: |
          if [ -f /tmp/new.json ]; then cp /tmp/new.json docs/news.json; fi
          if [ -f /tmp/mentions.json ]; then cp /tmp/mentions.json docs/mentions.json; fi

      - name: Configure Pages
        uses: actions/configure-pages@v6

      - name: Upload site
        uses: actions/upload-pages-artifact@v5
        with:
          path: docs

      - name: Publish to GitHub Pages
        id: deploy
        # GitHub Pages sometimes answers "Deployment failed, try again later." Wait and try again twice.
        continue-on-error: true
        uses: actions/deploy-pages@v5

      - name: Wait before retrying the publish
        if: steps.deploy.outcome == 'failure'
        run: sleep 90

      - name: Publish to GitHub Pages (second try)
        id: deploy2
        if: steps.deploy.outcome == 'failure'
        continue-on-error: true
        uses: actions/deploy-pages@v5

      - name: Wait before the last try
        if: steps.deploy.outcome == 'failure' && steps.deploy2.outcome == 'failure'
        run: sleep 180

      - name: Publish to GitHub Pages (last try)
        id: deploy3
        if: steps.deploy.outcome == 'failure' && steps.deploy2.outcome == 'failure'
        uses: actions/deploy-pages@v5
