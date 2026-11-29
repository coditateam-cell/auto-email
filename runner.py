#!/usr/bin/env python3
"""
runner.py - a no-code browser automation engine (Playwright).

You write the automation as simple steps in a .yml file. You never edit this file.

    python runner.py workflows/main.yml          run a workflow
    python runner.py --check workflows/main.yml  only check for typos (no browser)
    HEADLESS=0 python runner.py ...              watch the browser (Mac/Linux)
    set HEADLESS=0 && python runner.py ...       watch the browser (Windows cmd)

Every run starts a brand-new browser: no cookies, no history, no cache.
"""
import contextlib
import csv
import difflib
import json
import os
import random
import re
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import yaml
from playwright.sync_api import sync_playwright

OUT = Path("output")
TEMPLATE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
OPTIONS = {"optional", "retries", "wait_after", "timeout", "note"}       # work on any step
NO_VALUE = {"back", "forward", "reload", "close_tab", "new_tab", "stop", "break", "fail"}
LOC_KEYS = ("selector", "role", "label", "placeholder", "text")


class ConfigError(Exception): pass          # mistake in the .yml file
class StepError(Exception):                 # a step failed while running
    numbered = False
class StopWorkflow(Exception): pass         # "stop" step: finish early, successfully
class BreakLoop(Exception): pass            # "break" step: leave the current loop


def log(msg):
    print(f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}", flush=True)


def short(v, n=90):
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    s = s.replace("\n", " ")
    return s if len(s) <= n else s[: n - 3] + "..."


def need(p, *keys):
    if not isinstance(p, dict):
        raise StepError(f"needs options like {{{', '.join(k + ': ...' for k in keys)}}}")
    for k in keys:
        if k not in p:
            raise StepError(f"missing option '{k}'")
    return p


