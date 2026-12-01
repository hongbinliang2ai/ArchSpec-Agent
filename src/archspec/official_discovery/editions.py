"""明确年版请求的原字绑定；不以编号年份、发布日期或摘要证明年版。"""
import re

EDITION = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*年?\s*版")
_GAP = re.compile(r"[\s《》〈〉（）()的]*")


def bind_editions(query, spans):
    """紧邻公开引用才绑定；多个可能目标或无法对应的年版明确保持未解决。"""
    rows = []
    for match in EDITION.finditer(query):
        # 已登记题名内部的年版属于题名原字，仍由原题名合同保护。
        if any(start <= match.start() and match.end() <= end for start, end, _ in spans):
            continue
        candidates = set()
        ambiguous = False
        for start, end, targets in spans:
            gap = query[end:match.start()] if end <= match.start() else (
                query[match.end():start] if match.end() <= start else None)
            if gap is None or not _GAP.fullmatch(gap):
                continue
            if len(targets) == 1:
                candidates.add(targets[0])
            else:
                ambiguous = True
        target = next(iter(candidates)) if len(candidates) == 1 and not ambiguous else ("UNRESOLVED", "")
        rows.append((*target, match[1]))
    return tuple(dict.fromkeys(rows))


def source_editions(code, title):
    """只读当前来源两个主字段中的显式年版，不能从标准编号后缀借年份。"""
    return {match[1] for value in (code, title) if isinstance(value, str) for match in EDITION.finditer(value)}


def without_editions(value):
    """只供书名/编号身份核对；对外原字段和原件完全不改。"""
    if not isinstance(value, str):
        return value
    return re.sub(r"[（(]\s*[）)]", "", EDITION.sub("", value)).strip()

def edition_title_key(title):
    """固定书目键保留城市和全名，只归一化年版表示与空格。"""
    return re.sub(r"\s+", "", without_editions(title)) if isinstance(title, str) else ""


def bound_edition_title(query, targets, editions):
    """只接受书名号内明确绑定到唯一公共题名的完整地方书名。"""
    if len(targets) != 1 or targets[0][0] != "TITLE" or len(editions) != 1:
        return None
    kind, target, year = editions[0]
    if (kind, target) != tuple(targets[0]):
        return None
    titles = re.findall(r"《([^《》]{4,120})》", query)
    if len(titles) != 1 or source_editions("", titles[0]) != {year}:
        return None
    title_key = edition_title_key(titles[0])
    target_key = edition_title_key(target)
    # 短题名本身和带其他后缀的文件都不能触发本地完整书名匹配。
    if not target_key or title_key == target_key or not title_key.endswith(target_key):
        return None
    return title_key
