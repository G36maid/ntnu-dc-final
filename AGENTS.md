# AGENTS.md — final project

- Python: uv only (`uv run python ...`), never the system interpreter.
- LaTeX: tectonic only (`tectonic file.tex`).
- Never edit inside `ns-3/` — it is a pinned ns-3.48 submodule. Edit `src/fairness.cc`;
  the Makefile copies it into `ns-3/scratch/` at build time.
- Build/run: `make -C final build|smoke|sweep|analysis|all` (or `make NS3_DIR=...` to
  point at another ns-3 checkout).
- `results/` is generated output — never commit it; regenerate via make targets.
- Commit messages: plain English, lowercase, `add ...` / `fix ...` style.
