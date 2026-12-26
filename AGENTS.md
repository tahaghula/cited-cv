# Working on this project

[CONTRIBUTING.md](CONTRIBUTING.md) says how to run and change it.

## Code Review Rules

### A pass must mean something

- Treat it as P1 when a check can print `PASS` without having looked: a missing file, an empty PDF, text that couldn't be read, an
  error that is swallowed. Safe path: fail and say what is missing.
- A new or changed check needs one CV that must fail it and one that must still pass. Treat it as P1 when either is missing.

### What the reader gets

- Evidence IDs and notes must not reach the PDF, the Word copy or their metadata.
- No columns, text boxes, icons or images in a template. Screening systems lose what is in them.

### Private data

- A CV holds a person's address and history. Nothing may send it anywhere, and examples and tests use invented people only.
