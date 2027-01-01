"""Offline layout checks for the shared citation UI. Requires Chrome or Chromium on PATH."""

import shutil
import subprocess
from html import escape
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

ASSETS = Path(__file__).resolve().parents[1] / "assets"

# Use a frame so even desktop browsers with a minimum window size exercise phone widths.
FIXTURE = """
<div id="container"><div id="chat-messages"><div class="message bot-message">
  <p>See <a id="answer"></a></p>
  <table><tr></tr></table>
  <a href="#" class="reference-link" style="position:fixed; left:1px; top:1px">[1]</a>
  <a href="#" class="reference-link" style="position:fixed; right:1px; bottom:1px">[1]</a>
</div></div></div>
"""
CHECKS = """
const url = "https://forrt.org/glossary/" + "%E5%87%BA%E7%89%88%E5%81%8F%E5%B7%AE".repeat(8);
const ref = {number: 1, title: "Publication bias", authors: "Example", year: 2026, text: url, url};
const answer = document.querySelector("#answer");
answer.href = answer.textContent = url;
answer.after(" ", url);  // Markdown can also leave a bare URL as text.
const card = document.querySelector(".bot-message");
card.append(renderSources([ref]));
const table = card.querySelector("table");
table.rows[0].innerHTML = "<td>Measurement</td>".repeat(20);
setupReferenceHandlers();

const failures = [];
function check(ok, label) {
  if (!ok) failures.push(label);
}
for (const [index, marker] of card.querySelectorAll(".reference-link").entries()) {
  const title = index === 0 ? url.repeat(3) : ref.title;
  marker.dataset.reference = JSON.stringify({...ref, title});
  marker.click();
  const tip = document.querySelector(".reference-tooltip");
  const {left, top, right, bottom} = tip.getBoundingClientRect();
  check(left >= 0 && top >= 0 && right <= document.documentElement.clientWidth && bottom <= innerHeight,
        `popover outside viewport: ${left}, ${top}, ${right}, ${bottom}`);
  for (const el of [card, card.querySelector(".sources"), tip, tip.querySelector(".content"), document.documentElement]) {
    check(el.scrollWidth <= el.clientWidth, `horizontal overflow in ${el.className || el.tagName}`);
  }
  const source = tip.querySelector(".source-link");
  for (const link of [answer, card.querySelector(".source-link"), source]) {
    check(link.href === url, "changed source URL");
  }
  tip.scrollTop = tip.scrollHeight;
  const target = source.getBoundingClientRect();
  check(target.height > 0 && target.top >= top && target.bottom <= bottom, "source link out of reach");
}
if (innerWidth === 1280) {
  const marker = card.querySelector(".reference-link");
  marker.removeAttribute("style");
  marker.dataset.reference = JSON.stringify(ref);
  table.rows[0].cells[1].replaceChildren(marker);
  marker.click();
  const tip = document.querySelector(".reference-tooltip");
  const left = tip.getBoundingClientRect().left;
  table.scrollLeft = 40;
  table.dispatchEvent(new Event("scroll"));
  check(tip.getBoundingClientRect().left === left - 40, "popover did not follow the table marker");

  // Dispatch synchronously after layout changes so --dump-dom sees the result.
  frameElement.width = 375;
  frameElement.height = 568;
  window.dispatchEvent(new Event("resize"));
  const rect = tip.getBoundingClientRect();
  check(innerWidth === 375 && rect.left >= 0 && rect.right <= innerWidth &&
        rect.top >= 0 && rect.bottom <= innerHeight, "open popover did not fit after resize");
}
document.body.click();
check(!document.querySelector(".reference-tooltip"), "outside click did not close the popover");
table.scrollLeft = 10;
check(table.scrollLeft > 0, "wide table does not scroll");
parent.document.querySelector("output").textContent = failures.join(", ") || "ok";
"""


@pytest.mark.parametrize("width,height", [(320, 568), (375, 812), (768, 1024), (1280, 800)])
def test_citation_layout(tmp_path, width, height):
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        pytest.skip("Chrome or Chromium not installed")
    css = (ASSETS / "css/app.css").read_text()
    js = (ASSETS / "js/references.js").read_text()
    frame = f'<!doctype html><style>{css}</style>{FIXTURE}<script type="module">{js}{CHECKS}</script>'
    page = tmp_path / "citations.html"
    page.write_text(
        f'<output>fixture did not finish</output><iframe width="{width}" height="{height}" srcdoc="{escape(frame)}"></iframe>'
    )
    result = subprocess.run(
        [chrome, "--headless", f"--user-data-dir={tmp_path}/profile", "--dump-dom", page.as_uri()],
        capture_output=True, text=True, check=True, timeout=20,
    )
    assert BeautifulSoup(result.stdout, "html.parser").output.text == "ok"
