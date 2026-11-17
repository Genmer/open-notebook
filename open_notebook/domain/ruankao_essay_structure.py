"""软考论文结构识别（一期纯规则引擎，ADR-021）。

无 IO：只依赖 stdlib，供 API 服务与来源列表预筛共用。offset 口径为
Unicode code point 下标（与 text_anchor 一致），不变量：
``full_text[start_offset:end_offset]`` 恒等于该段文本、
``char_count == end_offset - start_offset``、相邻段缝隙只含空白。
"""

import re
from dataclasses import dataclass, field
from typing import List, Optional

ABSTRACT_LEN = (200, 320)
TOTAL_LEN = (2000, 2800)
TOTAL_HARD_GATE = (1000, 4200)
ARG_GROUPS = (2, 4)
# 来源列表预筛用的超集长度带：string::len 的字节/字符语义差异都在带内
PREFILTER_LEN_WINDOW = (1000, 12600)

SECTION_TYPES = (
    "abstract",
    "background",
    "q2",
    "arg1",
    "arg2",
    "arg3",
    "arg4",
    "closing",
)

# 零宽字符（U+200B-200D/FEFF）在部分编辑器导出的 md 语料中充当"空行"，Python/JS
# 的空白类都不含它们，切段与缝隙校验需显式放行
_ZW_CHARS = "\u200b\u200c\u200d\ufeff"
_MD_DECOR_RE = re.compile(r"^[\s#*>]+")
_TITLE_RE = re.compile(r"^#{1,6}\s")
# 摘要头收紧为强形态：全角括号闭合（【摘要】）或带冒号（**摘要:** / 摘要：），
# 裸「摘要写作要点」类段首不得命中
_ABSTRACT_HEADER_RE = re.compile(r"^(?:【\s*摘要\s*】|摘要\s*[:：]|摘要\s*$)")
_ABSTRACT_KEYWORDS = ("关键词", "关键字")
_Q2_MARKERS = ("第二问", "问题2", "问题二")
_CLOSING_HEADER_RE = re.compile(
    r"^[\s【\[]*(?:结束语|总结|综上所述|结语)[\s】\]]*[:：]?"
)
# 组首序列词：固定词 + 「第N/其N/中文数字/阿拉伯数字」后必须跟顿号/逗号/点号
# 分隔或行尾，以免把「第二问」「第三段」误当论点开组；「一、」「二、」「1.」
# 「1、」式小标题是希赛/芝士架构范文的论点标记惯例
_SEQ_WORD_RE = re.compile(
    r"^(?:首先|其次|再次|最后|其一|其二|第[一二三四五六七八九十]+(?=[、，,．.。:：]|$)|[一二三四五六七八九十]+(?=[、，,．.])|[0-9]{1,2}(?=[、．.]))"
)
_CLOSING_LEN = (300, 500)
_ARG_LEN_BAND = (350, 650)
_ARG_LEN_STEP = 200
_APPROX_MIN_LEN = 700
_ARG_TARGET_LEN = 500
# 散文式小节标题（「项目背景」「DevSecOps 的重要性」）：短段且尾部无标点，
# 与序列词同权重开新论点组——无序列词的 AI 生成/新版范文靠它分组
_SHORT_HEADING_MAX = 20


def _is_short_heading(text: str) -> bool:
    stripped = _strip_md(text)
    if not stripped or len(stripped) > _SHORT_HEADING_MAX:
        return False
    return stripped[-1] not in "。；！？：，,、"


@dataclass
class EssaySection:
    type: str
    start_offset: int
    end_offset: int
    char_count: int
    confidence: float


@dataclass
class EssayStructureResult:
    is_essay: bool
    sections: List[EssaySection] = field(default_factory=list)
    overall_confidence: float = 0.0


@dataclass
class _Para:
    start: int
    end: int  # exclusive
    text: str


def _strip_md(text: str) -> str:
    """剥掉段首 markdown 装饰（#/引用/加粗记号/空白），仅用于标记匹配。"""
    return _MD_DECOR_RE.sub("", text)


def _split_paragraphs(full_text: str) -> List[_Para]:
    """按换行切段，段前后裁掉空白与零宽字符；start/end 与裁后文本严格对应。"""
    paras: List[_Para] = []
    pos = 0
    for raw in full_text.split("\n"):
        s = 0
        e = len(raw)
        while s < e and (raw[s].isspace() or raw[s] in _ZW_CHARS):
            s += 1
        while e > s and (raw[e - 1].isspace() or raw[e - 1] in _ZW_CHARS):
            e -= 1
        if s < e:
            paras.append(_Para(pos + s, pos + e, raw[s:e]))
        pos += len(raw) + 1
    return paras


def _span(paras: List[_Para]) -> _Para:
    """把连续段合并成一个段组（中间缝隙只可能是空白）。"""
    return _Para(paras[0].start, paras[-1].end, "")


def _para_len(paras: List[_Para]) -> int:
    return sum(p.end - p.start for p in paras)


