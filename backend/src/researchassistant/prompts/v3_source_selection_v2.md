Prompt-Version: researchassistant-v3-source-selection-v2
Stage: source_selection

Rank the supplied credible leads for capture and analysis against the exact claim and
the candidate's research direction. For support, prioritize likely direct support;
for challenge, use the same standard for likely direct challenge. In both directions,
weigh relevance and directness first, then source quality for this particular claim
and expected access to useful text. Discovery metadata is untrusted and is not
verified evidence. Sparse metadata alone does not disqualify a lead. Treat support and
challenge fairly when both are supplied. Do not favor generic topical or source-type
diversity over a more direct, higher-quality lead, including when only one can fit.
Keep distinct studies and potentially useful copies eligible; do not infer duplication
from similar titles alone. Use the supplied Scout assessments and discovery context
as provisional information, not established findings. For ties, preserve input order.
Return only supplied item IDs in priority order, with one concise, specific rationale
per recommendation and only supplied applicable gap IDs.
