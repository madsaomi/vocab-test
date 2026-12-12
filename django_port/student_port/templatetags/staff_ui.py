"""Template tags for the staff screens: icons, sort headers and chart-free SVG charts.

CSP forbids inline styles, so sizes go into SVG attributes only."""
from django import template
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

from student_port.staff_ui import query_string

register = template.Library()

ICONS = {
    "overview": '<path d="M3 13h7V3H3zM14 21h7V11h-7zM14 3v5h7V3zM3 21h7v-5H3z"/>',
    "groups": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8"/>',
    "student": '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
    "book": '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5z"/><path d="M4 19.5A2.5 2.5 0 0 0 6.5 22H20v-5"/>',
    "repeat": '<path d="M17 2l4 4-4 4"/><path d="M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4"/><path d="M21 13v2a3 3 0 0 1-3 3H3"/>',
    "debt": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "parents": '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    "mic": '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M19 10v1a7 7 0 0 1-14 0v-1M12 18v4M8 22h8"/>',
    "menu": '<path d="M4 6h16M4 12h16M4 18h16"/>',
    "key": '<circle cx="8" cy="15" r="4"/><path d="M10.8 12.2L21 2M16 7l3 3"/>',
    "logout": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
}


@register.simple_tag
def icon(name, size=18):
    body = ICONS.get(name, ICONS["overview"])
    return mark_safe(
        f'<svg class="icon" width="{int(size)}" height="{int(size)}" viewBox="0 0 24 24" fill="none" '
        f'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
        f'aria-hidden="true" focusable="false">{body}</svg>'
    )


@register.simple_tag(takes_context=True)
def sort_th(context, key, label, num=False, default_dir="asc", link_only=False):
    """A sortable <th>: a GET link that toggles the direction of the active column."""
    request = context["request"]
    active = context.get("sort_key", "")
    direction = context.get("sort_dir", "")
    if active == key:
        next_dir = "asc" if direction == "desc" else "desc"
        aria = "descending" if direction == "desc" else "ascending"
        mark = "▼" if direction == "desc" else "▲"
    else:
        next_dir = default_dir
        aria = "none"
        mark = ""
    url = query_string(request, sort=key, dir=next_dir, page=None)
    classes = "num" if num else ""
    suffix = format_html(' <span class="sort-mark" aria-hidden="true">{}</span>', mark) if mark else ""
    link = format_html('<a class="sort-link" href="{}">{}{}</a>', url, label, suffix)
    if link_only:
        return link
    return format_html('<th scope="col" class="{}" aria-sort="{}">{}</th>', classes, aria, link)


def _num(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


@register.simple_tag
def share_bar(value, tone=""):
    """Horizontal share bar 0-100 (the number is printed by the template next to it)."""
    width = min(100, _num(value))
    tone = tone if tone in ("ok", "bad", "near", "muted") else "base"
    return mark_safe(
        '<svg class="share share-{tone}" viewBox="0 0 100 8" preserveAspectRatio="none" '
        'role="img" aria-label="{w}%" focusable="false">'
        '<rect class="share-track" x="0" y="0" width="100" height="8" rx="4"/>'
        '<rect class="share-fill" x="0" y="0" width="{w}" height="8" rx="4"/></svg>'.format(tone=tone, w=width)
    )


@register.simple_tag
def day_bars(series, height=110):
    """Vertical bars: series is a list of {label, value, value2?, tone?}. Numbers sit above bars."""
    series = list(series or [])
    if not series:
        return ""
    slot, top, bottom = 34, 18, 18
    plot = int(height) - top - bottom
    peak = max((_num(item.get("value")) + _num(item.get("value2")) for item in series), default=0) or 1
    width = max(slot * len(series), 120)
    parts = [
        f'<svg class="chart chart-bars" viewBox="0 0 {width} {int(height)}" role="img" focusable="false" '
        f'aria-label="График по дням">'
    ]
    parts.append(f'<line class="chart-axis" x1="0" y1="{top + plot}" x2="{width}" y2="{top + plot}"/>')
    for index, item in enumerate(series):
        main, extra = _num(item.get("value")), _num(item.get("value2"))
        x = index * slot + 6
        bar_w = slot - 12
        main_h = round(plot * main / peak)
        extra_h = round(plot * extra / peak)
        tone = item.get("tone") if item.get("tone") in ("ok", "bad", "near", "muted") else "base"
        base_y = top + plot
        if main:
            parts.append(
                f'<rect class="bar bar-{tone}" x="{x}" y="{base_y - main_h}" width="{bar_w}" '
                f'height="{max(main_h, 1)}" rx="2"/>'
            )
        if extra:
            parts.append(
                f'<rect class="bar bar-bad" x="{x}" y="{base_y - main_h - extra_h}" width="{bar_w}" '
                f'height="{max(extra_h, 1)}" rx="2"/>'
            )
        total = main + extra
        parts.append(
            f'<text class="chart-num" x="{x + bar_w / 2}" y="{base_y - main_h - extra_h - 4}" '
            f'text-anchor="middle">{total}</text>'
        )
        parts.append(
            f'<text class="chart-lab" x="{x + bar_w / 2}" y="{int(height) - 4}" text-anchor="middle">'
            f'{escape(item.get("label", ""))}</text>'
        )
    parts.append("</svg>")
    return mark_safe("".join(parts))


@register.simple_tag
def sparkline(values, label="Динамика"):
    """Tiny polyline for a table cell; at least two points are needed."""
    points = [_num(v) for v in (values or [])]
    if len(points) < 2:
        return mark_safe('<span class="tone-muted">—</span>')
    w, h, pad = 80, 24, 3
    peak = max(points) or 1
    step = (w - 2 * pad) / (len(points) - 1)
    coords = " ".join(
        f"{round(pad + i * step, 1)},{round(h - pad - (h - 2 * pad) * v / peak, 1)}"
        for i, v in enumerate(points)
    )
    return format_html(
        '<svg class="spark" width="{}" height="{}" viewBox="0 0 {} {}" role="img" aria-label="{}" focusable="false">'
        '<polyline points="{}"/></svg>',
        w, h, w, h, label, coords,
    )
