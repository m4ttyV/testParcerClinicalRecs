from static.imports import *
"""
Deterministically fills "recommendation" (and optionally nested fields) in a questionnaire graph JSON
from a pre-normalized clinical guideline text JSON.

Input text JSON format (as prepared by the user):
[
  {"page": 1, "text": "..."},
  ...
]

Mapping YAML format:
rules:
  <NODE_ID>:
    segments:
      - start: <regex>
        end: <regex or null>
      - ...
    recommendation_extracts:
      - <regex>   # matched in concatenated segments, in order
      - ...
    field_extracts:
      <json.path>: <regex>

The script:
- extracts text sections using (start,end) regex pairs
- applies regex extractors in order
- normalizes whitespace, optionally removes citation brackets like [123, 5]
- writes an updated questionnaire JSON

Designed to be LLM-free and fully deterministic.
"""
RE_FLAGS = re.DOTALL | re.MULTILINE
CITATION_RE = re.compile(r"\[\s*\d+(?:\s*,\s*\d+)*\s*\]")


def load_text_pages(path: Path) -> List[Dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError("Text JSON must be a list of {page,text} objects")
    for item in data:
        if not isinstance(item, dict) or "text" not in item:
            raise ValueError("Each item must be an object with at least 'text'")
    return data


def join_pages(pages: List[Dict[str, Any]]) -> str:
    # Join in ascending page order if "page" exists and is sortable.
    def key_fn(x: Dict[str, Any]):
        p = x.get("page")
        return (p if isinstance(p, int) else 10**9)
    pages_sorted = sorted(pages, key=key_fn)
    return "\n\n".join(item.get("text", "") for item in pages_sorted)


def extract_segment(full_text: str, start_re: str, end_re: Optional[str]) -> str:
    m = re.search(start_re, full_text, RE_FLAGS)
    if not m:
        raise ValueError(f"Start pattern not found: {start_re}")
    start = m.start()
    if end_re:
        m2 = re.search(end_re, full_text[m.end():], RE_FLAGS)
        end = (m.end() + m2.start()) if m2 else len(full_text)
    else:
        end = len(full_text)
    return full_text[start:end]


def normalize_text(s: str, remove_citations: bool = True) -> str:
    s = s.replace("\u00a0", " ")  # NBSP
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n+", "\n", s)
    s = s.strip()
    if remove_citations:
        s = CITATION_RE.sub("", s)
        s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def first_match(text: str, pattern: str) -> str:
    m = re.search(pattern, text, RE_FLAGS)
    if not m:
        raise ValueError(f"Pattern not found: {pattern}")
    return m.group(0).strip()


def set_path(root: Dict[str, Any], path: str, value: Any) -> None:
    """
    Set value by dotted path, creating dicts as needed.
    Example: "parameters.evidence_level"
    """
    parts = path.split(".")
    cur: Any = root
    for p in parts[:-1]:
        if p not in cur or not isinstance(cur[p], dict):
            cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = value


def find_node_by_id(graph: Dict[str, Any], node_id: str) -> Optional[Dict[str, Any]]:
    nodes = graph.get("questionnaire_graph", {}).get("nodes", [])
    for n in nodes:
        if isinstance(n, dict) and n.get("id") == node_id:
            return n
    return None



def fill_graph(
    graph: Dict[str, Any],
    full_text: str,
    rules: Dict[str, Any],
    *,
    only_empty: bool = False,
    keep_citations: bool = False,
    strict: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Fill recommendations into an in-memory questionnaire graph.

    Returns:
        (updated_graph, report_dict)
    """
    errors: List[str] = []
    filled: List[str] = []

    for node_id, rule in rules.items():
        node = find_node_by_id(graph, node_id)
        if node is None:
            msg = f"Node not found in questionnaire: {node_id}"
            errors.append(msg)
            if strict:
                raise KeyError(msg)
            continue

        if only_empty and str(node.get("recommendation", "")).strip():
            continue

        # 1) build concatenated segment text
        seg_texts: List[str] = []
        for seg in (rule.get("segments") or []):
            try:
                seg_texts.append(extract_segment(full_text, seg["start"], seg.get("end")))
            except Exception as e:
                msg = f"{node_id}: segment error: {e}"
                errors.append(msg)
                if strict:
                    raise
        merged = "\n\n".join(seg_texts)
        merged = normalize_text(merged, remove_citations=not keep_citations)

        # 2) recommendation
        rec_parts: List[str] = []
        for pat in (rule.get("recommendation_extracts") or []):
            try:
                rec_parts.append(first_match(merged, pat))
            except Exception as e:
                msg = f"{node_id}: recommendation pattern error: {e}"
                errors.append(msg)
                if strict:
                    raise
        recommendation = normalize_text(" ".join(rec_parts), remove_citations=not keep_citations)
        if recommendation and recommendation[-1] not in ".!?":
            recommendation += "."

        if recommendation:
            node["recommendation"] = recommendation
            filled.append(node_id)

        # 3) extra fields
        field_extracts: Dict[str, str] = rule.get("field_extracts") or {}
        for path, pat in field_extracts.items():
            try:
                value = first_match(merged, pat)
                value = normalize_text(value, remove_citations=not keep_citations)
                set_path(node, path, value)
            except Exception as e:
                msg = f"{node_id}: field '{path}' pattern error: {e}"
                errors.append(msg)
                if strict:
                    raise

    report = {
        "filled_count": len(filled),
        "filled": filled,
        "errors_count": len(errors),
        "errors": errors,
    }
    return graph, report


def main(
    questionnaire: Path | str,
    text: Path | str,
    mapping: Path | str,
    out: Path | str | None = None,
    *,
    only_empty: bool = False,
    keep_citations: bool = False,
    strict: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Programmatic entry point (callable from another Python file).

    Args:
        questionnaire: path to questionnaire JSON
        text: path to normalized guideline pages JSON
        mapping: path to mapping YAML
        out: optional output path; if None, file is not written
        only_empty: fill only nodes where recommendation is empty
        keep_citations: keep [123] style citations in extracted text
        strict: raise on any missing node/pattern (useful for CI)

    Returns:
        (updated_graph, report_dict)
    """
    q_path = Path(questionnaire)
    t_path = Path(text)
    m_path = Path(mapping)
    out_path = Path(out) if out is not None else None

    pages = load_text_pages(t_path)
    full_text = join_pages(pages)

    with m_path.open("r", encoding="utf-8") as f:
        mapping_obj = yaml.safe_load(f) or {}
    rules: Dict[str, Any] = mapping_obj.get("rules", {})
    if not rules:
        raise ValueError("Mapping YAML has no 'rules'")

    with q_path.open("r", encoding="utf-8") as f:
        graph = json.load(f)

    graph, report = fill_graph(
        graph,
        full_text,
        rules,
        only_empty=only_empty,
        keep_citations=keep_citations,
        strict=strict,
    )

    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as f:
            json.dump(graph, f, ensure_ascii=False, indent=2)

    return graph, report


def cli_main(argv: Optional[List[str]] = None) -> None:
    """CLI wrapper (kept for backward compatibility)."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--questionnaire", required=True, type=Path)
    ap.add_argument("--text", required=True, type=Path)
    ap.add_argument("--mapping", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--only-empty", action="store_true", help="Fill only if recommendation is missing/empty")
    ap.add_argument("--keep-citations", action="store_true", help="Do not remove [123] style citations")
    ap.add_argument("--strict", action="store_true", default=False, help="Fail on any missing pattern (recommended for CI)")
    args = ap.parse_args(argv)

    _, report = main(
        args.questionnaire,
        args.text,
        args.mapping,
        args.out,
        only_empty=args.only_empty,
        keep_citations=args.keep_citations,
        strict=args.strict,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    cli_main()
