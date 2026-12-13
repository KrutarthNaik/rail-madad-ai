# Rail Madad AI — Aurora Design System

Editable Figma File: https://www.figma.com/design/CihMPVs32WRkSQcjG5Px0p
Previous RailFlow Baseline: https://www.figma.com/design/f8PYUmghUdegh7m4Z7GvPz

## Page Architecture
1. **01 — Foundations and Design Tokens**: `Aurora / Primitives`, `Aurora / Semantic`, and `Aurora / Layout` local variable collections (`--au-*` WEB code syntax, explicit scopes), `Inter`/`Geist` typography ramp (`Display/28` to `Caption/12`), elevation effect styles, and `1440px` Foundations Specimen (`1:80`).
2. **02 — Reusable UI Components**: Auto Layout `COMPONENT_SET` variants and composites (`Button`, `Input Field`, `Select Field`, `Status Badge` across all 7 backend statuses, `Severity Badge`, `Sidebar Nav Item`, `KPI Metric Tile`, `AI Insight Card`, `Railway Track Station`).
3. **03 — Authentication**: Focused single-column Login (`1:283`) and Passenger Registration (`1:316`) frames (`1440×900`) on `#F6F7FB` canvas with Indigo `#4F46E5` primary actions and compact wordmark.
4. **04 — Passenger Experience**: Passenger Home (`1:346`), Smart Complaint Registration (`1:429`), Railway Journey Timeline Tracking (`1:515`), and AI Chatbot Assistant (`1:597`) with slim light sidebar (`228px`) and `2px` Indigo/Teal transit topbar hairline.
5. **05 — Staff Workspace**: Linear-inspired priority Operations Work Inbox (`2:2`) and Complaint Details / Before & After Evidence Resolution (`2:86`).
6. **06 — Administrator Control Centre**: Operational Overview with Smart Attention Centre & 14-day Indigo trend bars (`2:136`) and high-density Complaint Management (`2:260`).
7. **07 — Mobile Responsiveness**: Representative `390×844` mobile Login (`2:364`) and Passenger Home / Timeline (`2:384`) frames with 4-tab bottom navigation.

## Aurora Rail Design Tokens (Mapped to `app/static/styles.css` & `app/static/auth.css`)
- `--au-text`: `#111827` (Primary text)
- `--au-text-secondary`: `#475569` (Secondary text & accessible micro-labels)
- `--au-text-muted`: `#64748B` (Muted captions on white surfaces)
- `--au-primary`: `#4F46E5` / `--au-primary-hover`: `#4338CA` / `--au-primary-soft`: `#EEF2FF` / `--au-primary-text`: `#3730A3`
- `--au-ai`: `#14B8A6` / `--au-ai-text`: `#0F766E` (WCAG AA dark teal for small text & controls) / `--au-ai-soft`: `#F0FDFA`
- `--au-bg`: `#F6F7FB` / `--au-bg-subtle`: `#F8FAFC` / `--au-surface`: `#FFFFFF`
- `--au-border`: `#E2E8F0` / `--au-border-strong`: `#CBD5E1`
- `--au-success`: `#15803D` (`#F0FDF4`) / `--au-warning`: `#B45309` (`#FFFBEB`) / `--au-critical`: `#B91C1C` (`#FEF2F2`)
