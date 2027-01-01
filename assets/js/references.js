// Shared by app.js (chat) and arena.js (arena).

// The tooltip data of a citation link: a plain object, or null when data-reference is missing,
// broken JSON or not an object (such a link then does nothing)
export function referenceData(link) {
  try {
    const data = JSON.parse(link.getAttribute("data-reference") || "");
    return data && typeof data === "object" && !Array.isArray(data) ? data : null;
  } catch {
    return null;
  }
}

// Tooltip fields as text: strings and numbers as they are, anything else empty
const field = (value) => (typeof value === "string" || typeof value === "number" ? String(value) : "");

let closeReference;

function positionReference(link, tooltip) {
  const margin = 8; // Half the viewport space reserved in .reference-tooltip
  const gap = 5;
  const { clientWidth, clientHeight } = document.documentElement;
  const rect = link.getBoundingClientRect();
  const { width, height } = tooltip.getBoundingClientRect();
  const clamp = (value, limit) => Math.max(margin, Math.min(value, limit - margin));
  const below = rect.bottom + gap;
  const top = below + height <= clientHeight - margin ? below : rect.top - gap - height;

  tooltip.style.left = `${window.scrollX + clamp(rect.left, clientWidth - width)}px`;
  tooltip.style.top = `${window.scrollY + clamp(top, clientHeight - height)}px`;
}

export function setupReferenceHandlers() {
  document.querySelectorAll(".reference-link").forEach((link) => {
    link.addEventListener("click", function (e) {
      e.preventDefault();
      e.stopPropagation();

      const data = referenceData(this);
      if (!data) return;

      closeReference?.();

      // Create tooltip
      const tooltip = document.createElement("div");
      tooltip.className = "reference-tooltip";

      // Metadata comes from a public form: insert it as text, never as HTML
      const add = (tag, className, text) => {
        const el = document.createElement(tag);
        el.className = className;
        el.textContent = text;
        tooltip.appendChild(el);
        return el;
      };
      add("div", "title", field(data.title));
      add("div", "metadata", `${field(data.authors)} (${field(data.year)})`);
      if (data.unverified === true) {
        add("div", "unverified", "Not verified: the citation check did not find this claim in the passage.");
      }
      add(
        "div",
        "content",
        field(data.text) || "The licence of this source does not allow showing the passage."
      );
      if (/^https?:\/\//i.test(field(data.url))) {
        const a = add("a", "source-link", "View source →");
        a.href = field(data.url);
        a.target = "_blank";
        a.rel = "noopener noreferrer";
      }

      document.body.appendChild(tooltip);
      const position = () => positionReference(link, tooltip);
      position();
      window.addEventListener("resize", position);
      // Tables and arena cards scroll independently of the document.
      function onScroll({ target }) {
        if (target === document || !target.contains(link)) return;
        const marker = link.getBoundingClientRect();
        const box = target.getBoundingClientRect();
        if (marker.bottom <= box.top || marker.top >= box.bottom ||
            marker.right <= box.left || marker.left >= box.right) {
          closeReference();
        } else {
          position();
        }
      }
      document.addEventListener("scroll", onScroll, true);

      // The opening click stops at the marker.
      function onOutsideClick(event) {
        if (!tooltip.contains(event.target)) closeReference();
      }
      closeReference = () => {
        tooltip.remove();
        window.removeEventListener("resize", position);
        document.removeEventListener("scroll", onScroll, true);
        document.removeEventListener("click", onOutsideClick);
        closeReference = null;
      };
      document.addEventListener("click", onOutsideClick);
    });
  });
}

// Numbered source list from response.references (all text inserted with textContent).
// Falls back to the plain text list for old responses.
export function renderSources(references, fallbackText = "") {
  const box = document.createElement("div");
  box.className = "sources";
  if (!references || !references.length) {
    box.textContent = fallbackText || "";
    return box;
  }
  const heading = document.createElement("div");
  heading.className = "sources-heading";
  heading.textContent = "Sources";
  const list = document.createElement("ol");
  list.className = "source-list";
  for (const ref of references) {
    const item = document.createElement("li");
    item.value = ref.number;
    const span = (className, text) => {
      const el = document.createElement("span");
      el.className = className;
      el.textContent = text;
      return el;
    };
    // forrt.org pages have no authors or year: title and link only
    if (ref.authors || ref.year) {
      item.append(span("source-authors", ref.authors_short || ref.authors || "Unknown author"), ` (${ref.year}). `);
    }
    item.append(span("source-title", ref.title || "Untitled"));
    if (/^https?:\/\//i.test(ref.url || "")) {
      const link = document.createElement("a");
      link.href = ref.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.className = "source-link";
      link.textContent = ref.url.replace(/^https?:\/\/(www\.)?/i, "");
      if (ref.authors_short !== ref.authors) link.title = ref.authors;
      item.append(" ", link);
    }
    if (ref.unverified) item.append(" ", span("source-unverified", "not verified"));
    // The sentence of the source that the answer used (only for open licences)
    if (ref.snippet) {
      const quote = document.createElement("blockquote");
      quote.className = "source-snippet";
      quote.textContent = `“${ref.snippet}”`;
      item.append(quote);
    }
    list.appendChild(item);
  }
  box.append(heading, list);
  return box;
}

// Suggested reading is separate from the numbered evidence and has no citation handlers.
export function renderSuggestions(parent, suggestions) {
  if (!Array.isArray(suggestions) || !suggestions.length) return;
  const box = document.createElement("aside");
  box.className = "suggestions";
  const heading = document.createElement("strong");
  heading.textContent = "Learn more at FORRT";
  box.append(heading);
  for (const item of suggestions) {
    if (!item?.title) continue;
    let url;
    try {
      url = new URL(item.url);
    } catch {
      continue;
    }
    if (url.protocol !== "https:" || url.username || !/(^|\.)forrt\.org$/.test(url.hostname)) continue;
    const link = document.createElement("a");
    link.textContent = item.title;
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    box.append(link);
  }
  if (box.childElementCount > 1) parent.append(box);
}
