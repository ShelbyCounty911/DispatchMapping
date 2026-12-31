"""Write independent, static workflow summaries for a web server."""

import datetime
import html
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


def report_directory(config: dict, config_path: Path) -> Path | None:
    """Determine the report directory based on the configuration."""
    settings = config.get("reporting")
    if settings is None:
        settings = {}
    if not isinstance(settings, dict):
        raise ValueError("reporting must be a mapping")
    destination = settings.get("directory")
    if destination is None:
        return None
    if not isinstance(destination, str) or not destination.strip():
        raise ValueError("reporting.directory must be a non-empty path or null")
    path = Path(destination).expanduser()
    return path if path.is_absolute() else config_path.parent / path


def _write_atomic(path: Path, content: str) -> None:
    """Write content to a file atomically, retrying on Windows sharing conflicts."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False,
            prefix=f".{path.name}.", suffix=".tmp",
        ) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        # Windows can briefly lock the shared index during concurrent replacements.
        for attempt in range(20):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.1)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def format_duration(seconds: float) -> str:
    """Format seconds using its two largest units, e.g. '1 hour and 5 minutes'."""
    total = int(round(seconds))
    days, remainder = divmod(total, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)

    def unit(value: int, name: str) -> str:
        return f"{value} {name}{'' if value == 1 else 's'}"

    if days:
        return f"{unit(days, 'day')} and {unit(hours, 'hour')}"
    if hours:
        return f"{unit(hours, 'hour')} and {unit(minutes, 'minute')}"
    if minutes:
        return f"{unit(minutes, 'minute')} and {unit(secs, 'second')}"
    return unit(secs, "second")


TITLES = {"locators": "Locators", "vtpks": "Vector tile packages"}
ICONS = {"success": "\u2713", "warning": "!", "failure": "\u2715"}
CARD_START, CARD_END = "<!--card-->", "<!--/card-->"

STYLE = """
* { box-sizing: border-box; }
body { margin: 0; padding: 2.5rem; color: #17212b; background-color: #e8ecef;
  background-image: linear-gradient(#dfe4e8 1px, transparent 1px),
    linear-gradient(90deg, #dfe4e8 1px, transparent 1px);
  background-size: 3.4rem 3.4rem;
  font: 15px/1.5 Inter, system-ui, "Segoe UI", sans-serif; }
h1 { margin: 0; font-size: 2.5rem; line-height: 1.2; }
.note { max-width: 38rem; margin: .5rem 0 1.5rem; color: #55616d; font-size: .9rem; }
.cards { display: grid; gap: 1.25rem; align-items: start; max-width: 75rem;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 30rem), 1fr)); }
.card { background: #fbfcfd; border: 1px solid #c8d0d7; border-radius: 4px;
  border-left: 5px solid #8a949e; overflow-wrap: anywhere; }
.card.success { border-left-color: #1b6b3a; }
.card.warning { border-left-color: #8a5500; }
.card.failure { border-left-color: #b0221c; }
header { display: flex; flex-wrap: wrap; gap: .5rem; align-items: baseline;
  justify-content: space-between; padding: .6rem 1.1rem;
  border-bottom: 1px solid #c8d0d7; }
h2 { margin: 0; font-size: 1.25rem; }
h2 a { color: inherit; text-underline-offset: .3rem;
  text-decoration-color: #9aa5af; }
.ago, .meta { color: #55616d; font-size: .9rem; }
.body { padding: .75rem 1.1rem 1.25rem; }
.status { margin: 0 0 .75rem; font-size: 1.35rem; color: #55616d; }
.meta { margin: 0 0 1.5rem; }
h3 { margin: 0; padding-bottom: .25rem; font-size: 1rem;
  border-bottom: 1px solid #c8d0d7; }
ul { list-style: none; margin: 0; padding: 0; }
li { display: flex; gap: .6rem; padding: .55rem .6rem;
  border-bottom: 1px solid #c8d0d7; }
li:last-child { border-bottom: 0; }
li.warning { background: #f2eee6; }
li.failure { background: #f4e6e7; }
strong.success, li.success strong { color: #1b6b3a; }
strong.warning, li.warning strong { color: #8a5500; }
strong.failure, li.failure strong { color: #b0221c; }
.icon { display: inline-flex; flex: none; align-items: center;
  justify-content: center; width: 1.5em; height: 1.5em; border-radius: 50%;
  color: white; font: bold .68em/1 system-ui, sans-serif; }
li .icon { margin-top: .3em; }
strong .icon { margin-right: .35rem; vertical-align: .12em; }
.icon.success { background: #1b6b3a; }
.icon.warning { background: #8a5500; }
.icon.failure { background: #b0221c; }
@media (max-width: 40rem) { body { padding: 1rem; } h1 { font-size: 1.8rem; } }
"""

# Ages are worked out in the browser so they stay correct after the run ends
SCRIPT = """
function showAges() {
  for (const t of document.querySelectorAll("time")) {
    const minutes = Math.floor((Date.now() - Date.parse(t.dateTime)) / 60000);
    let value = minutes, unit = "minute";
    if (minutes >= 2880) { value = Math.floor(minutes / 1440); unit = "day"; }
    else if (minutes >= 60) { value = Math.floor(minutes / 60); unit = "hour"; }
    t.textContent = minutes < 1 ? "just now"
      : value + " " + unit + (value === 1 ? "" : "s") + " ago";
  }
}
showAges();
setInterval(showAges, 60000);
"""


def _page(title: str, body: str) -> str:
    """Generate a complete HTML page with the given title and body."""
    # The refresh picks up newer runs on a dashboard that is left open
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="300">
<title>{html.escape(title)}</title>
<style>{STYLE}</style></head>
<body><main>{body}</main><script>{SCRIPT}</script></body></html>
"""


def _icon(status: str) -> str:
    """Return the HTML for an icon representing the given status."""
    return f'<span class="icon {status}" aria-hidden="true">{ICONS[status]}</span>'


def _card(workflow: str, status: str | None, ago: str, content: str) -> str:
    """Return the HTML for a card representing a workflow's status."""
    title = html.escape(TITLES.get(workflow, workflow.title()))
    return (
        f'{CARD_START}<section class="card {status or ""}"><header>'
        f'<h2><a href="{html.escape(workflow)}.html">{title}</a></h2>'
        f'<span class="ago">{ago}</span></header>'
        f'<div class="body">{content}</div></section>{CARD_END}'
    )


def _read_card(directory: Path, workflow: str) -> str:
    """Return the HTML for a workflow's card, or a placeholder if it has none."""
    path = directory / f"{workflow}.html"
    page = ""
    for attempt in range(20):
        try:
            page = path.read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            page = ""
            break
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.1)
    start, end = page.find(CARD_START), page.find(CARD_END)
    if start < 0 or end < 0:
        return _card(workflow, None, "", "<p>No completed run recorded yet.</p>")
    return page[start:end + len(CARD_END)]


def _write_index(directory: Path) -> None:
    """Write the index page for all workflows in the given directory."""
    def read_cards():
        return "".join(_read_card(directory, workflow) for workflow in TITLES)

    while True:
        cards = read_cards()
        _write_atomic(directory / "index.html", _page(
            "Dispatch mapping status",
            "<h1>Dispatch mapping status</h1>"
            '<p class="note">Check each run\'s completion time; an old summary may '
            "indicate a missed run. This page does not monitor running or "
            "terminated jobs.</p>"
            f'<div class="cards">{cards}</div>',
        ))
        # The other workflow may have finished while the index was being written
        if read_cards() == cards:
            return


class RunReport:
    def __init__(self, directory: Path | None, workflow: str, mode: str):
        """Initialize a report for the given workflow and mode in the specified directory."""
        self.directory = directory
        self.workflow = workflow
        self.mode = mode
        self.started = datetime.datetime.now().astimezone()
        self.clock = time.monotonic()
        self.steps: list[tuple[str, str, str]] = []

    def record(self, name: str, status: str, detail: str = "") -> None:
        """Record the status and detail for a specific step in the workflow."""
        self.steps.append((name, status, detail))

    @contextmanager
    def step(self, name: str):
        """Context manager for a workflow step, automatically recording success or failure."""
        try:
            yield
        except Exception:
            self.record(name, "failure", "See the process output for details.")
            raise
        else:
            self.record(name, "success")

    def __enter__(self):
        """Enter the runtime context related to this report."""
        return self

    def __exit__(self, exc_type, _exc, _tb):
        """Exit the runtime context, recording workflow failure if an exception occurred, and write the report."""
        if exc_type is not None and not any(s == "failure" for _, s, _ in self.steps):
            self.record("Workflow", "failure", "See the process output for details.")
        if self.directory is None:
            return False
        try:
            self._write()
        except Exception as report_error:
            print(f"Failed to write workflow report: {report_error}", file=sys.stderr)
            if exc_type is None:
                raise
        return False

    def _write(self) -> None:
        """Write the workflow report to the appropriate HTML file."""
        directory = self.directory
        if directory is None:
            raise ValueError("A reporting directory is required.")
        finished = datetime.datetime.now().astimezone()
        status = "success"
        if any(s == "failure" for _, s, _ in self.steps):
            status = "failure"
        elif any(s == "warning" for _, s, _ in self.steps):
            status = "warning"
        rows = "".join(
            f'<li class="{state}">{_icon(state)}<span>'
            f"<strong>{state.title()}</strong>: {html.escape(name)}"
            f"{' - ' + html.escape(detail) if detail else ''}</span></li>"
            for name, state, detail in self.steps
        )
        completed = finished.isoformat(timespec="seconds")
        content = (
            f'<p class="status">Status: <strong class="{status}">'
            f"{_icon(status)}{status.title()}</strong></p>"
            f'<p class="meta">Mode: {html.escape(self.mode)}<br>'
            f"Started: {self.started.isoformat(timespec='seconds')}<br>"
            f"Completed: {completed}<br>"
            f"Duration: {format_duration(time.monotonic() - self.clock)}</p>"
            f"<h3>Steps</h3><ul>{rows}</ul>"
        )
        # The text inside <time> is what shows if the browser blocks scripts
        ago = (f'Completed <time datetime="{completed}">'
               f"{finished.strftime('%Y-%m-%d %H:%M')}</time>")
        card = _card(self.workflow, status, ago, content)
        directory.mkdir(parents=True, exist_ok=True)
        _write_atomic(
            directory / f"{self.workflow}.html",
            _page(TITLES.get(self.workflow, self.workflow.title()),
                  f'<div class="cards">{card}</div>'),
        )
        _write_index(directory)