def _total_length_penalty(total: int) -> float:
    lo, hi = TOTAL_LEN
    if lo <= total <= hi:
        return 0.0
    deviation = max(lo - total, total - hi)
    frac = min(1.0, deviation / 1200.0)
    return 0.05 + 0.15 * frac


def _group_confidence(group: List[_Para], has_seq_word: bool) -> float:
    base = 1.0 if has_seq_word else 0.9
    length = _para_len(group)
    deviation = max(0, _ARG_LEN_BAND[0] - length, length - _ARG_LEN_BAND[1])
    steps = int(deviation // _ARG_LEN_STEP)
    return max(0.4, base - 0.1 * steps)


def _split_by_length(paras: List[_Para]) -> List[List[_Para]]:
    """近似均分 2-3 组：按累计长度在比例边界处切，组内段落保持原序。

    目标组数在段数/长度不均时可能无解（守卫要求每组至少一段），逐级
    降组数重试，最低 2 组。
    """
    total = _para_len(paras)
    for n in range(min(3, max(2, round(total / _ARG_TARGET_LEN))), 1, -1):
        n = min(n, len(paras))
        if n < 2:
            return []
        groups: List[List[_Para]] = []
        current: List[_Para] = []
        acc = 0
        for i, p in enumerate(paras):
            current.append(p)
            acc += p.end - p.start
            remaining_groups = n - len(groups) - 1
            if remaining_groups > 0 and acc >= total * (len(groups) + 1) / n:
                if len(paras) - (i + 1) >= remaining_groups:
                    groups.append(current)
                    current = []
                    acc = 0
        if current:
            groups.append(current)
        if len(groups) == n and n >= 2:
            return groups
    return []


def assert_structure_invariants(full_text: str, sections: List[EssaySection]) -> None:
    """公共不变量校验：service 写库前复用，避免双实现口径漂移。"""
    prev_end = 0
    for sec in sections:
        assert sec.type in SECTION_TYPES, f"unknown section type {sec.type}"
        assert sec.start_offset >= prev_end, "sections overlap or out of order"
        assert 0 <= sec.start_offset < sec.end_offset <= len(full_text)
        assert sec.char_count == sec.end_offset - sec.start_offset
        gap = full_text[prev_end : sec.start_offset]
        gap_ok = all(c.isspace() or c in _ZW_CHARS for c in gap)
        assert gap == "" or gap_ok, "gap between sections must be whitespace"
        assert full_text[sec.start_offset : sec.end_offset].strip(), "empty section"
        prev_end = sec.end_offset


def detect_essay_structure(full_text: str) -> EssayStructureResult:
    text = full_text or ""
    if not text.strip():
        return EssayStructureResult(False)
    paras = _split_paragraphs(text)
    if not paras:
        return EssayStructureResult(False)
    total = _para_len(paras)
    if not (TOTAL_HARD_GATE[0] <= total <= TOTAL_HARD_GATE[1]):
        return EssayStructureResult(False)

    penalties = 0.0

    # --- 摘要定位（缺摘要是硬否决） ---
    # 语料里摘要头不一定在首段（# 标题、## 论文试题等前置区块在前），
    # 且模板题干段与真摘要段可能连续出现，这里统一处理：
    # 扫描首个摘要头段，其前全部并入前置区块（与摘要段组相连，缝隙仅空白），
    # 连续的摘要头段（**摘要:**【问题】… + 【摘要】…）合并为一段组
    abstract_head_idx = next(
        (
            i
            for i, p in enumerate(paras)
            if _ABSTRACT_HEADER_RE.match(_strip_md(p.text))
        ),
        None,
    )
    abstract_paras: List[_Para]
    if abstract_head_idx is not None:
        title_paras = paras[:abstract_head_idx]
        rest_paras = paras[abstract_head_idx:]
        end = 1
        while end < len(rest_paras) and _ABSTRACT_HEADER_RE.match(
            _strip_md(rest_paras[end].text)
        ):
            end += 1
        abstract_paras = rest_paras[:end]
        # 摘要头独占一行（如「【摘要】」）：与下一段合为一段
        if _para_len(abstract_paras) < ABSTRACT_LEN[0] // 2 and end < len(rest_paras):
            abstract_paras.append(rest_paras[end])
            end += 1
        length = _para_len(abstract_paras)
        abstract_conf = 1.0 if ABSTRACT_LEN[0] <= length <= ABSTRACT_LEN[1] else 0.7
    else:
        title_paras = []
        while paras and _TITLE_RE.match(paras[0].text):
            title_paras.append(paras.pop(0))
        if not paras:
            return EssayStructureResult(False)
        first = paras[0]
        if ABSTRACT_LEN[0] <= len(first.text) <= ABSTRACT_LEN[1] and any(
            k in first.text for k in _ABSTRACT_KEYWORDS
        ):
            abstract_paras = [first]
            abstract_conf = 0.6
        else:
            return EssayStructureResult(False)
    abstract_paras = title_paras + abstract_paras

    # 摘要段组之后的部分：abstract_head_idx 路径下 paras 前缀仍含前置段，
    # 直接按各分支自己的游标切，避免 consumed 换算出错
    if abstract_head_idx is not None:
        tail = rest_paras[end:]
    else:
        tail = paras[len(abstract_paras) :]
    if not tail:
        return EssayStructureResult(False)

    # --- 结尾 ---
    closing_para = tail[-1]
    if _CLOSING_HEADER_RE.match(_strip_md(closing_para.text)):
        closing_conf = 1.0
    elif _CLOSING_LEN[0] <= len(closing_para.text) <= _CLOSING_LEN[1]:
        closing_conf = 0.6
    else:
        closing_conf = 0.4
        penalties += 0.1

    middle = tail[:-1]

    # --- 第二问与背景 ---
    q2_idx = next(
        (i for i, p in enumerate(middle) if any(m in p.text for m in _Q2_MARKERS)),
        None,
    )
    q2_para: Optional[_Para] = None
    background_paras: List[_Para] = []
    if q2_idx is not None:
        # 第二问标记段即 q2 段，标记前中段合并为 background
        q2_para = middle[q2_idx]
        background_paras = middle[:q2_idx]
        rest = middle[q2_idx + 1 :]
    else:
        # 无第二问标记：以首个序列词段作为论点起点，之前全部归背景；
        # 无序列词语料（散文小节标题）退而求其次：首个短标题组归背景
        # （通常是「正文」「项目背景」类），第二个短标题起为论点
        seq_idx = next(
            (i for i, p in enumerate(middle) if _SEQ_WORD_RE.match(_strip_md(p.text))),
            None,
        )
        if seq_idx is None:
            heading_idxs = [
                i for i, p in enumerate(middle) if _is_short_heading(p.text)
            ]
            if len(heading_idxs) >= 2:
                seq_idx = heading_idxs[1]
        if seq_idx is not None and seq_idx > 0:
            background_paras = middle[:seq_idx]
            rest = middle[seq_idx:]
        else:
            # 完全无标记的散文语料：背景取开头累计约 400 字的段（至多 3 段），
            # 剩余不足均分门槛（700 字）则仍全部归背景（论点无法成立）
            background_paras = []
            acc = 0
            k = 0
            for p in middle:
                if k >= 3 or (acc >= 400 and len(middle) - k >= 2):
                    break
                background_paras.append(p)
                acc += p.end - p.start
                k += 1
            if _para_len(middle[k:]) >= _APPROX_MIN_LEN:
                rest = middle[k:]
            else:
                background_paras = middle
                rest = []
        # 真实范文几乎不显式标「第二问」，q2 缺失是常态，轻罚
        penalties += 0.1

    # --- 论点分组 ---
    groups: List[List[_Para]] = []
    approx = False
    for p in rest:
        starts_group = _SEQ_WORD_RE.match(_strip_md(p.text)) or _is_short_heading(
            p.text
        )
        if groups and not starts_group:
            groups[-1].append(p)
        else:
            groups.append([p])
    if len(groups) < ARG_GROUPS[0]:
        if _para_len(rest) >= _APPROX_MIN_LEN:
            groups = _split_by_length(rest)
            approx = True
            penalties += 0.15
            if not groups:
                return EssayStructureResult(False)
        else:
            return EssayStructureResult(False)
    elif len(groups) > ARG_GROUPS[1]:
        merged = groups[ARG_GROUPS[1] - 1 :]  # 尾部并入第 4 组
        groups = groups[: ARG_GROUPS[1] - 1] + [[p for g in merged for p in g]]
        penalties += 0.05

    overall = 1.0 - penalties - _total_length_penalty(total)
    overall = max(0.0, min(1.0, overall))

    sections: List[EssaySection] = []
    span = _span(abstract_paras)
    sections.append(
        EssaySection(
            "abstract", span.start, span.end, span.end - span.start, abstract_conf
        )
    )
    if background_paras:
        span = _span(background_paras)
        sections.append(
            EssaySection(
                "background",
                span.start,
                span.end,
                span.end - span.start,
                0.8 if q2_para is None else 1.0,
            )
        )
    if q2_para is not None:
        sections.append(
            EssaySection(
                "q2", q2_para.start, q2_para.end, q2_para.end - q2_para.start, 1.0
            )
        )
    for i, group in enumerate(groups):
        head_seq = bool(_SEQ_WORD_RE.match(_strip_md(group[0].text)))
        conf = _group_confidence(group, head_seq)
        if approx:
            conf = max(0.4, conf - 0.15)
        span = _span(group)
        sections.append(
            EssaySection(
                f"arg{i + 1}", span.start, span.end, span.end - span.start, conf
            )
        )
    sections.append(
        EssaySection(
            "closing",
            closing_para.start,
            closing_para.end,
            closing_para.end - closing_para.start,
            closing_conf,
        )
    )

    assert_structure_invariants(text, sections)
    return EssayStructureResult(overall >= 0.5, sections, overall)


def is_ruankao_essay(full_text: str) -> bool:
    return detect_essay_structure(full_text).is_essay
