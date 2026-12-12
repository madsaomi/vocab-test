"""Helpers for the staff SaaS screens (DESIGN.md §8): sorting, pagination, number formats.

Everything here is pure Python on data the views already loaded; nothing touches the database."""


def pct(part, total):
    """Whole-number percentage, rounded half up; None when there is nothing to divide by."""
    try:
        part, total = int(part), int(total)
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return None
    return (part * 200 + total) // (2 * total)


def pct_label(value):
    return f"{value}%" if value is not None else "—"


def tone_for_accuracy(value):
    if value is None:
        return "muted"
    if value >= 80:
        return "ok"
    if value >= 50:
        return "near"
    return "bad"


def query_string(request, **updates):
    """Current GET parameters with `updates` applied (a None value removes the key)."""
    params = request.GET.copy()
    for key, value in updates.items():
        if value is None:
            params.pop(key, None)
        else:
            params[key] = str(value)
    encoded = params.urlencode()
    return f"?{encoded}" if encoded else "?"


def sort_rows(rows, request, keys, *, param="sort", dir_param="dir"):
    """Sort `rows` by the ?sort= column when it is one of `keys`, else keep the given order.

    `keys` maps a column name to a key function. Rows with None sort last in either direction.
    Returns (rows, active_key, direction)."""
    key = request.GET.get(param, "")
    if key not in keys:
        return rows, "", ""
    descending = request.GET.get(dir_param) == "desc"

    def wrapped(row):
        value = keys[key](row)
        if isinstance(value, str):
            value = value.casefold().replace("ё", "е")
        return value

    present = [row for row in rows if keys[key](row) is not None]
    missing = [row for row in rows if keys[key](row) is None]
    present.sort(key=wrapped, reverse=descending)
    return present + missing, key, "desc" if descending else "asc"


def paginate(items, request, *, param="page", per_page=20, fragment=""):
    """Slice `items` by ?page= and describe the pager for templates/staff/_pager.html."""
    items = list(items)
    total = len(items)
    pages = max(1, -(-total // per_page))
    try:
        page = int(request.GET.get(param, "1"))
    except ValueError:
        page = 1
    page = min(max(page, 1), pages)
    start = (page - 1) * per_page
    chunk = items[start:start + per_page]

    def url(number):
        return query_string(request, **{param: None if number == 1 else number}) + fragment

    pager = {
        "page": page,
        "pages": pages,
        "total": total,
        "first": start + 1 if total else 0,
        "last": start + len(chunk),
        "prev": url(page - 1) if page > 1 else None,
        "next": url(page + 1) if page < pages else None,
        "links": [
            {"n": number, "url": url(number), "current": number == page}
            for number in range(1, pages + 1)
            if number in (1, pages) or abs(number - page) <= 2
        ],
        "show": pages > 1,
    }
    return chunk, pager


def kpi(label, value, sub="", tone="", href=None, bar=None, bar_tone=""):
    """One KPI card: big number, caption, an explanation line and an optional share bar (0-100)."""
    return {"label": label, "value": value, "sub": sub, "tone": tone, "css": f"kpi-{tone}" if tone else "", "href": href,
            "bar": bar, "bar_tone": bar_tone}


def plural(count, one, few, many):
    mod10, mod100 = abs(count) % 10, abs(count) % 100
    if mod10 == 1 and mod100 != 11:
        form = one
    elif 2 <= mod10 <= 4 and not (12 <= mod100 <= 14):
        form = few
    else:
        form = many
    return f"{count} {form}"


# --- Lists that may grow to 100+ rows (DESIGN.md §9): search, filter tabs, pagination -------------

LIST_SEARCH_MAX = 80
LIST_PER_PAGE = 25
_LIST_HIDDEN_SKIP = frozenset({"q", "show", "page", "rpage", "epage", "npage", "notice"})


def fold_text(value):
    """Case-insensitive, ё = е comparison form."""
    return str(value or "").casefold().replace("ё", "е")


def list_search(request, param="q"):
    """The cleaned `?q=` (at most 80 characters, no control characters); anything odd means no search."""
    from apps.core.validation import InputError, clean_text

    raw = request.GET.get(param, "")
    if not isinstance(raw, str):
        return ""
    try:
        return clean_text(raw.strip()[:LIST_SEARCH_MAX], max_len=LIST_SEARCH_MAX, min_len=0)
    except InputError:
        return ""


def search_rows(rows, query, text):
    """Rows whose `text(row)` contains every word of `query` (case-insensitive, ё = е)."""
    words = fold_text(query).split()
    if not words:
        return list(rows)
    kept = []
    for row in rows:
        haystack = fold_text(text(row))
        if all(word in haystack for word in words):
            kept.append(row)
    return kept


def _hidden_params(request):
    hidden = []
    for key, values in request.GET.lists():
        if key in _LIST_HIDDEN_SKIP or len(key) > 40:
            continue
        for value in values[:3]:
            hidden.append((key, value[:200]))
    return hidden[:20]


def staff_list(rows, request, *, text, tabs=(), per_page=LIST_PER_PAGE, show_param="show", page_param="page",
               search_label="Поиск по имени", fragment=""):
    """Search + filter tabs + pagination for one list of rows.

    `tabs` is a sequence of (key, label, predicate); the first tab is the default («Все»), its
    predicate may be None. Tab counts are computed after the search. Returns
    (rows of the current page, dict for templates/staff/_list_toolbar.html and _pager.html)."""
    rows = list(rows)
    query = list_search(request)
    searched = search_rows(rows, query, text)

    keys = [key for key, _label, _predicate in tabs]
    default = keys[0] if keys else ""
    active = request.GET.get(show_param, default)
    if active not in keys:
        active = default
    tab_ui = []
    matched = searched
    for key, label, predicate in tabs:
        subset = searched if predicate is None else [row for row in searched if predicate(row)]
        if key == active:
            matched = subset
        tab_ui.append({
            "key": key,
            "label": label,
            "count": len(subset),
            "active": key == active,
            "url": query_string(request, **{show_param: None if key == default else key, page_param: None}) + fragment,
        })

    chunk, pager = paginate(matched, request, param=page_param, per_page=per_page, fragment=fragment)
    ui = {
        "query": query,
        "show": active if active != default else "",
        "tabs": tab_ui if len(tab_ui) > 1 else [],
        "hidden": _hidden_params(request),
        "search_label": search_label,
        "search_max": LIST_SEARCH_MAX,
        "matched": len(matched),
        "total": len(rows),
        "empty": not matched,
        "searching": bool(query),
        "filtered": active != default,
        "reset_search_url": query_string(request, q=None, **{page_param: None}) + fragment,
        "reset_all_url": query_string(request, q=None, **{show_param: None, page_param: None}) + fragment,
    }
    return chunk, ui, pager
