from static.imports import *

_PAGE_NUMBER_RE = re.compile(
    r'^\s*(?:стр\.?|страница|page)?\s*\d+\s*(?:из\s*\d+)?\s*$',
    re.IGNORECASE
)

_WS_RE = re.compile(r'[ \t\u00A0]+')  # пробел/таб/nbsp


def _is_list_line(line: str) -> bool:
    # маркеры списков: "-", "•", "*", "1.", "1)", "а)", "A)"
    return bool(re.match(r'^\s*(?:[-•*]|(?:\d+|[A-Za-zА-Яа-яЁё])[.)])\s+\S+', line))


def _looks_like_heading(line: str) -> bool:
    s = line.strip()
    if len(s) < 6:
        return False
    # грубый эвристический признак заголовка: много верхнего регистра и нет точки в конце
    letters = [ch for ch in s if ch.isalpha()]
    if not letters:
        return False
    upper = sum(1 for ch in letters if ch.isupper())
    ratio = upper / max(1, len(letters))
    return ratio >= 0.75 and not s.endswith(".")


def normalize_page_text(text: str) -> str:
    if not text:
        return ""

    # 1) базовая чистка
    t = text
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    t = t.replace("\x00", "")          # нулевые байты
    t = t.replace("\u00ad", "")        # soft hyphen
    t = t.replace("\f", "\n")          # formfeed иногда встречается
    t = t.strip()

    # 2) строки -> нормализация пробелов
    raw_lines = [ln.strip() for ln in t.split("\n")]
    raw_lines = [ _WS_RE.sub(" ", ln).strip() for ln in raw_lines ]

    # убрать пустые линии по краям
    while raw_lines and raw_lines[0] == "":
        raw_lines.pop(0)
    while raw_lines and raw_lines[-1] == "":
        raw_lines.pop()

    # 3) убрать "стр. 12" / "12" (когда это явно номер страницы отдельной строкой)
    lines: list[str] = []
    for ln in raw_lines:
        if ln and _PAGE_NUMBER_RE.match(ln):
            continue
        lines.append(ln)

    # 4) собрать в абзацы, склеивая переносы внутри предложений
    out_parts: list[str] = []
    para: list[str] = []

    def flush_para():
        nonlocal para
        if not para:
            return
        # склейка строк внутри абзаца
        merged = para[0]
        for nxt in para[1:]:
            prev = merged

            # если следующий — пункт списка, то перенос сохраняем
            if _is_list_line(nxt):
                merged = prev.rstrip() + "\n" + nxt.strip()
                continue

            # если текущий выглядит как пункт списка — тоже не склеиваем
            if _is_list_line(prev.split("\n")[-1]):
                merged = prev.rstrip() + "\n" + nxt.strip()
                continue

            # перенос с дефисом: "выпол-\nнение" -> "выполнение"
            # склеиваем только если дефис стоит в конце и по обе стороны буквы/цифры
            if prev.endswith(("-", "‐", "-", "‒", "–", "—")) and len(prev) >= 2:
                if prev[-2].isalnum() and (nxt[:1].isalnum()):
                    merged = prev[:-1] + nxt.lstrip()
                    continue

            last_char = prev[-1:]  # может быть пусто
            # если похоже на конец предложения/структуры — сохраняем перенос
            if last_char in (".", "!", "?", "…", ":", ";"):
                merged = prev.rstrip() + "\n" + nxt.strip()
                continue

            # заголовки не склеиваем (чтобы не ломать структуру)
            if _looks_like_heading(prev) or _looks_like_heading(nxt):
                merged = prev.rstrip() + "\n" + nxt.strip()
                continue

            # иначе — считаем, что это перенос строки внутри предложения
            merged = prev.rstrip() + " " + nxt.strip()

        merged = _WS_RE.sub(" ", merged).strip()
        out_parts.append(merged)
        para = []

    for ln in lines:
        if ln == "":
            flush_para()
        else:
            para.append(ln)
    flush_para()

    # 5) итог: абзацы разделяем пустой строкой
    result = "\n\n".join(p for p in out_parts if p)
    return result.strip()


