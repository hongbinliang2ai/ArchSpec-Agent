"""本地查阅补充检索词。只改候选顺序，不能授予来源权限或认定答案适用。"""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ReadingFocus:
    terms: str
    evidence: tuple[tuple[str, ...], ...]
    excluded: tuple[str, ...] = ()

    def matches(self, text: str) -> bool:
        compact = re.sub(r"\s+", "", text)
        # 各组之间都须有原文字面证据。不同表达在同组内可以替换。
        return all(any(term in compact for term in alternatives) for alternatives in self.evidence) and not any(
            term in compact for term in self.excluded
        )


def reading_focuses(query: str) -> tuple[ReadingFocus, ...]:
    """把用户所用的部分简称和术语对齐到正文，不加入数值、版次或地名。"""
    result = []
    if re.search(r"厕所|卫生间|洗手间", query) and re.search(r"太远|多远|距离|服务半径", query):
        result.append(ReadingFocus("公用厕所 服务半径", (("厕所", "卫生间", "洗手间"), ("服务半径", "距离"))))
    if "热岛" in query:
        result.append(ReadingFocus("室外 热岛 强度", (("热岛",),)))
    if "雨水" in query and "径流" in query:
        result.append(ReadingFocus("雨水 径流 规划", (("雨水",), ("径流",))))
    if ("光污染" in query or re.search(r"照明|灯光|亮灯", query) and
            re.search(r"晃到|刺眼|眩光|扰邻", query) and re.search(r"附近|周边|邻近|相邻", query)):
        result.append(ReadingFocus("建筑 周边 道路 光污染", (("光污染",), ("周边", "邻近", "道路", "天空"))))
    if ("非机动车" not in query and re.search(r"车库|地库", query) and
            re.search(r"净空高度|净高", query) and re.search(r"坡道|斜坡|出入口|入口", query)):
        result.append(ReadingFocus("车辆 出入口 坡道 最小净高", (("车辆", "机动车"), ("坡道", "出入口"),
                                  ("净空高度", "净高")), ("非机动车",)))
    if re.search(r"轮椅|无障碍", query) and "门槛" in query:
        result.append(ReadingFocus("无障碍 门槛 门口 高差", (("门槛",), ("无障碍", "轮椅"))))
    if (re.search(r"设备|设备层", query) and re.search(r"楼层|是一层|这一层|设备层", query)
            and re.search(r"叫法|叫作|怎么称|定义|是什么", query)):
        result.append(ReadingFocus("设备层 设备 管道 操作 空间层", (("设备层",), ("设备", "管道"), ("操作", "空间层"))))
    if "坡道" in query and "平台" in query and re.search(r"起终点|起点|终点|休息", query):
        result.append(ReadingFocus("坡道 起点 终点 休息平台 通行净宽", (("坡道",), ("平台",), ("起点", "终点"))))
    return tuple(result[:2])


def focused_candidates(snapshots, query, *, ranking_version, index_dir):
    from archspec.official_documents.search import search_snapshots

    output = []
    for focus in reading_focuses(query):
        rows = search_snapshots(snapshots, focus.terms, 12,
                                ranking_version=ranking_version, index_dir=index_dir)["results"]
        match = next((row for row in rows if row.get("clause_number") and focus.matches(row["text"])), None)
        if match:
            output.append(match)
    return output
