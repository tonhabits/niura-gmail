"""Email card renderer compatible with owner-mail.py's "Capy request" style.

A card has an uppercase label, title, full report body, option cards with
concrete details, an automatic "Isi sendiri" card, a recommendation line and
a reply button. Digest emails bundle several cards with per-card anchors.
"""
from __future__ import annotations

import html
import re
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

TO = "opensukini16575@gmail.com"


def _now_iso(now: Optional[float] = None) -> str:
    dt = datetime.fromtimestamp(now, tz=timezone.utc) if now is not None else datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M UTC")


def inline(text: str) -> str:
    s = html.escape(text or "")
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(
        r"`([^`]+)`",
        r'<code style="background:#f4f4f5;padding:1px 4px;border-radius:4px;font-size:13px;">\1</code>',
        s,
    )
    s = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        r'<a href="\2" style="color:#0969da;">\1</a>',
        s,
    )
    return s


def md_to_html(text: str, size: int = 15, color: str = "#3f3f46", gap: int = 12) -> str:
    out: List[str] = []
    lines = (text or "").splitlines()
    in_list: Optional[str] = None
    for raw in lines:
        line = raw.rstrip()
        m_ul = re.match(r"^\s*[-*]\s+(.*)$", line)
        m_ol = re.match(r"^\s*(\d+)\.\s+(.*)$", line)
        if m_ul or m_ol:
            tag = "ul" if m_ul else "ol"
            if in_list != tag:
                if in_list:
                    out.append("</%s>" % in_list)
                out.append(
                    '<%s style="margin:0 0 %dpx;padding-left:20px;font-size:%dpx;line-height:1.55;color:%s;">'
                    % (tag, gap, size, color)
                )
                in_list = tag
            item = m_ul.group(1) if m_ul else m_ol.group(2)
            out.append('<li style="margin:2px 0;">%s</li>' % inline(item))
            continue
        if in_list:
            out.append("</%s>" % in_list)
            in_list = None
        if not line.strip():
            continue
        if line.startswith("### ") or line.startswith("## "):
            txt = line[4:] if line.startswith("### ") else line[3:]
            out.append(
                '<div style="font-size:11px;font-weight:700;color:#71717a;text-transform:uppercase;'
                'letter-spacing:.06em;margin:14px 0 5px;">%s</div>' % inline(txt)
            )
        elif line.startswith("> "):
            out.append(
                '<div style="border-left:3px solid #d4d4d8;padding:2px 0 2px 10px;margin:0 0 %dpx;'
                'font-size:%dpx;line-height:1.5;color:#52525b;">%s</div>'
                % (gap, size, inline(line[2:]))
            )
        else:
            out.append(
                '<p style="font-size:%dpx;line-height:1.55;color:%s;margin:0 0 %dpx;">%s</p>'
                % (size, color, gap, inline(line))
            )
    if in_list:
        out.append("</%s>" % in_list)
    return "".join(out)


def mailto(subject: str, body: str) -> str:
    q = urllib.parse.urlencode({"subject": subject, "body": body})
    return "mailto:%s?%s" % (TO, q)


def norm_option(opt: Any) -> Dict[str, Any]:
    if isinstance(opt, dict):
        title = str(opt.get("title") or opt.get("label") or "").strip()
        detail = str(opt.get("detail") or opt.get("desc") or opt.get("description") or "").strip()
        rec = bool(opt.get("recommend") or opt.get("recommended") or "rekomendasi" in title.lower())
        tag = str(opt.get("tag") or "").strip()
        title = re.sub(r"\s*\*?\(?rekomendasi\)?\*?\s*", " ", title, flags=re.IGNORECASE).strip()
        return {"title": title, "detail": detail, "recommend": rec, "tag": tag}
    raw = str(opt).strip()
    rec = "rekomendasi" in raw.lower()
    clean = re.sub(r"\s*\*?\(?rekomendasi\)?\*?\s*", " ", raw, flags=re.IGNORECASE).strip()
    for sep in (" — ", " - ", ": "):
        if sep in clean:
            head, desc = clean.split(sep, 1)
            return {"title": head.strip(), "detail": desc.strip(), "recommend": rec, "tag": ""}
    return {"title": clean, "detail": "", "recommend": rec, "tag": ""}


def kind_label(kind: str, sender: str) -> str:
    is_capy = sender.lower().startswith("capy")
    if kind == "request":
        return "🫘 Capy request" if is_capy else "🫘 Freepi request"
    if kind == "report":
        return "📊 Laporan harian" if is_capy else "📊 Laporan"
    return "📋 Capy summary" if is_capy else "📋 Freepi summary"


