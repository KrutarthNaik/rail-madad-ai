# Rail Madad AI — RailFlow Design System

Editable Figma File: https://www.figma.com/design/f8PYUmghUdegh7m4Z7GvPz

## Page Architecture
1. **01 — Design Foundations**: Local Variable Collections (`RailFlow / Primitives`, `RailFlow / Semantic`, `RailFlow / Layout` with CSS `var(--rf-...)` code syntax and explicit scopes), Inter Text Styles (`Metric/32` through `Caption/12`), subtle Effect Styles, and Foundations Specimen (`1440px`).
2. **02 — Reusable Components**: Auto Layout Component Sets (`Button`, `Input Field`, `Status Badge` across all 7 backend statuses, `Severity Badge`, `Sidebar Nav Item`) and composite components (`KPI Card`, `AI Insight Card`, `Railway Timeline Station`, `Emergency Guidance Banner`).
3. **03 — Authentication**: Desktop `1440×900` 40/60 split-screen Login and Passenger Registration frames featuring the `#102A43` navy brand panel, lightweight railway SVG illustration, and `"Every journey. Every voice matters."` identity.
4. **04 — Passenger Experience**: Desktop `1440×900` Passenger Home, 4-step Guided Registration, and Railway Journey Timeline Tracking frames with interactive prototype transitions (`Home -> Report -> Tracking`).
5. **05 — Staff Workspace**: Desktop `1440×900` Priority-First Master-Detail Operations Inbox with 5 KPI strip, quick filters, AI Insight + HITL correction, before/after evidence workspace, and verified resolution panel.
6. **06 — Admin Control Centre**: Desktop `1440×900` Admin Overview with 6 KPI cards, Smart Attention Centre, 14-day Trend & Department analytics, and compact complaint management preview.
7. **07 — Mobile Responsive Design**: Representative `390×844` mobile frames for Login, Passenger Home (4-tab bottom navigation), Complaint Tracking (vertical Railway Journey Timeline), and Staff Queue (drawer header).

## Core RailFlow Tokens (Mapped to `app/static/styles.css` & `app/static/auth.css`)
- `--rf-navy`: `#102A43`
- `--rf-blue`: `#2563EB` (Hover: `#1D4ED8`)
- `--rf-teal`: `#0D9488`
- `--rf-bg`: `#F1F5F9` / `--rf-bg-alt`: `#F8FAFC` / `--rf-surface`: `#FFFFFF`
- `--rf-text`: `#102A43` / `--rf-text-secondary`: `#475569` / `--rf-text-muted`: `#64748B`
- `--rf-border`: `#CBD5E1` / `--rf-border-subtle`: `#E2E8F0`
- Status Semantics (always paired with text + outline icon):
  - `Submitted`: Slate (`#475569` on `#F1F5F9`)
  - `Under Review`: Purple (`#6D28D9` on `#F5F3FF`)
  - `Assigned`: Royal Blue (`#1D4ED8` on `#EFF6FF`)
  - `In Progress`: Amber (`#92400E` on `#FFFBEB`)
  - `Resolved`: Green (`#15803D` on `#F0FDF4`)
  - `Closed`: Neutral Slate (`#475569` on `#F8FAFC`)
  - `Escalated`: Red (`#B91C1C` on `#FEF2F2`)
