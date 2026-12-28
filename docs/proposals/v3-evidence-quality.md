# ResearchAssistant V3 · Evidence quality and search plan

December 26, 2026 · Engineering proposal

**Give Exa more of the initial searches, then let individual papers compete for reading time.** A search provider can be good at finding a paper and still return a poor URL for reading it. Track those outcomes separately. Rank success by the independent, verifiable evidence a reader gets in the first five results and the time it takes to get there.

## What the saved runs establish

Only one of 13 V3 histories completed. Others stopped at different stages. Counts below describe the opportunities each provider got. They cannot establish relative provider quality. A record is a normalized result row, including possible duplicates. Scouted means included in a planned Scout batch. Captures are assignments, including unreadable pages. Followed links are separated from direct search.

| Origin across 13 histories | Records | Scouted | Captures | Findings sent to analysis | Admitted |
| --- | ---: | ---: | ---: | ---: | ---: |
| Exa | 313 | 290 | 24 | 8 | 1 |
| Exa follow-up links | — | 10 | 5 | 1 | 1 |
| arXiv | 184 | 114 | 12 | 4 | 0 |
| OpenAlex | 160 | 40 | 1 | 1 | 0 |
| Serper web | 79 | 44 | 4 | 3 | 0 |
| Serper follow-up links | — | 6 | 0 | 0 | 0 |
| Brave | 70 | 18 | 0 | 0 | 0 |
| PubMed search | 0 | 0 | 0 | 0 | 0 |

Counts come from normalized pages, discovery batches, source origins and finding dispositions in the local journal. Multiple runs concern similar questions. No credentials, raw responses or private database files are needed in the repository.

In the completed run, Exa used two of eight permitted requests and returned 40 results. The only admission came from a linked interview. The first Exa page filled the target of five direct sources. Five citation captures followed. Four other first-round pages totaling 54 records received no Scout batches, despite arriving within a second of Exa. The system labeled them empty. The third round spent its sole capture on a three-word footer.

**Three specific defects distort comparisons.**

1. All 313 Exa excerpt votes were missing. The adapter can request highlights, but the run settings lacked the three flags required by `research/v3_pages.py` and `providers/v3_excerpts.py`. The standard search adapter also lacks a publication category. Check the returned schema, cost, permissions and replay identity when enabling either path.
2. The query compiler carried long prose into quoted lexical searches. A second-round OpenAlex query was 654 characters, including a 103-character quoted phrase. An arXiv query was 1,147 characters. Test short concepts and synonyms in fielded searches. Keep richer prose for semantic search.
3. Source targets are enforced as each page is processed. Direct capture checks the target while linked capture has a separate path. The same assignments can then suppress other provider pages. Count only usable sources toward a shared target. Record quota skips, duplicates, provider errors and zero results separately.

## Proposed Quick search

Start with four parallel searches for a general research claim. Use the same initial count for a single direction. For both directions, represent each requested side in the queries and shortlist. Keep the user's enabled providers, account limits and spend ceilings authoritative.

| Search | Requested items | Purpose |
| --- | ---: | --- |
| Exa publication | 10 | Find original studies that measure the exact outcome. |
| Exa web | 10 | Find technical reports, institutional sources and alternate terminology. |
| OpenAlex | 10–20 | Supply independent scholarly coverage, identifiers and accessible copies. |
| Google Scholar or a specialist database | 10 | Test incremental coverage. Use PubMed for biomedical claims and arXiv for relevant technical fields. |

After initial screening, allow one targeted Exa search for a genuinely missing measurement, study type or original paper. Use Brave or ordinary Serper web search when the question calls for recent web coverage, a local document or an official report. If the specialist route is unavailable or irrelevant, skip it or substitute a relevant enabled provider. Keep some exploration traffic so the system can learn which routes work by topic.

