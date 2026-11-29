# Step cheat sheet

A workflow is a list of steps. Each step starts with `-` and one action.
**Put selectors in quotes**, always: `click: "#login"`.

```yaml
name: My automation
settings:
  timeout: 30                # seconds to wait for elements (default 30)
  human_delay: [0.5, 1.5]    # random pause after every step (optional)
  attempts: 1                # re-run the whole workflow in a new browser if it fails
  timezone: "Asia/Kolkata"   # optional;  also: locale: "en-US", viewport: [1366, 768]
vars:                        # your own variables / lists
  term: "playwright"
  names: ["Ann", "Raj", "Li"]
steps:
  - open: "https://example.com"
```

## Finding an element
| Write | Meaning |
|---|---|
| `"#login"` / `".btn"` / `"button"` | CSS selector (id / class / tag) |
| `"text=Sign in"` | element showing that text |
| `"xpath=//a[@id='x']"` | XPath |
| `{text: "Sign in"}` | by visible text (add `exact: true` for exact match) |
| `{label: "Email"}` | input by its label |
| `{placeholder: "Search"}` | input by its grey hint text |
| `{role: button, name: "Login"}` | by role and name |
| `{selector: ".item", nth: 3}` | the 3rd match (counts from 1; default is the first) |

Tip: `playwright codegen https://your-site.com` records your clicks and shows the selectors.

## Actions

**Pages and tabs**
| Step | Example |
|---|---|
| open (this tab) | `- open: "https://site.com"` |
| new_tab | `- new_tab: {url: "https://site.com", name: shop}` |
| open a link in a new tab | `- open_link: ".product a"` |
| click that opens a tab | `- click: {selector: "a.ext", new_tab: true, name: popup}` |
| switch_tab | `- switch_tab: 2` or `shop` or `last` or `{title_contains: "Cart"}` or `{url_contains: "/cart"}` |
| close_tab | `- close_tab` (returns to previous tab) or `- close_tab: shop` |
| back / forward / reload | `- back` |

**Clicking and typing**
| Step | Example |
|---|---|
| click | `- click: "#go"`   (also `double: true`, `right: true`, `force: true`) |
| type | `- type: {selector: "#q", value: "{{ term }}", submit: true}`  (`slow: true` = human typing, `append: true` = keep existing text) |
| paste | `- paste: "#q"`  types what you last copied (`{selector: "#q", var: other_var}` for another variable) |
| press a key | `- press: "Enter"` or `- press: "Control+A"` |
| hover | `- hover: ".menu"` |
| dropdown | `- select: {selector: "#size", value: "Large"}` |
| checkbox | `- check: "#agree"` / `- uncheck: "#agree"` |
| scroll | `- scroll: bottom` / `top` / `500` / `{to: "#footer"}` / `{direction: down, times: 5, pause: 1.5}` |
| upload a file | `- upload: {selector: "input[type=file]", file: "data/cv.pdf"}` |
| download | `- download: {selector: "a.export", file: "report.pdf"}` |

**Waiting**
| Step | Example |
|---|---|
| fixed wait | `- wait: 3` or `- wait: 2-5` (random) |
| wait for element | `- wait_for: "#results"` / `{text: "Done", timeout: 60}` / `{selector: ".spinner", gone: true}` |
| wait for address | `- wait_for: {url_contains: "/dashboard"}` |
| wait for network | `- wait_for: {network_idle: true}` |

(Clicking and typing already wait for the element automatically.)

**Reading and saving data**
| Step | Example |
|---|---|
| extract one value | `- extract: {selector: ".price", as: price}` |
| extract a list | `- extract: {selector: ".title", all: true, as: titles}` |
| extract a table of fields | `- extract: {selector: ".card", as: items, fields: {name: "h2", price: ".price", link: "a@href", img: "img@src"}}` |
| what to read | add `what: text` (default) / `href` / `src` / `value` / `html` / any attribute name |
| copy | `- copy: ".code"` (saves to `clipboard`) or `{selector: ".code", as: myvar}` |
| set variables | `- set: {count: 0, status: "ok"}` |
| add to a list | `- add: {to: results, value: {name: "{{ item }}", price: "{{ price }}"}}` |
| load a file | `- load: {file: data/names.txt, as: names}` (.txt = one item per line, .csv, .json) |
| save | `- save: {var: results, file: out.csv}` (.csv / .json / .txt, `append: true` for csv/txt) |
| screenshot | `- screenshot: shot.png` or `{file: shot.png, full_page: true}` |
| run JavaScript | `- js: {code: "document.title", as: t}` |
| print | `- log: "price is {{ price }}"` |

**Logic**
```yaml
- for_each:                       # run steps for every item of a list
    list: names                   # a variable name (or "{{ names }}")
    as: name                      # each item is {{ name }}; {{ index }} counts from 1
    limit: 10                     # optional
    continue_on_error: true       # optional: skip items that fail
    steps:
      - paste: ...

- repeat: {times: 3, steps: [...]}          # {{ index }} = 1, 2, 3

- if:
    exists: ".error"              # or: not_exists, page_contains: "text", equals: [a, b],
    wait: 3                       #     not_equals, contains: [text, part], empty, not_empty
    then:
      - log: "found an error"
    else:
      - log: "all good"

- stop: "done early"              # end the workflow successfully
- break                           # leave the current loop
- fail: "something is wrong"      # fail on purpose
```

## Options for ANY step
```yaml
- click: "#maybe-popup"
  optional: true        # if it fails, skip it and carry on (cookie banners, popups)
  retries: 2            # try again up to 2 more times
  timeout: 5            # give up after 5 seconds instead of the default
  wait_after: 1-3       # pause after this step
```

## Variables
- `{{ price }}` a variable, `{{ item.name }}` a field, `{{ names.1 }}` first list item (counts from 1)
- `{{ env.SITE_PASSWORD }}` a GitHub secret (add it under Settings > Secrets and variables > Actions)
- `{{ page.url }}` / `{{ page.title }}` the current tab
- `{{ clipboard }}` what `copy` last saved
