# Boxflat Qt/KDE Fork — Agent Rules

1. **Follow the project workflow:** Before modifying architecture, versions, URLs, scripts, packaging, or releasing, consult `.agents/skills/boxflat-qt-workflow/SKILL.md`.
2. **Simplest, fastest, most reliable path:**
   - Reuse 100% of Boxflat's pure-Python core backend (`boxflat/*.py` except `app.py`) and reuse the 14 existing panels (`boxflat/panels/*.py`) via a clean Qt6/KDE UI layer (`boxflat/ui_qt/`) instead of duplicating Moza hardware logic.
   - Prefer native KDE Plasma 6 integration via system Qt6 Widgets (`QPalette`, Breeze `QStyle`, `QIcon.fromTheme`, `QSystemTrayIcon`, `setDesktopFileName`).
3. **Keep upstream merges clean:**
   - Do not add GTK/Qt imports to core backend modules or to the 10 pure device panels.
   - Keep `upstream` pointing to `https://github.com/Lawstorant/boxflat.git` and avoid unnecessary churn in untouched upstream files.
4. **Tests are mandatory for our code:**
   - Every new module/helper/widget we write MUST come with automated tests under `tests/` that run headlessly (`QT_QPA_PLATFORM=offscreen`) without Moza hardware.
5. **Mandatory verification gate:**
   - Run `python3 tools/check_project.py` and confirm exit code `0` before finishing any task or preparing a commit.
