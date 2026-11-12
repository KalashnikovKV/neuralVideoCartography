# UX design specification

**[NVC-Maps-UX-Specification.pdf](NVC-Maps-UX-Specification.pdf)** — the whole specification in one
PDF: user research and personas, three key scenarios with alternative flows and errors, navigation
scheme, visual style, component library, key screens with errors and validation, empty / loading /
error states, UX decisions with reasons, a clickable prototype (links inside the PDF), usability
testing status and plan, accessibility checklist.

| Source | Content |
|--------|---------|
| [research.md](research.md) | User research (public reviews and developer posts) and two personas |
| [diagrams/](diagrams) | Scenario flows and the navigation scheme (Mermaid, rendered to SVG) |
| [screens.py](screens.py) | Screen mockups of the capture app (M0–M5) and the web client (B0–B6) with the real interface texts |
| [build.py](build.py), [spec.css](spec.css) | Sections of the specification and the PDF build |

```bash
python3 docs/ux/build.py            # spec.html → NVC-Maps-UX-Specification.pdf (needs `markdown`, Google Chrome)
python3 docs/ux/build.py diagrams   # also re-render diagrams/*.mmd with mermaid-cli (npx)
```
