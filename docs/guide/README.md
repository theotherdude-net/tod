# Build the V10 website and manual

Run these commands from the repository root with Python 3.11 or newer. They use only local files and the standard library.

```sh
python3 scripts/build_website.py --check
python3 scripts/build_website.py --output docs/guide/build/TOD-V10 --offline
```

Open `docs/guide/build/TOD-V10/index.html` to preview the site. The optional `--offline` switch also makes a single file, `docs/guide/build/TOD-V10.html`, with both films, captions and PDFs inside. Choose a new destination for each build. An existing folder or standalone file is left alone.

Only the new output folder goes to Pages. The build checks its contents, links, older bookmarks, local media and the reviewed books before it moves the folder into place. No command here contacts a server or publishes anything.

## Public downloads

Use `python3 scripts/build_website.py --output docs/guide/build/public --public-release` to preview the public site. The Pages workflow uses this option. Verify both named assets are available under the stable tag in `RELEASE` before publishing. Download V10 links directly to `tod-<version>.tar.gz`. The setup guide also links to the matching `.sha256` file and the GitHub release.

The default build, offline reader and books keep the instructions for obtaining an approved copy. In `site/manual.txt`, a `%public` line replaces the following instruction on the public site. In an installation list, `publicFirst` replaces the first item. Use the link targets `release:archive`, `release:checksum` and `release:tag`. The builder checks the reader and links the files locally. Run `node docs/guide/site/tests/downloads.cjs docs/guide/build/public/index.html` to check the public navigation without contacting GitHub.

## Website statistics

The Pages workflow adds `--site-analytics` for the official site. Ordinary builds, the standalone reader and the PDFs omit the script. Even in a Pages build it runs only on the reader and checklist pages at `https://theotherdude.net`. It respects Do Not Track and Global Privacy Control. Setup diagnostics have their own opt-in.

Crowbar at `https://telemetry.theotherdude.net` receives a page path and title (`GET /px`) and visible time in milliseconds and maximum scroll percentage (`POST /px/beacon`). Topics use their published paths. The installation guide counts as one page as the video advances. The script sends no cookies, referrer, query strings or search text. An unavailable collector does not block reading.

For a local check, build with `--site-analytics` and run `node docs/guide/site/tests/analytics.cjs path/to/the/output/folder` from the repository root. The browser test intercepts requests locally and never submits statistics.

## Edit one source

| Change | Source under `docs/guide` |
| --- | --- |
| Installation steps, example commands or screenshots | `install.json` and `images/` |
| An operator task, result or troubleshooting step | `site/manual.txt` |
| Section order and navigation | `site/navigation.json` |
| Task illustrations and their descriptions | `site/captures/` and `site/captures/captions.json` |
| Narration timing, posters or caption tracks | `media/full.*` and `media/router.*` |
| Light default, saved website appearance and dark mode | `site/appearance.js` |
| Retired blog links to the homepage | `BLOG_BOOKMARKS` in `site/web.py` |
| Reader layout, video controls or search | `site/shell.html`, `site/site.css` and `site/site.js` |
| Printed layout | `print/` for installation, `site/print.cjs` and `site/print.css` for the product manual |

Keep a task's existing ID when its title changes. The ID is the bookmark. Follow a nearby task's format. Use `=` for the expected result, `!` for a warning, `+` through `!end` for extra detail, `%` for an illustration and `@` for related tasks. Use fictional data in examples and captures. Compare changes to both videos against step timestamps, the embedded captions and the SRT and WebVTT tracks.

Use `++` for a short answer readers should see immediately on a phone. Add a step number to attach it to an action, as in `++2`. For an installation step set `"phoneOpen": true` on the details block. Keep long command lists and uncommon fixes folded. Print still includes every answer.

The renderer reads the app's mark, type, palette and RouterOS templates directly. API routes and prices come from `docs/10/api-key-routes.md` and `docs/10/licensing.md`. The versioned reference in `docs/website/` supplies the domain, original links, artwork and the checklists in Guides for your AI agent. Its existing tests still check the exact release. Run `python3 scripts/build_agent_docs.py` after changing those source documents, then review the generated diff. The reader uses V10 throughout.

## Refresh and check the books

Run this after changing the reader or print inputs. Use the checkout's existing frontend Playwright, Chrome, Poppler utilities and a Python environment with Pillow and pypdf. Set `V10_CHROME` to the browser executable and `PDF_PYTHON` to that Python executable if they differ from the defaults. The normal Pages build needs none of these print tools.

```sh
python3 scripts/build_website.py --refresh-books
python3 -m unittest discover -s scripts -p 'test_website*.py'
```

Both books are printed and checked before the files in `books/` are replaced. Inspect the changed pages and media, including small text, commands, line breaks and destinations. Commit the reviewed books and their generated `edition.json` with their sources. Do not edit the digest list by hand.

After building a fresh preview with `--offline`, run the browser checks from `docs/guide`. Set `D` to that preview folder.

```sh
D=build/TOD-V10
export V10_DOWNLOADS="$D"
for check in assets appearance interaction geometry reference paper phone
do
  node "site/tests/$check.cjs" "$D/index.html" "$D.html" || exit 1
done
node site/tests/web.cjs "$D/index.html"
node site/tests/findability.cjs "$D/index.html"
```

These exercises cover the local reader, search, links, keyboard controls, playback, layout and downloads. Proofs and diagnostic files stay in ignored folders.
