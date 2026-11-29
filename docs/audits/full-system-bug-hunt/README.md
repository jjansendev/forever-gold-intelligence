# Full-system bug hunt (read-only), 2026-11-28/29

This audit inspected a frozen snapshot of `main` at **f739b56**. Nothing was fixed. Remediation waits for approval.

**Where to start:**
- `00_EXECUTIVE_SUMMARY.md`: totals, top 20, and safety advisories.
- `10_MASTER_BUG_REGISTER.md`: every canonical defect, GB-001…GB-201.
- `12_REMEDIATION_ROADMAP.md`: the remediation plan.
- `15_COMPLETENESS_VERIFICATION.md`: the coverage matrix and the 14 completeness questions.

**Supporting reports:**
- `02a`/`02b`: the addon core and UI reports.
- `13`, `14`, `16`: the reports that closed coverage gaps.
- `AUDIT_PROGRESS.md`: the per-file inspection register.

**Reproductions:**
- `reproductions/<agent>/` holds the scripts and their captured outputs. Database files and the user's private evidence (logs, data file) are excluded.
- Run the scripts against a checkout of f739b56, not current main.
- Some findings were fixed after the snapshot; `10_MASTER_BUG_REGISTER.md` shows each finding's status on main.

**Audit framework:**
- `BRIEFS.md`: the user's instructions.
- `RULES.md`: the agents' rules.
