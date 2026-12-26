# Contributing

## The most useful thing you can do

Send a CV that passes here and still loses something in a real screening system or parser: a date, a heading, a job. Use invented
names, and say which system it was and what came out.

## Changing the code

You need Python 3.11 or newer and Chrome or Chromium.

```
python -m pip install .
python -m unittest
```

- `cited_cv/source.py` reads the Markdown, `render.py` and `page.py` make the files, `check.py` reads the PDF back.
- A new check needs one CV that must fail it and one that must still pass.
- Section names are in `source.py`. Other languages are welcome if you can say how screening systems treat them.
- No template may use columns, text boxes, icons or images. They are what gets lost.
