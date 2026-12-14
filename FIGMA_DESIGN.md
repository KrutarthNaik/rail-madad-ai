# Rail Madad AI — RailNova Experience (Figma Design System)

## Figma Design File
- **Name**: `Rail Madad AI — RailNova Experience`
- **URL**: https://www.figma.com/design/xNYHxgoBlrQxOrvkqIZ2ix
- **Previous Aurora baseline**: https://www.figma.com/design/T6N5m1b3P8qKzR9xY2cVwA (superseded by RailNova)

## 7-Page Figma Architecture
1. `01 — Design Foundations & Tokens` (`RailNova / Primitives`, `RailNova / Semantic` mapped to `--rn-*` CSS variables, `RailNova / Layout`, `Manrope` typography hierarchy, shadow elevation tokens)
2. `02 — Reusable Component System` (`Button`, `Input Field`, `Status Badge`, `Priority Pill`, `Sidebar Nav Item`, `KPI Metric Card`, `AI Triage Insight Card`, `Railway Station Stop`)
3. `03 — Authentication Experience` (1440×900 asymmetric Deep Ocean gateway + 440 px form panel, and passenger registration variant)
4. `04 — Passenger Experience` (Passenger Home with Express Hero & recent journey cards, 4-Step Guided Complaint Wizard, Railway Journey Timeline Tracker, RailNova AI Concierge Assistant)
5. `05 — Staff Workspace` (Smart Priority Complaint Inbox master-detail view, Complaint Detail & Before/After Evidence Workspace)
6. `06 — Administrator Control Centre` (Operations Control Centre Overview with KPIs, 14-day trend & Attention Centre, Complaint Management Data Table)
7. `07 — Mobile Experience` (390×844 Passenger Service Experience with 4-item bottom navigation, and 390×844 Mobile Authentication)

## Design Tokens (`--rn-*` in `app/static/auth.css` and `app/static/styles.css`)
- **Deep Ocean**: `#071D2B` (`--rn-deep-ocean`)
- **Ocean Blue / Hover**: `#0369A1` (`--rn-ocean`) / `#075985` (`--rn-ocean-hover`)
- **Electric Cyan / Accessible Teal**: `#22D3EE` (`--rn-cyan`) / `#0E7490` (`--rn-cyan-ink`)
- **Emerald**: `#10B981` (`--rn-emerald`)
- **Surfaces**: `#F4F7FA` (`--rn-bg`), `#FFFFFF` (`--rn-surface`), `#E2E8F0` (`--rn-border`)
- **Text**: `#0F172A` (`--rn-ink`), `#475569` (`--rn-ink-secondary`), `#64748B` (`--rn-muted`)
- **Semantics**: Success `#047857`, Warning `#B45309`, Critical `#B91C1C`
- **Typography**: `Manrope`, `Inter`, system sans-serif stack on an 8-point spatial grid.