class Runner:
    def __init__(self, spec, context, page, secrets):
        st = spec.get("settings") or {}
        self.context, self.page, self.secrets = context, page, secrets
        self.default_timeout = float(st.get("timeout", 30))
        self.human = st.get("human_delay")
        self.vars = dict(spec.get("vars") or {})
        self.vars.setdefault("clipboard", "")
        self.tabs = {"main": page}
        self.history = []
        self.cur = ""
        context.on("dialog", lambda d: d.accept())      # auto-accept alert/confirm popups

    # ------------------------------------------------------------ variables
    def lookup(self, expr):
        parts = expr.split(".")
        if parts[0] == "env":
            key = ".".join(parts[1:])
            val = self.secrets.get(key, os.environ.get(key))
            if val is None:
                raise StepError(f"secret '{key}' is not set (GitHub: Settings > Secrets and variables > Actions)")
            return val
        if parts[0] == "page" and len(parts) == 2 and parts[1] in ("url", "title"):
            return self.page.url if parts[1] == "url" else self.page.title()
        cur = self.vars
        for part in parts:
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list) and part.isdigit() and 1 <= int(part) <= len(cur):
                cur = cur[int(part) - 1]                  # lists count from 1
            else:
                raise StepError(f"unknown variable '{expr}' (known: {', '.join(self.vars) or 'none'})")
        return cur

    def fill(self, v, skip=()):
        if isinstance(v, str):
            m = TEMPLATE.fullmatch(v.strip())
            if m:                                         # "{{ x }}" alone keeps lists/numbers as they are
                return self.lookup(m.group(1))
            return TEMPLATE.sub(lambda m: str(self.lookup(m.group(1))), v)
        if isinstance(v, list):
            return [self.fill(x) for x in v]
        if isinstance(v, dict):
            return {k: (x if k in skip else self.fill(x)) for k, x in v.items()}
        return v

    # ------------------------------------------------------------ finding elements
    def base(self, p):
        pg = self.page
        if isinstance(p, str):
            return pg.locator(p)
        if not isinstance(p, dict):
            raise StepError("which element? give a selector")
        if "selector" in p: return pg.locator(p["selector"])
        if "role" in p: return pg.get_by_role(p["role"], name=p.get("name"))
        if "label" in p: return pg.get_by_label(p["label"])
        if "placeholder" in p: return pg.get_by_placeholder(p["placeholder"])
        if "text" in p: return pg.get_by_text(str(p["text"]), exact=bool(p.get("exact")))
        raise StepError("which element? use selector / text / label / placeholder / role")

    def one(self, p):                                     # first match (or nth, counting from 1)
        loc = self.base(p)
        n = p.get("nth") if isinstance(p, dict) else None
        return loc.nth(int(n) - 1) if n else loc.first

    def exists(self, p, wait=None):
        loc = self.one(p)
        if wait:
            try:
                loc.wait_for(state="visible", timeout=float(wait) * 1000)
                return True
            except Exception:
                return False
        return loc.count() > 0

    # ------------------------------------------------------------ running steps
    def run_steps(self, steps, base=""):
        for i, step in enumerate(steps, 1):
            self.run_step(step, f"{base}{i}")

    @contextlib.contextmanager
    def step_timeout(self, secs):
        if not secs:
            yield
            return
        self.context.set_default_timeout(float(secs) * 1000)
        try:
            yield
        finally:
            self.context.set_default_timeout(self.default_timeout * 1000)

    @staticmethod
    def explain(e):
        if isinstance(e, KeyError):
            return f"missing option {e}"
        lines = [l.strip() for l in str(e).strip().splitlines() if l.strip()]
        out = lines[0] if lines else e.__class__.__name__
        hint = next((l for l in lines[1:] if "waiting for" in l), None)
        return f"{out} ({hint.lstrip('- ')})" if hint else out

    def run_step(self, step, num):
        action = next(k for k in step if k not in OPTIONS)
        raw = step[action]
        opts = {k: v for k, v in step.items() if k in OPTIONS}
        log(f"[{num}] {action}" + (f": {short(raw)}" if raw is not None else ""))
        tries = int(opts.get("retries", 0)) + 1
        for t in range(1, tries + 1):
            try:
                self.cur = num
                params = self.fill(raw, skip=("steps", "then", "else"))
                with self.step_timeout(opts.get("timeout")):
                    getattr(self, "do_" + action)(params)
                break
            except (StopWorkflow, BreakLoop):
                raise
            except Exception as e:
                nested = isinstance(e, StepError) and e.numbered
                if not nested and t < tries:
                    log(f"    retry {t}/{tries - 1}: {self.explain(e)}")
                    time.sleep(1)
                    continue
                if opts.get("optional"):
                    log(f"    skipped (optional): {self.explain(e)}")
                    break
                if nested:
                    raise
                err = StepError(f"Step {num} ({action}): {self.explain(e)}")
                err.numbered = True
                raise err from e
        self.sleep(opts.get("wait_after"))
        self.sleep(self.human)

    def sleep(self, spec):
        if spec in (None, False, 0):
            return
        if isinstance(spec, (list, tuple)):
            t = random.uniform(float(spec[0]), float(spec[1]))
        elif isinstance(spec, str) and "-" in spec:
            a, b = spec.split("-", 1)
            t = random.uniform(float(a), float(b))
        else:
            t = float(spec)
        time.sleep(t)

    # ------------------------------------------------------------ tabs & navigation
    @staticmethod
    def url(u):
        u = str(u).strip()
        return u if "://" in u or u.startswith("about:") else "https://" + u

    def _activate(self, pg):
        if self.page is not pg and not self.page.is_closed():
            self.history.append(self.page)
        self.page = pg
        pg.bring_to_front()

    def _adopt(self, pg, name=None):
        pg.wait_for_load_state("domcontentloaded")
        self.tabs[name or f"tab{len(self.tabs) + 1}"] = pg
        self._activate(pg)

    def do_open(self, p):
        self.page.goto(self.url(p if isinstance(p, str) else need(p, "url")["url"]))

    def do_new_tab(self, p):
        url = p if isinstance(p, str) else (p or {}).get("url")
        name = None if isinstance(p, str) else (p or {}).get("name")
        pg = self.context.new_page()
        if url:
            pg.goto(self.url(url))
        self._adopt(pg, name)

    def do_open_link(self, p):
        """Open the link found by the selector in a NEW tab and switch to it."""
        href = self.one(p).evaluate("e => e.href || ''")
        if not href:
            raise StepError("that element has no link (href)")
        self.do_new_tab({"url": href, "name": p.get("name") if isinstance(p, dict) else None})

    def do_switch_tab(self, p):
        pages = [x for x in self.context.pages if not x.is_closed()]
        if isinstance(p, str) and p.isdigit():
            p = int(p)
        target = None
        if isinstance(p, int):
            target = pages[p - 1] if 1 <= p <= len(pages) else None
        elif p == "last": target = pages[-1]
        elif p == "first": target = pages[0]
        elif isinstance(p, str): target = self.tabs.get(p)
        elif isinstance(p, dict):
            for pg in pages:
                if "url_contains" in p and p["url_contains"] in pg.url: target = pg; break
                if "title_contains" in p and p["title_contains"].lower() in pg.title().lower(): target = pg; break
        if target is None or target.is_closed():
            raise StepError(f"no such tab: {p} (open tabs: {len(pages)})")
        self._activate(target)

    def do_close_tab(self, p):
        target = self.tabs.get(p) if isinstance(p, str) else self.page
        if target is None or target.is_closed():
            raise StepError(f"no such tab: {p}")
        was_current = target is self.page
        target.close()
        if was_current:
            alive = [x for x in self.context.pages if not x.is_closed()]
            if not alive:
                raise StepError("you closed the last tab")
            self.page = next((h for h in reversed(self.history) if not h.is_closed()), alive[-1])
            self.page.bring_to_front()

    def do_back(self, p): self.page.go_back()
    def do_forward(self, p): self.page.go_forward()
    def do_reload(self, p): self.page.reload()

    # ------------------------------------------------------------ interacting
    def do_click(self, p):
        loc = self.one(p)
        d = p if isinstance(p, dict) else {}
        def go():
            if d.get("double"): loc.dblclick()
            else: loc.click(button="right" if d.get("right") else "left", force=bool(d.get("force")))
        if d.get("new_tab"):                              # this click opens a new tab: grab it and switch
            with self.context.expect_page() as info:
                go()
            self._adopt(info.value, d.get("name"))
        else:
            go()

    def do_hover(self, p): self.one(p).hover()
    def do_check(self, p): self.one(p).check()
    def do_uncheck(self, p): self.one(p).uncheck()

    def do_type(self, p):
        need(p, "value")
        loc, value = self.one(p), str(p["value"])
        if p.get("slow") or p.get("append"):
            loc.click()
            if not p.get("append"):
                loc.fill("")
            loc.press_sequentially(value, delay=random.randint(60, 140) if p.get("slow") else 0)
        else:
            loc.fill(value)
        if p.get("submit"):
            loc.press("Enter")

    def do_paste(self, p):
        val = self.lookup(p.get("var", "clipboard") if isinstance(p, dict) else "clipboard")
        loc = self.one(p)
        loc.fill(str(val))
        if isinstance(p, dict) and p.get("submit"):
            loc.press("Enter")

    def do_press(self, p):
        if isinstance(p, dict): self.one(p).press(need(p, "key")["key"])
        else: self.page.keyboard.press(str(p))

    def do_select(self, p):
        self.one(need(p, "value")).select_option(str(p["value"]))

    def do_scroll(self, p):
        d = p if isinstance(p, dict) else ({"direction": p} if isinstance(p, str) else {"amount": p})
        if "to" in d:
            self.page.locator(d["to"]).first.scroll_into_view_if_needed()
            return
        for _ in range(int(d.get("times", 1))):
            way, amt = d.get("direction", "down"), int(d.get("amount", 800))
            if way == "bottom": self.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            elif way == "top": self.page.evaluate("window.scrollTo(0, 0)")
            else: self.page.mouse.wheel(0, -amt if way == "up" else amt)
            time.sleep(float(d.get("pause", 0.5)))

    def do_upload(self, p):
        self.one(need(p, "file")).set_input_files(p["file"])

    def do_download(self, p):
        need(p, "file")
        OUT.mkdir(exist_ok=True)
        with self.page.expect_download() as info:
            self.one(p).click()
        info.value.save_as(str(OUT / p["file"]))

    # ------------------------------------------------------------ waiting
    def do_wait(self, p): self.sleep(p)

    def do_wait_for(self, p):
        ms = float(p.get("timeout", self.default_timeout)) * 1000 if isinstance(p, dict) else None
        if isinstance(p, dict) and "url_contains" in p:
            self.page.wait_for_url(lambda u: p["url_contains"] in u, timeout=ms)
        elif isinstance(p, dict) and p.get("network_idle"):
            self.page.wait_for_load_state("networkidle", timeout=ms)
        else:
            gone = isinstance(p, dict) and p.get("gone")
            self.one(p).wait_for(state="hidden" if gone else "visible", timeout=ms)

    # ------------------------------------------------------------ data
    def read(self, loc, what="text"):
        if what == "text": return loc.inner_text().strip()
        if what == "value": return loc.input_value()
        if what == "html": return loc.inner_html()
        if what in ("href", "src"): return loc.evaluate(f"e => e.{what} || ''")
        return loc.get_attribute(what) or ""

    def read_field(self, el, spec):
        sel, attr = spec, "text"
        m = re.fullmatch(r"(.*?)@([\w:-]+)", spec)        # "a@href" = the href of <a>
        if m:
            sel, attr = m.group(1), m.group(2)
        target = el.locator(sel).first if sel else el
        if sel and target.count() == 0:
            return ""
        return self.read(target, attr)

    def do_extract(self, p):
        need(p, "as")
        base, what, limit = self.base(p), p.get("what", "text"), p.get("limit")
        if p.get("fields") or p.get("all"):
            try:
                base.first.wait_for(state="attached")
            except Exception:
                if not p.get("allow_empty"):
                    raise
            els = base.all()
            if limit:
                els = els[: int(limit)]
            if p.get("fields"):
                value = [{k: self.read_field(el, s) for k, s in p["fields"].items()} for el in els]
            else:
                value = [self.read(el, what) for el in els]
        else:
            value = self.read(self.one(p), what)
        self.vars[p["as"]] = value
        log(f"    {p['as']} = " + (f"{len(value)} items" if isinstance(value, list) else short(value, 60)))

    def do_copy(self, p):
        d = p if isinstance(p, dict) else {}
        val = self.read(self.one(p), d.get("what", "text"))
        self.vars[d.get("as", "clipboard")] = val
        log(f"    copied: {short(val, 60)}")

    def do_set(self, p):
        for k, v in need(p, *([] if isinstance(p, dict) else ["name"])).items():
            self.vars[k] = v

    def do_add(self, p):
        need(p, "to", "value")
        lst = self.vars.setdefault(p["to"], [])
        if not isinstance(lst, list):
            raise StepError(f"'{p['to']}' is not a list")
        lst.append(p["value"])

    def do_load(self, p):
        need(p, "file", "as")
        f = Path(p["file"])
        if not f.exists():
            raise StepError(f"file not found: {f}")
        if f.suffix.lower() == ".csv":
            with open(f, newline="", encoding="utf-8-sig") as fh:
                self.vars[p["as"]] = list(csv.DictReader(fh))
        elif f.suffix.lower() == ".json":
            self.vars[p["as"]] = json.loads(f.read_text(encoding="utf-8"))
        else:
            self.vars[p["as"]] = [l.strip() for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
        log(f"    {p['as']} = {len(self.vars[p['as']])} items from {f}")

    def do_save(self, p):
        need(p, "file")
        data = self.lookup(p["var"]) if "var" in p else p.get("value", "")
        path = OUT / p["file"]
        path.parent.mkdir(parents=True, exist_ok=True)
        ext, append = path.suffix.lower(), bool(p.get("append"))
        if ext == ".json":
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        elif ext == ".csv":
            rows = data if isinstance(data, list) else [data]
            rows = [r if isinstance(r, dict) else {"value": r} for r in rows]
            fresh = not (append and path.exists() and path.stat().st_size)
            cols = list(dict.fromkeys(k for r in rows for k in r))
            with open(path, "a" if append else "w", newline="", encoding="utf-8-sig" if fresh else "utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=cols)
                if fresh: w.writeheader()
                w.writerows(rows)
        else:
            items = data if isinstance(data, list) else [data]
            lines = [x if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in items]
            with open(path, "a" if append else "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
        log(f"    saved {path}")

    def do_screenshot(self, p):
        d = p if isinstance(p, dict) else {}
        path = OUT / (p if isinstance(p, str) else d.get("file", "screenshot.png"))
        path.parent.mkdir(parents=True, exist_ok=True)
        if any(k in d for k in LOC_KEYS):
            self.one(d).screenshot(path=str(path))
        else:
            self.page.screenshot(path=str(path), full_page=bool(d.get("full_page")))

    def do_js(self, p):
        code = p if isinstance(p, str) else need(p, "code")["code"]
        res = self.page.evaluate(code)
        if isinstance(p, dict) and p.get("as"):
            self.vars[p["as"]] = res
        else:
            log(f"    -> {short(res)}")

    def do_log(self, p): log(f"    {p}")

    # ------------------------------------------------------------ logic
    def as_list(self, x):
        if isinstance(x, str) and x in self.vars:
            x = self.vars[x]
        if isinstance(x, str):
            x = [l.strip() for l in x.splitlines() if l.strip()]
        if not isinstance(x, list):
            raise StepError("for_each 'list' must be a list (a variable name, or {{ var }})")
        return x

    def do_for_each(self, p):
        need(p, "list", "steps")
        base, name = self.cur + ".", p.get("as", "item")
        for n, item in enumerate(self.as_list(p["list"]), 1):
            if p.get("limit") and n > int(p["limit"]):
                break
            self.vars[name], self.vars["index"] = item, n
            try:
                self.run_steps(p["steps"], base)
            except BreakLoop:
                break
            except StepError as e:
                if p.get("continue_on_error"):
                    log(f"    item {n} failed, continuing: {e}")
                    continue
                raise

    def do_repeat(self, p):
        need(p, "times", "steps")
        base = self.cur + "."
        for n in range(1, int(p["times"]) + 1):
            self.vars["index"] = n
            try:
                self.run_steps(p["steps"], base)
            except BreakLoop:
                break

    def do_if(self, p):
        base = self.cur + "."
        wait = p.get("wait")
        if "exists" in p: ok = self.exists(p["exists"], wait)
        elif "not_exists" in p: ok = not self.exists(p["not_exists"], wait)
        elif "page_contains" in p: ok = str(p["page_contains"]).lower() in self.page.inner_text("body").lower()
        elif "equals" in p: ok = str(p["equals"][0]) == str(p["equals"][1])
        elif "not_equals" in p: ok = str(p["not_equals"][0]) != str(p["not_equals"][1])
        elif "contains" in p: ok = str(p["contains"][1]).lower() in str(p["contains"][0]).lower()
        elif "empty" in p: ok = not p["empty"]
        elif "not_empty" in p: ok = bool(p["not_empty"])
        else:
            raise StepError("if needs one of: exists, not_exists, page_contains, equals, not_equals, contains, empty, not_empty")
        log(f"    condition is {'TRUE' if ok else 'FALSE'}")
        self.run_steps(p.get("then" if ok else "else", []), base)

    def do_stop(self, p): raise StopWorkflow(p or "")
    def do_break(self, p): raise BreakLoop()
    def do_fail(self, p): raise StepError(str(p or "fail step reached"))


ACTIONS = sorted(n[3:] for n in dir(Runner) if n.startswith("do_"))


def normalize(steps, base=""):
    """Check the steps for mistakes BEFORE a browser starts."""
    if not isinstance(steps, list) or not steps:
        raise ConfigError("the file needs a 'steps:' list with at least one step")
    out = []
    for i, st in enumerate(steps, 1):
        num = f"{base}{i}"
        if isinstance(st, str) and st in NO_VALUE:
            st = {st: None}
        if not isinstance(st, dict):
            raise ConfigError(f"Step {num}: write it like   - click: \"#button\"")
        acts = [k for k in st if k in ACTIONS]
        if len(acts) > 1:
            raise ConfigError(f"Step {num} has several actions ({', '.join(acts)}). Start each one with its own '-'")
        if not acts:
            bad = str(next((k for k in st if k not in OPTIONS), "?"))
            near = difflib.get_close_matches(bad, ACTIONS, n=1)
            raise ConfigError(f"Step {num}: unknown action '{bad}'. "
                              + (f"Did you mean '{near[0]}'?" if near else f"Valid actions: {', '.join(ACTIONS)}"))
        act, val = acts[0], st[acts[0]]
        if val is None and act not in NO_VALUE:
            raise ConfigError(f"Step {num} ({act}): nothing after '{act}:'. Selectors starting with # "
                              f"must be in quotes, e.g.  {act}: \"#id\"")
        if isinstance(val, dict):
            for key in ("steps", "then", "else"):
                if key in val:
                    val[key] = normalize(val[key], f"{num}.")
        out.append(st)
    return out


def load_spec(path):
    f = Path(path)
    if not f.exists():
        raise ConfigError(f"file not found: {path}")
    try:
        spec = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"{path} is not valid YAML: {e}")
    if not isinstance(spec, dict):
        raise ConfigError(f"{path}: should start with 'steps:'")
    spec["steps"] = normalize(spec.get("steps"))
    return spec


def get_secrets():
    try:
        return json.loads(os.environ.get("ALL_SECRETS") or "{}")   # GitHub passes all repo secrets here
    except ValueError:
        return {}


def log_ip(context):
    """Print the IP used this run. Uses a throwaway tab so it can never disturb your steps."""
    tmp = context.new_page()
    try:
        tmp.goto("https://api.ipify.org", timeout=15000)
        log(f"IP for this run: {tmp.inner_text('body')}")
    except Exception:
        log("(could not read the IP, continuing)")
    finally:
        tmp.close()


def run_file(path, pw):
    spec = load_spec(path)
    st, secrets, name = spec.get("settings") or {}, get_secrets(), Path(path).stem
    attempts = int(os.getenv("ATTEMPTS", st.get("attempts", 1)))
    OUT.mkdir(exist_ok=True)
    for n in range(1, attempts + 1):
        log(f"=== {name} (attempt {n}/{attempts}) ===")
        headless   = os.getenv("HEADLESS", "1") != "0"
        proxy      = os.getenv("PROXY_SERVER") or secrets.get("PROXY_SERVER")
        ext_dir    = os.getenv("EXTENSION_DIR", "").strip()
        ctx_args   = {"locale": st.get("locale", "en-US")}
        vp = st.get("viewport", [1366, 768])
        ctx_args["viewport"] = {"width": int(vp[0]), "height": int(vp[1])}
        if st.get("timezone"):
            ctx_args["timezone_id"] = st["timezone"]
        if proxy:
            ctx_args["proxy"] = {"server": proxy}

        if ext_dir:
            # Extensions only work with launch_persistent_context, not launch()+new_context().
            # ignore_default_args removes Playwright's built-in --disable-extensions flag.
            # --headless=new enables the new headless mode which supports extensions (no Xvfb needed).
            import tempfile, shutil as _shutil
            abs_ext       = str(Path(ext_dir).resolve())
            user_data_dir = tempfile.mkdtemp(prefix="pw_ext_")
            log(f"Loading extension from: {abs_ext}")
            ext_args = [
                f"--disable-extensions-except={abs_ext}",
                f"--load-extension={abs_ext}",
                "--headless=new",          # new headless mode supports extensions
            ]
            context = pw.chromium.launch_persistent_context(
                user_data_dir,
                headless=False,            # let --headless=new above handle headless
                args=ext_args,
                ignore_default_args=["--disable-extensions"],
                **ctx_args,
            )
            browser = None
        else:
            launch  = {"headless": headless}
            browser = pw.chromium.launch(**launch)
            context = browser.new_context(**ctx_args)

        context.set_default_timeout(float(st.get("timeout", 30)) * 1000)
        context.tracing.start(screenshots=True, snapshots=True)
        page   = context.new_page()
        runner = Runner(spec, context, page, secrets)
        started = time.time()
        try:
            log_ip(context)
            runner.run_steps(spec["steps"])
            context.tracing.stop()
            log(f"DONE in {time.time() - started:.0f}s")
            return True
        except StopWorkflow as e:
            context.tracing.stop()
            log(f"STOPPED by a 'stop' step. {e}")
            return True
        except Exception as e:
            log(f"FAILED: {e}")
            if not isinstance(e, StepError):
                traceback.print_exc()
            try:
                runner.page.screenshot(path=str(OUT / f"{name}-error.png"), full_page=True)
                context.tracing.stop(path=str(OUT / f"{name}-trace.zip"))
                log(f"saved output/{name}-error.png and output/{name}-trace.zip for debugging")
            except Exception:
                pass
            time.sleep(3)
        finally:
            context.close()
            if browser:
                browser.close()
            if ext_dir:
                _shutil.rmtree(user_data_dir, ignore_errors=True)
    return False


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    files = [a for a in argv if not a.startswith("--")] or ["workflows/main.yml"]
    try:
        if "--check" in argv:
            for f in files:
                n = len(load_spec(f)["steps"])
                print(f"OK  {f}  ({n} top-level steps, no typos found)")
            return 0
        for f in files:
            load_spec(f)                                   # check ALL files before opening any browser
        ok = True
        with sync_playwright() as pw:
            for f in files:
                ok = run_file(f, pw) and ok
        return 0 if ok else 1
    except ConfigError as e:
        print(f"\nPROBLEM IN YOUR WORKFLOW FILE:\n  {e}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
