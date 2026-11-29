# Easy browser automation (free): Playwright + GitHub Actions

You describe the automation as **simple steps in a text file**. You never write code.
Every run opens a brand-new browser on a brand-new GitHub machine (usually a new IP),
and you can schedule it as many times a day as you like.

```yaml
steps:
  - open: "https://quotes.toscrape.com"
  - extract: {selector: ".author", all: true, as: authors}
  - for_each:
      list: authors
      as: name
      steps:
        - new_tab: "https://www.google.com/search?q={{ name }}"
        - screenshot: "{{ name }}.png"
        - close_tab
```

## What is in the folder
| File | Purpose |
|---|---|
| `workflows/main.yml` | **Your automation.** This is what runs on the schedule. |
| `workflows/examples/` | Small examples: login, copy/paste between tabs, loop over a list file |
| `STEPS.md` | **Cheat sheet of every step** (click, tabs, wait, loops, if/else, save...) |
| `builder.html` | **Visual Step Builder** — open in any browser to pick steps from menus and export `.yml` |
| `runner.py` | The engine. You don't edit it. |
| `data/` | Put your own lists here (one item per line in a `.txt`, or `.csv`) |
| `.github/workflows/run.yml` | The schedule and machine setup |

## Set up (once)
1. Create a **public** GitHub repo. Unzip this folder and upload everything, keeping the
   folders. For the hidden folder, use **Add file > Create new file**, type
   `.github/workflows/run.yml` as the name and paste the file's contents. Or with git:
   ```bash
   git init && git add . && git commit -m "init"
   git branch -M main
   git remote add origin https://github.com/YOU/REPO.git && git push -u origin main
   ```
2. **Secrets** (passwords, API keys): Settings > Secrets and variables > Actions > New
   repository secret. A secret named `SITE_PASSWORD` is used in a workflow as
   `{{ env.SITE_PASSWORD }}`. No other setup needed.
3. Actions tab > "Browser automation" > **Run workflow**. The log prints every step and
   the IP used. Results (CSV, screenshots) appear at the bottom of the run under
   **Artifacts > results**.

## Write your own automation
1. Open `builder.html` in your browser to build steps visually and download a `.yml` file — or copy `workflows/main.yml` and edit it (use `STEPS.md` as the menu).
2. **Check for typos without opening a browser:** `python runner.py --check workflows/main.yml`
   (it even suggests the right word if you misspell an action).
3. **Try it on your PC and watch it:**
   ```bash
   pip install -r requirements.txt
   playwright install chromium
   HEADLESS=0 python runner.py workflows/main.yml      # Windows cmd: set HEADLESS=0 && python runner.py workflows/main.yml
   ```
4. Find selectors by recording yourself: `playwright codegen https://your-site.com`.
5. Run a different file on GitHub: Run workflow > type its path (e.g. `workflows/shop.yml`).

**Easiest way:** describe what you want in plain English (site, what to click, what to
type, what to save) and have Claude write the `.yml` for you. Paste it into `workflows/`.

## Change how often it runs
Edit the `cron` lines in `.github/workflows/run.yml` (UTC time):
`0 */6 * * *` every 6 hours, `0 3,9,15,21 * * *` four times a day, `*/30 * * * *` every 30 min
(5 minutes is the shortest allowed, and runs can start a few minutes late).

## Good to know
- **Errors are readable.** A failed step says which step and what it was waiting for, and
  saves `output/<name>-error.png` + a trace you can open at https://trace.playwright.dev
- **New IP per run, not per attempt.** `attempts: 2` re-runs in a new browser, but on the
  same machine (same IP). Avoid attempts above 1 for steps that post or buy something.
- **Public repo = public logs and artifacts.** Never `log` or screenshot private data. For
  private data use a private repo (GitHub gives 2,000 free minutes a month there).
- **60-day rule.** GitHub pauses scheduled runs in a public repo after 60 days with no
  activity in the repo. If runs stop, re-enable the workflow in the Actions tab or commit
  any small change.
- **Sites that block bots** often block datacenter IPs. Add a proxy as a secret named
  `PROXY_SERVER` (like `http://host:port`) or run the same file on your PC with a phone hotspot.
- Use it within GitHub's terms of service and the websites' rules (no spam or abuse).
