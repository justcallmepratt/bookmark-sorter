# Design notes: why the skill works this way

Based on a December 2026 survey of bookmark organizers, URL-normalization practice and
short-text classification approaches, plus one real run on a 21,745-link Chrome export.

## What the survey found
- No surveyed tool documents behaviour at 20,000+ bookmarks. The most complete open-source designs
  (LLM placement seeded from the user's existing folders, domain pin rules, preview before write,
  undo) are small projects worth copying from rather than depending on.
- The pattern shared by the better tools: deterministic rules first, a language model only for the
  remainder and only against a fixed folder list, an explicit fallback instead of guessing, a
  review step for merges, and soft delete.
- Self-hosted managers (Linkwarden, Karakeep) tag rather than file into folders and do not write
  back to the browser; their useful idea is showing the model how similar items were already filed.
- Dedupe in the well-regarded tools is tiered: exact URL, normalized URL, then fuzzy matches shown
  for review.

## Choices made here
| Choice | Reason |
|---|---|
| Export in, export out | Browsers import a file beside existing bookmarks; editing the browser's own store is undone or duplicated by sync and needs the browser closed. A file plus the original as backup is always reversible. |
| Identity key separate from the stored URL | Normalizing the stored URL can break pages. The key is only used to compare. |
| Automatic tier: scheme, `www`, trailing slash, non-route fragments, listed tracking parameters, sorted query, site IDs (Amazon ASIN, YouTube video, Reddit post, GitHub repo, Google query) | These are the folds every surveyed deduper applies and that do not merge different pages in practice. |
| Review-only tier: letter case in the path, mobile/AMP hosts, index pages | Paths are case-sensitive on many servers; these are reported, never merged. |
| Short names such as `ref`, `id`, `s`, `t` are stripped only on sites where they are known noise | Stripping them globally merges distinct pages. |
| Zones | A toolbar copy and a library copy are both intentional. |
| Decisions cache keyed by URL identity | Makes re-runs incremental and lets user corrections outrank the model. |
| Model sees title + site + path only | Enough for most links and costs nothing to fetch; page fetching is rarely possible from a cloud workspace. |
| Full review on the first run | Outlier heuristics found 125 suspect links where a full review found about 5,000; the heuristics are a profile signal, not a filter. |
| Dead links: only 404/410/no such domain count | Bot blocks, logins and rate limits look like failures; treating them as dead removes live bookmarks. |

## Known limits
- Classification quality depends on the reviewing model; verify with a sample of the change log.
- Redirect targets, canonical-link tags and page content are not used for dedupe.
- A learned classifier (embeddings plus a small model trained on the cached decisions) would make
  very large re-runs cheaper; the cache is already the training set if that is added later.
