# cited-cv

Write your CV in Markdown, with a note after each line saying what proves it. You get a one-column PDF and a Word copy,
and a check that reads the PDF back the way a screening system does.

![The top half of the example CV](example/cv.png)

```markdown
- Cut the nightly import from 41 to 6 minutes by loading rows in batches. {W-01}
```

`W-01` is a row in your evidence file. It never appears in the CV. If a line has no evidence, the build fails:

```
FAIL
  - no evidence ID: 'Led a migration that nobody wrote down'
```

## Why

- A CV grows claims you can't explain in an interview. Here each one has a place to look it up.
- Screening software reads the text inside the PDF, not the page you see. Good-looking CVs lose dates and headings there.

## Try it

You need Python 3.11 or newer and Google Chrome or Chromium.

```
git clone https://github.com/tahaghula/cited-cv
cd cited-cv
python -m pip install .
cited-cv example/cv.md --contact example/contact.json --evidence example/evidence.md --ad example/job-ad.txt
```

```
out/cv.pdf
out/cv.docx
PASS
In the ad and the CV:     Python, SQL
In the ad, not in the CV: Docker
```

Then copy the [example](example) folder and make it yours. If Chrome isn't found, set `CHROME_PATH` to it.

## What it checks

| Check | Why |
|---|---|
| Every line has evidence, and the evidence exists | Nothing you can't back up |
| Headings, dates and lines come back in order | A date that drifts away from its job is lost |
| Section titles stand alone, in a real bold font | Parsers use this to find the sections |
| Every address is a working link, and every link is shown | Printed copies need the address, screens need the link |
| No odd characters, drawn fonts or coloured text | These come out as gaps or symbols |
| It fits the page limit you set | |

The PDF is also tagged for screen readers.

## Writing one

- `pages: 1` at the top sets the limit. `headline:` adds a line under your name.
- `### Title | Organisation | Place | Dates` starts a job or a degree.
- `### Name | Tools | Context | link | Dates` starts a project.
- `- Text. {ID}` is a line. Use more than one ID if you need to: `{W-01,S-01}`.
- The evidence file is any Markdown table whose first column holds the IDs.
- `--theme tech-serif` changes the font. `--paper letter` is for the US and Canada.

## What it doesn't do

- It can't tell whether your evidence is true, or whether a line is any good.
- Screening systems differ, and most are closed. The checks follow how open parsers group text, not one product.
- It knows a fixed set of section names, all in English.
- The Word copy uses Calibri or Georgia, so it looks close to the PDF, not identical.

## Tests

`python -m unittest` runs the tests, some of which print real PDFs. CI runs them on Linux, macOS and Windows.

[CONTRIBUTING.md](CONTRIBUTING.md) says what helps most, [SECURITY.md](SECURITY.md) what happens to your data.

## Licence

MIT. The bundled Source Sans 3 and Source Serif 4 fonts are Adobe's, under the
[SIL Open Font License](cited_cv/fonts/source-sans-3/LICENSE.md).
