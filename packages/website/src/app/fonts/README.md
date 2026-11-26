# Vendored fonts

Self-hosted so `next build` needs no network (it used to fetch these from Google
Fonts through `next/font/google`, and the gate's build failed offline). Loaded by
`src/app/layout.tsx` with `next/font/local`; `src/fonts-are-vendored.test.ts`
fails if a Google font import comes back or a file or licence goes missing.

| File | Family | Axes | Licence |
|------|--------|------|---------|
| `geist-latin.woff2` | Geist | wght 100–900 | `OFL-Geist.txt` |
| `cormorant-latin.woff2` | Cormorant | wght 400–700 | `OFL-Cormorant.txt` |
| `cormorant-italic-latin.woff2` | Cormorant Italic | wght 400–700 | `OFL-Cormorant.txt` |
| `jetbrains-mono-latin.woff2` | JetBrains Mono | wght 100–800 | `OFL-JetBrainsMono.txt` |

All three families are under the SIL Open Font License 1.1, with no Reserved Font
Name declared. The files are the latin-subset WOFF2 files Google Fonts serves
(fonts.gstatic.com: geist v5, cormorant v24, jetbrainsmono v24), which is the same
subset the previous `next/font/google` build shipped. The licence texts are
`ofl/<family>/OFL.txt` from github.com/google/fonts.