def kind_word(kind: str) -> str:
    return {"request": "request", "report": "report", "summary": "summary"}.get(kind, "summary")


def subject_for(payload: Dict[str, Any]) -> str:
    sender = str(payload.get("sender") or "Capy Agent")
    kind = str(payload.get("kind") or "summary").lower()
    title = str(payload.get("title") or "").strip()
    explicit = str(payload.get("subject") or "").strip()
    if explicit:
        return explicit
    default_title = "butuh keputusan" if kind == "request" else ("laporan harian" if kind == "report" else "laporan")
    return "[%s] %s — %s" % (sender, kind_word(kind), title or default_title)


def _body_html(payload: Dict[str, Any]) -> str:
    if payload.get("html"):
        return str(payload["html"])
    context = str(payload.get("context") or payload.get("body") or "")
    parts: List[str] = []
    if context:
        if str(payload.get("kind") or "summary").lower() == "request":
            parts.append(
                '<div style="font-size:11px;font-weight:700;color:#71717a;text-transform:uppercase;'
                'letter-spacing:.06em;margin:4px 0 6px;">Laporan</div>'
            )
        parts.append(md_to_html(context))
    return "".join(parts)


def _body_plain(payload: Dict[str, Any]) -> str:
    if payload.get("text"):
        return str(payload["text"])
    return str(payload.get("context") or payload.get("body") or "")


def _card_inner_html(
    payload: Dict[str, Any],
    now_iso: str,
    subject: str,
    event_id: str,
    include_ref: bool,
) -> str:
    sender = str(payload.get("sender") or "Capy Agent")
    kind = str(payload.get("kind") or "summary").lower()
    title = str(payload.get("title") or "").strip()
    recommendation = str(payload.get("recommendation") or "")
    extra = str(payload.get("extra") or "")
    is_req = kind == "request"
    is_capy = sender.lower().startswith("capy")
    via = "Capy" if is_capy else "freepi"
    label = kind_label(kind, sender)
    reply_subject = "Re: " + subject

    parts: List[str] = [
        '<div style="font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#71717a;font-weight:700;">%s</div>'
        % label,
        '<div style="font-size:12px;color:#a1a1aa;margin:4px 0 0;">%s · via %s · %s</div>'
        % (html.escape(sender), via, now_iso),
        '<h1 style="font-size:22px;line-height:1.3;margin:10px 0 12px;color:#18181b;font-weight:700;">%s</h1>'
        % html.escape(title),
    ]
    body = _body_html(payload)
    if body:
        parts.append(body)

    opts_raw = payload.get("options") or []
    opts = [norm_option(o) for o in opts_raw]
    if opts:
        parts.append(
            '<div style="font-size:11px;font-weight:700;color:#71717a;text-transform:uppercase;'
            'letter-spacing:.06em;margin:18px 0 8px;">Pilihan</div>'
        )
        for i, o in enumerate(opts, 1):
            star = (
                ' <span style="color:#16a34a;font-weight:700;font-size:12px;">⭐ rekomendasi</span>'
                if o["recommend"]
                else ""
            )
            tag = (
                ' <span style="display:inline-block;background:#f4f4f5;color:#52525b;border-radius:6px;'
                'padding:1px 6px;font-size:11px;font-weight:700;margin-left:4px;">%s</span>'
                % html.escape(o["tag"])
                if o["tag"]
                else ""
            )
            detail_html = ""
            if o["detail"]:
                detail_html = '<div style="margin-top:6px;">%s</div>' % md_to_html(
                    o["detail"], size=13, color="#52525b", gap=6
                )
            reply_body = "Pilihan: %d. %s\n" % (i, o["title"])
            if include_ref:
                reply_body += "Kartu: %s\n" % event_id
            reply_body += "Tambahan opsional: "
            href = mailto(reply_subject, reply_body)
            parts.append(
                '<a href="%s" style="display:block;text-decoration:none;border:1px solid #d4d4d8;'
                'border-radius:12px;padding:12px 14px;margin:0 0 8px;color:#18181b;">'
                '<b style="font-size:15px;">%d. %s</b>%s%s%s</a>'
                % (html.escape(href, quote=True), i, inline(o["title"]), star, tag, detail_html)
            )
        self_body = "Isi sendiri: "
        if include_ref:
            self_body = "Isi sendiri: \nKartu: %s\n" % event_id
        href_self = mailto(reply_subject, self_body)
        parts.append(
            '<a href="%s" style="display:block;text-decoration:none;border:1px dashed #a1a1aa;'
            'border-radius:12px;padding:12px 14px;margin:0 0 16px;color:#18181b;">'
            '<b style="font-size:15px;">%d. Isi sendiri</b><div style="margin-top:6px;">'
            '<p style="font-size:13px;line-height:1.5;color:#52525b;margin:0 0 6px;">'
            "Tulis jawaban atau instruksi custom langsung di balasan email ini.</p>"
            '<p style="font-size:13px;line-height:1.5;color:#52525b;margin:0;">'
            "Balasan masuk ke inbox Gmail owner → diteruskan otomatis ke Captain → thread asal (tanpa buka web).</p>"
            "</div></a>" % (html.escape(href_self, quote=True), len(opts) + 1)
        )
    if recommendation:
        parts.append(
            '<p style="font-size:14px;line-height:1.5;color:#3f3f46;margin:0 0 12px;">'
            "<strong>Rekomendasi:</strong> %s</p>" % inline(recommendation)
        )
    if extra:
        parts.append(md_to_html(extra))
    if is_req or opts:
        reply_body = "Pilihan: \nTambahan opsional: "
        if include_ref:
            reply_body = "Pilihan: \nKartu: %s\nTambahan opsional: " % event_id
        parts.append(
            '<a href="%s" style="display:block;text-align:center;background:#18181b;color:#ffffff;'
            'text-decoration:none;border-radius:12px;padding:14px 16px;font-weight:700;font-size:15px;">'
            "Balas email ini →</a>" % html.escape(mailto(reply_subject, reply_body), quote=True)
        )
        parts.append(
            '<p style="font-size:12px;color:#a1a1aa;margin:16px 0 0;">Balas dengan nomor pilihan '
            "(contoh: <b>Pilihan: 2</b>) plus tambahan opsional, atau <b>Isi sendiri: ...</b> untuk instruksi custom. "
            "Balasan diteruskan otomatis ke Captain lalu ke thread asal. Jika tidak ada balasan dalam 5 menit, "
            "loop memilih opsi rekomendasi.</p>"
        )
    else:
        parts.append(
            '<p style="font-size:12px;color:#a1a1aa;margin:16px 0 0;">Email otomatis dari %s · balas email ini untuk menjawab.</p>'
            % html.escape(sender)
        )
    return "".join(parts)