def strip_repeated_headers_footers(
    pages: list[dict],
    top_n: int = 2,
    bottom_n: int = 2,
    min_ratio: float = 0.6,
) -> list[dict]:
    """
    Находит повторяющиеся строки в верхних/нижних зонах страниц и удаляет их.
    Детерминированно: при одинаковом входе => одинаковый выход.
    """
    if not pages:
        return pages

    page_count = len(pages)
    need = max(2, int(page_count * min_ratio + 0.9999))  # ceil

    top_counter = Counter()
    bottom_counter = Counter()

    per_page_lines: list[list[str]] = []
    for p in pages:
        text = (p.get("text") or "")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        per_page_lines.append(lines)

        top_counter.update(lines[:top_n])
        bottom_counter.update(lines[-bottom_n:] if bottom_n > 0 else [])

    def is_removable(line: str) -> bool:
        if not line:
            return False
        if _PAGE_NUMBER_RE.match(line):
            return False
        # слишком короткие строки часто "шум"
        return len(line.strip()) >= 4

    top_remove = {ln for ln, c in top_counter.items() if c >= need and is_removable(ln)}
    bottom_remove = {ln for ln, c in bottom_counter.items() if c >= need and is_removable(ln)}

    normalized: list[dict] = []
    for idx, p in enumerate(pages):
        text = (p.get("text") or "")
        lines_all = text.splitlines()

        # Удаляем только если строка действительно в верхней/нижней зоне (чтобы случайно не вырезать из середины)
        # 1) верхняя зона: первые top_n непустых строк
        lines = [ln for ln in lines_all]

        # индексирование "окон" по непустым строкам
        nonempty_idx = [i for i, ln in enumerate(lines) if ln.strip() != ""]
        top_zone = set(nonempty_idx[:top_n])
        bottom_zone = set(nonempty_idx[-bottom_n:]) if bottom_n > 0 else set()

        out_lines: list[str] = []
        for i, ln in enumerate(lines):
            s = ln.strip()
            if i in top_zone and s in top_remove:
                continue
            if i in bottom_zone and s in bottom_remove:
                continue
            out_lines.append(ln)

        new_p = dict(p)
        new_p["text"] = "\n".join(out_lines).strip()
        normalized.append(new_p)

    return normalized


def normalize_pages(pages: list[dict], *, remove_headers_footers: bool = True) -> list[dict]:
    # 1) нормализуем текст каждой страницы
    norm = []
    for p in pages:
        new_p = dict(p)
        new_p["text"] = normalize_page_text(p.get("text") or "")
        norm.append(new_p)

    # 2) опционально вычищаем общие шапки/подвалы
    if remove_headers_footers:
        norm = strip_repeated_headers_footers(norm)

    return norm


def normalize_json_pages(input_json_path: str | Path, output_json_path: str | Path) -> None:
    input_json_path = Path(input_json_path)
    output_json_path = Path(output_json_path)
    output_json_path.parent.mkdir(parents=True, exist_ok=True)

    data: Any = json.loads(input_json_path.read_text(encoding="utf-8"))

    # поддержка двух форматов: [ ... ] или {"pages":[...]}
    if isinstance(data, list):
        pages = data
        wrapper = None
    elif isinstance(data, dict) and "pages" in data and isinstance(data["pages"], list):
        pages = data["pages"]
        wrapper = data
    else:
        raise ValueError("Ожидаю JSON формата list[{page,text}] или dict{'pages': list[...] }")

    normalized_pages = normalize_pages(pages, remove_headers_footers=True)

    if wrapper is None:
        out = normalized_pages
    else:
        out = dict(wrapper)
        out["pages"] = normalized_pages

    output_json_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

def extract_with_pymupdf(pdf_path: Path, password: str | None = None) -> list[dict]:
    try:
        import fitz  # PyMuPDF
    except ImportError:
        raise RuntimeError(
            "Не найден модуль PyMuPDF.\n"
            "Установите: pip install pymupdf"
        )

    doc = fitz.open(pdf_path)

    if doc.is_encrypted:
        if not password:
            print ("PDF зашифрован")
            exit(1)

    pages = []
    for i in range(doc.page_count):
        page = doc.load_page(i)
        text = page.get_text("text") or ""
        # Небольшая нормализация
        text = text.replace("\x00", "").strip()
        pages.append({"page": i + 1, "text": text})

    doc.close()
    return pages

def parcer(input_path: Path, output_path: Path) -> int:
    output_path = pathlib.Path(output_path)
    try:
        data = extract_with_pymupdf(pathlib.Path(input_path))
    except Exception as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 1

    output_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Готово: {output_path}")
    return 0