[Exa publication search](https://exa.ai/blog/publications-search) uses `category="publication"`. [Exa's changelog](https://exa.ai/docs/changelog) documents the replacement of the older category. Try [short highlights](https://tpc-search.exa.ai/getting-short-excerpts-from-exa-within-a-token-budget) for screening. Keep them separate from verified evidence. With [published Auto pricing](https://exa.ai/docs/admin/pricing), two ten-result requests cost about $0.014 combined versus $0.017 for one twenty-result request, before extras. The current app rounds both options to $0.02 in reservations. Test actual unique yield because two searches may overlap. Confirm account capability and the price response before enabling new fields.

**Merge before selection.** Collect responses for a short, measured window, then merge by DOI, PMID, PMCID, normalized titles and authors. Retain alternate locations and all discovery origins. Use [reciprocal rank fusion](https://www.elastic.co/docs/reference/elasticsearch/rest-apis/reciprocal-rank-fusion) to combine different ranking scales. Cap each provider's contribution per work so repeated Exa queries cannot manufacture independent votes. Rerank the best 15–20 on directness, source type, method, access and coverage of the unanswered parts. Reserve some capacity for late pages. Start reading a clear first choice while the shortlist settles.

## Google Scholar and free options

| Route | Public offer when checked | Recommended use |
| --- | --- | --- |
| [Serper](https://serper.dev/) | Advertises Scholar and 2,500 free queries. Do not assume a monthly reset or an unused balance. | Test the existing account first. V3 currently uses ordinary web search. Verify the Scholar response and credit cost separately. |
| [SerpApi](https://serpapi.com/pricing) | 250 searches per month free, 50 per hour | Preferred separate trial. [Scholar results](https://serpapi.com/google-scholar-organic-results) can expose versions, resources, related articles and citing papers. One query per run leaves room for about 250 runs monthly before other usage. |
| [SearchApi](https://www.searchapi.io/google-scholar) | 100 free requests at signup | Compare coverage on a small frozen question set. |
| [Bright Data](https://brightdata.com/products/web-scraper/google-scholar-scraper) | 5,000 monthly credits for AI Scraper Studio | Credits are not interchangeable with Scholar searches. Lower priority because the integration is more involved. |
| [Consensus API](https://help.consensus.app/en/articles/16516328-the-consensus-api) | Free access shares [monthly usage](https://docs.consensus.app/get-started/what-is-consensus) with the app. Some citation and full-text functions require payment. | Use as a comparison system on a few agreed questions. |

SerpApi and the existing SERP Search adapter are separate services. Avoid direct bulk scraping of Scholar. [Google's guidance](https://scholar.google.com/intl/en/scholar/help.html) addresses automated access. Before adopting a third-party service, verify what it permits for storage, display and reuse. Keep credentials and settings separate. Treat every search snippet as a lead.

## Recover the actual paper

Two public retrieval checks reproduced a practical route around unusable captures. These checks verified availability only.

| What V3 saved | What a direct public API returned |
| --- | --- |
| 18 words of browser-check text for PMC11950659 | [NCBI BioC JSON](https://www.ncbi.nlm.nih.gov/research/bionlp/RESTful/pmcoa.cgi/BioC_json/PMC11950659/unicode) returned 230 passages, including body text. |
| A three-word footer for PMID 36464495 | [PubMed EFetch](https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id=36464495&retmode=xml) returned a 1,684-character abstract and DOI 10.1111/risa.14072. The publisher and PubMed versions were positions 1 and 8 in one Exa page. |

For an identifier-bearing result, resolve an allowed text route before spending a generic capture. Use [PMC's designated services](https://pmc.ncbi.nlm.nih.gov/tools/developers) for eligible articles, [OpenAlex content](https://help.openalex.org/access/fulltext/) for available PDF or structured TEI, and [Unpaywall DOI lookups](https://unpaywall.org/products/api) to locate alternative open copies. OpenAlex documents [roughly 100 content downloads or 1,000 ordinary searches](https://help.openalex.org/access/example-costs/) if the entire daily free allowance goes to that operation. Account for shared usage. Try a different verified location for the same work if the first fails. Preserve the retrieved version and distinguish abstracts from full text.

Reject challenge pages, access messages and footers before extraction. Preserve why a source was skipped. Do not use paid conversion to circumvent access restrictions. Extra requests alone cannot repair an inaccessible source.

## What to borrow from other systems

These are public descriptions and implementation ideas. No proprietary backend access is assumed.

| System | Relevant design choice | Experiment for V3 |
| --- | --- | --- |
| [Consensus](https://help.consensus.app/en/articles/9922673-how-consensus-works) | Hybrid keyword and semantic search, quality signals and a stronger reranker on 20 papers | Apply cheap ranking across all providers first. Spend more model time on a small joint shortlist. Allow an insufficient-evidence result. |
| [Consensus High](https://help.consensus.app/en/articles/11740827-how-to-use-high-effort-in-consensus) | Breaks complex questions into targeted subquestions | Save deeper searches for gaps that remain after reading. A broad claim may contain several distinct outcomes. |
| [Elicit](https://support.elicit.com/en/articles/14759157-full-text-screening-in-elicit-systematic-reviews) | Separates abstract screening, full-text screening and extraction | Expose source availability and screen the relevant method or outcome before sending a whole paper for analysis. |
| [Ai2 Paper Finder](https://allenai.org/blog/paper-finder) and [ScholarQA](https://allenai.org/blog/ai2-scholarqa) | Follow citations and combine passage retrieval with quote selection | Follow links from promising evidence. Rank passages across documents and bind quotations to their original locations. |
| [Scite](https://scite.ai/api) | Distinguishes supporting, contrasting and mentioning citations | Check how a source was cited. A citation alone cannot establish agreement. Check [Crossref retraction data](https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/) for finalists. |
| [Semantic Scholar](https://webflow.semanticscholar.org/product/api/tutorial) | Accepts positive and negative paper examples for recommendations | Expand from highly relevant papers and exclude off-topic examples. Never treat contrary findings as irrelevant merely because of their direction. |
| [PaperQA](https://github.com/future-house/paper-qa) | Selects relevant and diverse passages with a bounded context size | Test evidence diversity at a fixed token budget against one expensive analysis per source. |

## Validation and release

Keep exact quotations, source identity, numerical agreement, units, attribution and claim scope mandatory. Let software copy the contextual text from verified spans. Have the model identify span IDs and explain limitations in separate fields. Repair harmless formatting locally. For ambiguous ranges, retry just the affected item once, preserving valid siblings. Retain the reason for every withheld item.

An in-memory replay of four rejections found the exact contextual quotation inside a longer limitation entry in all four. Isolating that text allowed two to pass. One still failed attribution and one failed causation. Both recoverable findings qualified the claim. Neither supplied direct support. Keep that distinction visible. Seven additional sources lost every extraction candidate with qualification errors. Their potential yield requires a separate extraction test.

Separate evidence quality from the execution state. A completed run can end with strong, partial, conflicting or insufficient evidence. Show independent sources, the exact supported scope and what remains unknown. Require an independent check of the proposed synthesis against the bound passages before presenting a confident conclusion. Allow zero recommendations if every source is too weak.

## Rollout and proof

1. **Fix losses first.** Use the saved failure patterns as fixtures. Verify rejection of empty captures, local qualification repair, genuine attribution failures and a final allowed capture that can use its own reservation.
2. **Compare routes at equal cost.** Test the current pool, Exa with highlights and publication search, then the same mix plus one Scholar query. Freeze candidate lists to evaluate ranking separately from search variability. Measure useful unique works per provider after duplicates, usable text, and the incremental gain from each additional source.
3. **Reduce waiting.** Batch Scout requests across pages. Use bounded concurrent captures and start extraction as each useful source arrives. Delay follow-up strategy until the current evidence can change it. Measure elapsed time to first useful finding, total time, tail latency and cost per independent finding.
4. **Prove the release quality.** Start with a small mixed-topic pilot, then use the existing matched V2/V3 evaluation protocol. Blind the source order and system identity for judging, include failed runs, and compare top-five usefulness, known-source recall, quote accuracy, independent coverage, and appropriate abstention. [Elicit's evaluation](https://elicit.com/blog/evaluating-elicit-paper-search) illustrates why recall and ranked relevance need separate measures. The current synthetic comparison only checks scoring logic.

**Decision rule.** Increase a provider's share only when it adds useful independent evidence at comparable cost and time. Promote V3 when it beats V2 on matched evidence quality without weakening quote fidelity or making Quick slower. Until then, report measured tradeoffs.
