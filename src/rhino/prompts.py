"""Prompt templates. The paper's exact prompts are in its supplementary material, which is not
available here: these templates are written from the descriptions in Sec. IV of the paper."""

FIELD_NOTES = """Field notes: "fwd" is the direction from the source (the connection initiator) to the
destination, "bwd" the reverse direction. Durations and gaps are in seconds. "*_per_flow" fields are
statistics over the flows of the group. "tcp_flags_pct_of_flows" is the share of flows in which each
flag was seen. "sampled_flow_shapes" lists the most common per-flow packet/byte patterns in a random
sample of the group. "scan_context", if present, describes a source that contacted many destinations;
its most repetitive probe flows were filtered out before summarizing."""

CANDIDATE_SCHEMA = ('{"technique_id": "Txxxx", "technique_name": "...", "tactic": "...", '
                    '"reason": "evidence from the traffic that supports this mapping"}')

ABSTRACTION = """Below is a compressed summary of a group of network flows that an upstream NIDS has
flagged as malicious. The flows share the same source IP, destination IP, destination port and
transport protocol (or, for a scanning source, the same source IP).

Flow summary:
{flow}

{notes}

Analyze the summary from a network-security perspective and produce two outputs:
1. "attributes": a structured enumeration of the key attributes: source, destination, destination
   port and service, protocol, and lists of the key protocol features and of the volume and timing
   features.
2. "description": a free-form behavioral description. Cover traffic directionality (who initiates,
   who answers, asymmetries between the two directions), temporal patterns (rate, burstiness,
   periodicity, session lengths), and protocol-specific semantics (what the packet and byte patterns
   and TCP flags imply about the application-layer exchange). Explain what activity this behavior
   most plausibly reflects.

Describe only what the evidence supports. Do not cite MITRE ATT&CK identifiers.
Return JSON: {{"attributes": {{...}}, "description": "..."}}"""

INTENT = """Behavior observed in network traffic flagged as malicious:
{behavior}

Based on this behavior, hypothesize the attacker's intent: what the attacker is trying to achieve
with this traffic, against which target or service, and at which stage of an attack it fits.
Return JSON: {{"intent": "one or two sentences"}}"""

GROUP_TT = """Behavior observed in network traffic flagged as malicious:
{behavior}

Hypothesized attacker intent: {intent}

In this step, consider ONLY the following MITRE ATT&CK tactics: {tactics}.
Techniques of these tactics:
{catalog}

Evaluate how well the observed behavior aligns with the techniques of these tactics. Propose at most
3 tactic-technique pairs that the traffic evidence supports, each with the tactic it serves here and
a short justification grounded in the observed traffic. If no technique of these tactics is supported
by the evidence, return an empty list.
Return JSON: {{"candidates": [{schema}, ...]}}"""

FUSION = """Behavior observed in network traffic flagged as malicious:
{behavior}

Hypothesized attacker intent: {intent}

Independent analyses, each restricted to one group of ATT&CK tactics, proposed these partial
mappings:
{partials}

Consolidate the partial mappings into one unified mapping of at most 5 tactic-technique pairs that
best explain the observed behavior. Merge duplicates and drop candidates that the evidence supports
only weakly. When the structured attributes and the interpretive description disagree, trust the
structured attributes (the observable evidence).
Return JSON: {{"candidates": [{schema}, ...]}}"""

REFINE = """Flow summary of network traffic flagged as malicious:
{flow}

Behavior observed in this traffic:
{behavior}

Candidate MITRE ATT&CK mappings, each annotated with the official ATT&CK name, tactics and
description retrieved from a local copy of the taxonomy. "error" is set when an automatic check found
a non-existent technique ID or a tactic that is not valid for the technique:
{candidates}

Refine the candidates:
1. Correct every candidate that has an error: fix the technique ID or the tactic so that the pair
   matches the official taxonomy, or replace it with the technique whose official definition fits
   the observed behavior.
2. Compare each candidate's official definition with the observed traffic. A technique must fit what
   the traffic actually shows, not only a keyword in the description.
3. Give each candidate a score between 0 and 1 for how well it matches the observed behavior, and
   return the candidates ranked from best to worst match (at most 5).
Return JSON: {{"ranked": [{{"technique_id": "Txxxx", "technique_name": "...", "tactic": "...",
"score": 0.0, "reason": "..."}}, ...]}}"""

VANILLA = """Behavior observed in network traffic flagged as malicious:
{behavior}

Map this behavior to MITRE ATT&CK. Return at most 5 tactic-technique pairs, most likely first.
Return JSON: {{"ranked": [{schema}, ...]}}"""

COT = """Behavior observed in network traffic flagged as malicious:
{behavior}

Map this behavior to MITRE ATT&CK. Think step by step before answering: (1) what the traffic shows,
(2) what the attacker is trying to achieve, (3) which ATT&CK tactics this corresponds to, (4) which
techniques of those tactics match best. Write this reasoning in the "reasoning" field, then return
at most 5 tactic-technique pairs, most likely first.
Return JSON: {{"reasoning": "...", "ranked": [{schema}, ...]}}"""
