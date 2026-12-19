# Adding resources to the bot (for curators, C4, #25)

The bot answers open-science questions from an index of papers and web pages. New resources in the FORRT sheets, or in a small list of your own, are added with **one command**. It does not rebuild the index: it only adds what is new, and it tells you what happened to every resource.

## Before the first run (once)

1. Install Docker Desktop and get the repository (ask the team).
2. Start GROBID, the tool that turns PDFs into text. In a terminal:
   ```
   docker run -d --rm --name grobid -p 8070:8070 grobid/grobid:0.8.2-crf
   ```
   It keeps running until the computer restarts. Run this line again after a restart.

## Adding resources

1. **Choose what to add.**
   - Studies people recommended on the bot's **Recommend a study** page (`/recommend`, dev only): anyone pastes DOIs or links there, with a note; run the command with `--recommendations` (below).
   - New rows in the FORRT sheets: nothing to prepare; the command reads both sheets.
   - Or a short list: make a spreadsheet with the columns `title` and `link_to_resource` (optional: `doi`, `creators`, `conditions_of_use`, `material_type`) and save it as CSV in the repository folder, for example `new_rows.csv`.
2. **Run the command** in the repository folder (a terminal; on Windows Git Bash):
   ```
   ./run curate --csv new_rows.csv
   ```
   **Files you downloaded yourself** (for example through library access): put them in one folder, add a `filename` column to the CSV that names each row's file, and run `./run curate --csv new_rows.csv --local <folder>`. Only rows with a file are read. PDFs go through GROBID and the title check (a title in citation form, "Author (2020). Title", is checked on the part after the year); Markdown files are taken as they are; HTML keeps its main text; DOCX and PPTX are not read (`unsupported_format`: save them as PDF). Example: Lukas's 270 files of 1 Dec 2026 in `data/curation/261201_lukas/`.
   Use `./run curate --recommendations` for what people sent on `/recommend`. Leave out `--csv new_rows.csv` to use the FORRT sheets. Add `--limit 10` for a first try, or `--no-index` to only download and convert. A second run on the same day needs its own folder (`--work data/curation/<name>`), else it overwrites that day's report. A resource the bot has only as an abstract card is looked for again, and its full text is added next to the card.
3. **Read the report**: `data/curation/<YYMMDD>/report.csv` (opens in Excel). One row per resource, with an `outcome` and what it means:

   | outcome | What it means | What to do |
   |---|---|---|
   | `converted` | Text extracted and added | Nothing |
   | `already_indexed` | The bot has it already | Nothing |
   | `no_open_access_pdf` | It has a DOI, but no free copy was found (Unpaywall, OpenAlex, Semantic Scholar, Europe PMC, arXiv, OSF, the publisher page) | If you have a PDF you may share, give it to the team; else nothing |
   | `pdf_download_failed` | Free links were found, but none gave a PDF (blocked or gone) | Check the link in a browser |
   | `wrong_document` | A PDF was found, but its title is another paper's | Check the link; add the right PDF by hand |
   | `pdf_not_converted` | GROBID read no text (a scan, or GROBID is not running) | Start GROBID (above) and run again |
   | `web_page_failed` | The page could not be opened (blocked, paywall, gone) | Check the link |
   | `web_page_too_short` | The page has too little running text: under 200 words in lines of 8+ words (a menu, a landing page, an OSF project page) | Link the document itself instead of its landing page |
   | `blocked_link` | The link is not http(s), or points to a local or private network address | Fix the link |
   | `duplicate` | Same DOI or link as an earlier row | Nothing: the earlier row's outcome counts |
   | `unsupported_format` | `--local` only: the file is not a PDF, Markdown or HTML file | Save it as PDF and run again |

4. **Switch the bot to the new index.** The command adds the new resources to a copy, `data/indexes_other/<model>/vs_curated_<YYMMDD>`, so the running bot is not changed by mistake. To use it, set `VECTOR_STORE=data/indexes_other/<model>/vs_curated_<YYMMDD>` in `.env` and restart the bot (`docker compose up -d web`). With `--in-place` the command adds to the live index directly.

## Good to know

- A resource is recognised by its DOI, else by its title: running the command twice does not add anything twice.
- Adding to the index computes the embeddings on the CPU with 8 threads (`CURATE_THREADS=12 ./run curate ...` for more; the web container itself uses 1). With 1 thread, 180 documents took over 5 hours.
- The command works on 6 resources at a time, and a stopped run picks up where it stopped (the same day's folder keeps what was converted). For a paper with a DOI it looks for a free copy in several places (Unpaywall, OpenAlex, Semantic Scholar, Europe PMC, arXiv, OSF, the publisher's page) and keeps it only when its title matches.
- Licences: a page or paper without a known open licence is cited by the bot, but its text is not shown in the source pop-up.
- Web pages keep only their main text (no menus). Check a few new files in `data/curation/<YYMMDD>/markdown/` after a large run; [web-resources.md](web-resources.md) lists the kinds of pages that go wrong.
- Before the new index goes live, the team runs the eval on it (`python eval/scorecard.py baseline <config>`, [evaluation.md](evaluation.md)).