def _card_plain(
    payload: Dict[str, Any],
    now_iso: str,
    subject: str,
    event_id: str,
    include_ref: bool,
) -> str:
    sender = str(payload.get("sender") or "Capy Agent")
    kind = str(payload.get("kind") or "summary").lower()
    title = str(payload.get("title") or "").strip()
    is_req = kind == "request"
    is_capy = sender.lower().startswith("capy")
    via = "Capy" if is_capy else "freepi"
    plain = ["%s — %s" % (sender, "butuh keputusan" if is_req else "laporan turn"), "", title, ""]
    if include_ref:
        plain.append("Kartu: %s" % event_id)
    body = _body_plain(payload)
    if body:
        plain.append(("LAPORAN:\n" + body) if is_req else body)
    opts = [norm_option(o) for o in (payload.get("options") or [])]
    if opts:
        plain.append("")
        plain.append("Pilihan:")
        for i, o in enumerate(opts, 1):
            star = " (rekomendasi)" if o["recommend"] else ""
            plain.append("%d. %s%s" % (i, o["title"], star))
            if o["detail"]:
                for dl in o["detail"].splitlines():
                    if dl.strip():
                        plain.append("   " + dl.strip())
        plain.append("%d. Isi sendiri — balas email ini dengan jawaban atau instruksi custom." % (len(opts) + 1))
    recommendation = str(payload.get("recommendation") or "")
    if recommendation:
        plain.extend(["", "Rekomendasi: " + recommendation])
    extra = str(payload.get("extra") or "")
    if extra:
        plain.extend(["", extra])
    if is_req:
        plain.extend(
            [
                "",
                "Balas email ini dengan pilihan (contoh: Pilihan: 2) + tambahan opsional (subject: Re: %s). "
                "Jika tidak ada balasan dalam 5 menit, loop memilih opsi rekomendasi." % subject,
            ]
        )
    plain.extend(["", "Dikirim oleh: %s · %s · via %s" % (sender, now_iso, via)])
    return "\n".join(plain)


