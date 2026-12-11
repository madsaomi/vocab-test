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