def _document(inner: str) -> str:
    return (
        '<!DOCTYPE html><html lang="id"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;padding:0;background:#f4f4f5;">'
        '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" '
        'style="background:#f4f4f5;padding:24px 12px;"><tr><td align="center">%s</td></tr></table>'
        "</body></html>" % inner
    )


def _card_table(
    payload: Dict[str, Any],
    now_iso: str,
    subject: str,
    event_id: str,
    include_ref: bool,
    anchor_id: Optional[str] = None,
) -> str:
    inner = _card_inner_html(payload, now_iso, subject, event_id, include_ref)
    table = (
        '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" '
        'style="max-width:600px;background:#ffffff;border:1px solid #e4e4e7;border-radius:16px;">'
        '<tr><td style="padding:24px 24px 20px 24px;font-family:-apple-system,Segoe UI,Roboto,Helvetica,'
        'Arial,sans-serif;">%s</td></tr></table>' % inner
    )
    if anchor_id:
        return '<div id="%s" data-niura-card="%s">%s</div>' % (anchor_id, html.escape(event_id), table)
    return table


def render_email(
    payload: Dict[str, Any],
    event_id: str,
    now: Optional[float] = None,
) -> Tuple[str, str, str]:
    now_iso = _now_iso(now)
    subject = subject_for(payload)
    if payload.get("html") and not payload.get("options") and not payload.get("recommendation") and not payload.get("extra"):
        html_body = str(payload["html"])
        plain = _body_plain(payload)
        if not plain:
            plain = re.sub(r"<[^>]+>", " ", html_body)
        return subject, html_body, plain
    table = _card_table(payload, now_iso, subject, event_id, include_ref=False)
    html_body = _document(table)
    plain = _card_plain(payload, now_iso, subject, event_id, include_ref=False)
    return subject, html_body, plain


def render_digest(
    loaded: Sequence[Tuple[str, Dict[str, Any]]],
    now: Optional[float] = None,
) -> Tuple[str, str, str]:
    now_iso = _now_iso(now)
    first_payload = loaded[0][1]
    first_sender = str(first_payload.get("sender") or "Capy Agent")
    subject = "[%s] digest — %d kartu" % (first_sender, len(loaded))

    toc_items: List[str] = []
    cards_html: List[str] = []
    cards_plain: List[str] = []
    for idx, (event_id, payload) in enumerate(loaded, 1):
        card_subject = subject_for(payload)
        title = str(payload.get("title") or card_subject)
        anchor = "niura-card-%s" % event_id
        kind = str(payload.get("kind") or "summary").lower()
        toc_items.append(
            '<li style="margin:3px 0;"><a href="#%s" style="color:#0969da;font-size:14px;text-decoration:none;">'
            "%d. %s <span style=\"color:#a1a1aa;font-size:12px;\">(%s)</span></a></li>"
            % (anchor, idx, html.escape(title), html.escape(kind))
        )
        cards_html.append(
            '<div style="margin:0 0 18px;">%s</div>'
            % _card_table(payload, now_iso, card_subject, event_id, include_ref=True, anchor_id=anchor)
        )
        cards_plain.append(
            "=== Kartu %d · %s · %s ===\n%s"
            % (idx, event_id, kind, _card_plain(payload, now_iso, card_subject, event_id, include_ref=True))
        )

    header = (
        '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" '
        'style="max-width:600px;background:#ffffff;border:1px solid #e4e4e7;border-radius:16px;margin:0 0 18px;">'
        '<tr><td style="padding:22px 24px;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;">'
        '<div style="font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#71717a;font-weight:700;">'
        "📬 Niura digest</div>"
        '<div style="font-size:12px;color:#a1a1aa;margin:4px 0 0;">%s · %d kartu dalam 1 email · hemat kuota</div>'
        '<h1 style="font-size:20px;line-height:1.3;margin:10px 0 10px;color:#18181b;font-weight:700;">'
        "Digest — %d kartu</h1>"
        '<div style="font-size:11px;font-weight:700;color:#71717a;text-transform:uppercase;'
        'letter-spacing:.06em;margin:6px 0 6px;">Daftar kartu</div>'
        '<ul style="margin:0;padding-left:20px;">%s</ul>'
        "</td></tr></table>"
        % (html.escape(first_sender), len(loaded), len(loaded), "".join(toc_items))
    )

    html_body = _document(header + "".join(cards_html))
    plain = (
        "Niura digest — %d kartu dalam 1 email\nDikirim oleh: %s · %s\n\n%s"
        % (len(loaded), first_sender, now_iso, "\n\n".join(cards_plain))
    )
    return subject, html_body, plain
